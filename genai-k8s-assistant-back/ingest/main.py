# main.py

from fastapi import FastAPI, UploadFile, File
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from ingest.cluster_agent import start_background_agent, get_agent_status, get_cluster_pods, get_cluster_nodes
import os
import json
import shutil
import asyncio
import hashlib
import logging
from collections import Counter

from ingest.ask import run_query
from ingest.ingest import main as ingest_main
from ingest.cache import r, cache_get, cache_set
from ingest.conversation import new_session_id, clear_session

app = FastAPI(title="K8s AI Assistant")

# Module-level agent handles
_agent_thread = None
_agent_stop   = None


# =========================================================
# ✅ CONFIG
# =========================================================
DB_PATH   = "/app/vectorstore"
DOCS_PATH = "/app/data/docs"

# [metrics persistence] Log file moved to PVC-backed vectorstore path
# so metrics survive pod restarts and redeployments.
LOG_FILE  = "/app/vectorstore/metrics.log"


# =========================================================
# 🚀 STARTUP / SHUTDOWN
# =========================================================
@app.on_event("startup")
def startup():
    global _agent_thread, _agent_stop

    # Ensure vector DB is populated
    if not os.path.exists(DB_PATH) or not os.listdir(DB_PATH):
        print("⚠️ Vector DB empty. Running ingestion...")
        ingest_main()
    else:
        print("✅ Vector DB already present")

    # Start background cluster agent — warms Redis before first query
    _agent_thread, _agent_stop = start_background_agent()
    print("🚀 Background cluster agent started")


@app.on_event("shutdown")
def shutdown():
    if _agent_stop:
        _agent_stop.set()
        print("🛑 Cluster agent stopped")


# =========================================================
# ❤️ HEALTH CHECK
# Real dependency validation — used by Kubernetes liveness
# and readiness probes (uncomment in YAML to activate).
# Returns per-component status so you can see exactly
# which dependency is failing without digging into logs.
# =========================================================
@app.get("/health")
def health():
    status = {"agent": get_agent_status(), "checks": {}}

    # Redis connectivity
    try:
        r.ping()
        status["checks"]["redis"] = "ok"
    except Exception as e:
        status["checks"]["redis"] = f"error: {e}"

    # ChromaDB / vectorstore
    try:
        import chromadb
        chroma      = chromadb.PersistentClient(path=DB_PATH)
        collection  = chroma.get_or_create_collection(name="k8s_docs")
        count       = collection.count()
        status["checks"]["chromadb"] = f"ok ({count} chunks)"
    except Exception as e:
        status["checks"]["chromadb"] = f"error: {e}"

    # Kubernetes API
    try:
        from ingest.kube_tools import get_k8s_client
        get_k8s_client().list_namespace(limit=1)
        status["checks"]["kubernetes"] = "ok"
    except Exception as e:
        status["checks"]["kubernetes"] = f"error: {e}"

    # Watch agent heartbeats — confirm streams are alive
    pod_hb  = cache_get("watch:pods:heartbeat")
    node_hb = cache_get("watch:nodes:heartbeat")
    status["checks"]["watch_pods"]  = "ok" if pod_hb  else "stale or not started"
    status["checks"]["watch_nodes"] = "ok" if node_hb else "stale or not started"

    # Overall healthy flag — true only if all checks pass
    status["healthy"] = all(
        v == "ok" or (isinstance(v, str) and v.startswith("ok"))
        for v in status["checks"].values()
    )
    return status


# Legacy root endpoint — kept for backward compatibility
@app.get("/")
def root():
    return {
        "status":        "ok",
        "cluster_agent": get_agent_status(),
    }


# =========================================================
# ✅ CORS
# =========================================================
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =========================================================
# 📦 REQUEST MODEL
# =========================================================
class QueryRequest(BaseModel):
    query:      str
    session_id: str = None


# =========================================================
# 📦 ALERTS — SSE endpoint
# Pushes pod failure alerts to the UI the moment the
# Watch agent detects a state change via Redis pub/sub.
# =========================================================
@app.get("/alerts")
async def alerts():
    """
    SSE endpoint — pushes pod failure alerts to the UI
    the moment the Watch agent detects a state change.
    """
    from ingest.cache import r

    async def event_stream():
        pubsub = r.pubsub()
        pubsub.subscribe("cluster:alerts")
        try:
            while True:
                msg = pubsub.get_message(ignore_subscribe_messages=True)
                if msg and msg["type"] == "message":
                    yield f"data: {msg['data']}\n\n"
                await asyncio.sleep(0.1)
        finally:
            pubsub.unsubscribe("cluster:alerts")

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# =========================================================
# 🤖 MAIN QUERY API (ASYNC + SSE STREAMING)
# =========================================================
@app.post("/ask")
async def ask(req: QueryRequest):
    try:
        query      = req.query.strip()
        session_id = req.session_id or new_session_id()

        cache_key = "api:" + hashlib.md5(
            f"{session_id}:{query.lower()}".encode()
        ).hexdigest()

        cached = cache_get(cache_key)
        if cached:
            async def cached_stream():
                yield f"data: {json.dumps({'token': cached, 'done': False})}\n\n"
                yield f"data: {json.dumps({'session_id': session_id, 'done': True, 'source': 'cache'})}\n\n"
            return StreamingResponse(cached_stream(), media_type="text/event-stream")

        async def live_stream():
            loop   = asyncio.get_event_loop()
            result = await loop.run_in_executor(None, run_query, query, session_id)
            cache_set(cache_key, result, ttl=120)
            yield f"data: {json.dumps({'token': result, 'done': False})}\n\n"
            yield f"data: {json.dumps({'session_id': session_id, 'done': True, 'source': 'live'})}\n\n"

        return StreamingResponse(live_stream(), media_type="text/event-stream")

    except Exception as e:
        return {"error": str(e)}


# =========================================================
# 🖥️ CLUSTER OVERVIEW  (no LLM, no K8s API — Redis only)
# Used by the frontend welcome screen.
# Reads exclusively from the background agent's Redis cache.
# Typical response time: ~5ms.
# =========================================================
@app.get("/cluster/overview")
def cluster_overview():
    """
    Lightweight cluster snapshot for the UI welcome screen.
    Reads from the background agent Redis cache — no LLM,
    no direct Kubernetes API calls.
    """
    pods  = get_cluster_pods()
    nodes = get_cluster_nodes()

    # Sanity check — fallback if Redis node count looks wrong
    if len(nodes) < 2:
        logging.warning("⚠️ Redis node count suspiciously low — falling back to live API")
        from ingest.kube_tools import get_nodes as get_nodes_live
        nodes = get_nodes_live()

    # ── Pod stats ─────────────────────────────────────────
    total_pods     = len(pods)

    running_pods   = sum(
        1 for p in pods if p.get("status") == "Running"
    )

    succeeded_pods = sum(
        1 for p in pods if p.get("status") == "Succeeded"
    )

    # Failed: anything that is not Running or Succeeded
    failed_pods = sum(
        1 for p in pods
        if p.get("status") not in ["Running", "Succeeded", "Completed"]
    )

    # Warning: Running pods with elevated restarts
    # Not double-counted as failed — these are Running but degraded
    warning_pods = sum(
        1 for p in pods
        if p.get("restarts", 0) > 10
        and p.get("status") in ["Running", "Succeeded"]
    )

    # ── Node stats ────────────────────────────────────────
    total_nodes = len(nodes)

    ready_nodes = sum(
        1 for n in nodes if n.get("status") == "Ready"
    )

    # ── Overall health ────────────────────────────────────
    healthy = (
        failed_pods == 0
        and ready_nodes == total_nodes
        and total_nodes > 0
    )

    return {
        "pods": {
            "total":     total_pods,
            "running":   running_pods,
            "succeeded": succeeded_pods,
            "failed":    failed_pods,
            "warning":   warning_pods,
        },
        "nodes": {
            "total": total_nodes,
            "ready": ready_nodes,
        },
        "healthy": healthy,
    }


# =========================================================
# 📄 DOCUMENT UPLOAD API
# =========================================================
@app.post("/upload-doc")
async def upload_doc(file: UploadFile = File(...)):
    try:
        os.makedirs(DOCS_PATH, exist_ok=True)

        file_path = os.path.join(DOCS_PATH, file.filename)

        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        return {
            "status":   "success",
            "filename": file.filename,
            "path":     file_path,
        }

    except Exception as e:
        return {"error": str(e)}


# =========================================================
# 🗑️ SESSION RESET
# =========================================================
@app.delete("/session/{session_id}")
def reset_session(session_id: str):
    """Clear conversation history for a session."""
    clear_session(session_id)
    return {
        "status":     "session cleared",
        "session_id": session_id,
    }


# =========================================================
# 🚀 INGEST TRIGGER (SAFE CACHE CLEAR)
# =========================================================
@app.post("/ingest")
def trigger_ingest():
    try:
        ingest_main()

        # Invalidate only query/api cache keys — never a full flush
        try:
            deleted = 0
            for key in r.scan_iter("query:*"):
                r.delete(key)
                deleted += 1
            for key in r.scan_iter("api:*"):
                r.delete(key)
                deleted += 1
            cache_msg = f" + cleared {deleted} cache keys"
        except Exception:
            cache_msg = " (cache clear failed)"

        return {"status": "ingestion completed" + cache_msg}

    except Exception as e:
        return {"error": str(e)}


# =========================================================
# 📊 RAW METRICS
# =========================================================
@app.get("/metrics")
def get_metrics():
    if not os.path.exists(LOG_FILE):
        return {"data": []}

    data = []
    try:
        with open(LOG_FILE, "r") as f:
            for line in f:
                try:
                    data.append(json.loads(line))
                except Exception:
                    continue
    except Exception as e:
        return {"error": str(e)}

    return {"data": data[-500:]}


# =========================================================
# 📈 METRICS SUMMARY
# Now includes token usage fields logged by ask.py [7].
# avg_tokens uses tokens_total when available, falls back
# to legacy "tokens" field for backward compatibility.
# =========================================================
@app.get("/metrics/summary")
def metrics_summary():
    _empty = {
        "questions_per_day":    {},
        "intent_distribution":  {},
        "model_distribution":   {},
        "avg_tokens":           0,
        "avg_latency_ms":       0,
        "total_requests":       0,
        "error_count":          0,
        "total_tokens":         0,
    }

    if not os.path.exists(LOG_FILE):
        return _empty

    data = []
    try:
        with open(LOG_FILE, "r") as f:
            for line in f:
                try:
                    data.append(json.loads(line))
                except Exception:
                    continue
    except Exception as e:
        return {"error": str(e)}

    if not data:
        return _empty

    # Questions per day
    per_day = {}
    for d in data:
        day = d["timestamp"][:10]
        per_day[day] = per_day.get(day, 0) + 1

    # Intent distribution
    intents = Counter(d.get("intent", "unknown") for d in data)

    # Model distribution — shows which model handled which requests
    models = Counter(d.get("model", "unknown") for d in data if d.get("model"))

    # Avg tokens — use tokens_total if present (new field), fall back to tokens (legacy)
    token_values = [
        d.get("tokens_total") or d.get("tokens", 0)
        for d in data
    ]
    avg_tokens   = sum(token_values) / len(data)
    total_tokens = sum(token_values)

    # Avg latency
    avg_latency = sum(d.get("latency_ms", 0) for d in data) / len(data)

    # Error count
    errors = sum(1 for d in data if d.get("status") == "error")

    return {
        "questions_per_day":   per_day,
        "intent_distribution": dict(intents),
        "model_distribution":  dict(models),
        "avg_tokens":          round(avg_tokens, 2),
        "avg_latency_ms":      round(avg_latency, 2),
        "total_requests":      len(data),
        "error_count":         errors,
        "total_tokens":        total_tokens,
    }
