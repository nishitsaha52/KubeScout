# ingest/ask.py
#
# Architecture:
#
#   Query
#     │
#     ▼
#   Spell Correction          ← normalize user input first
#     │
#     ▼
#   Intent Detection          ← what does the user want?
#     │                          (LLM-based with keyword fallback)
#     ├── diagnostic          ← something is broken
#     ├── informational       ← counts, lists, status
#     └── knowledge           ← concept / doc question
#     │
#     ▼
#   Context Builder (UNIFIED)
#     ├── kube_tools          ← live cluster data
#     ├── RAG (ChromaDB)      ← your runbooks/docs
#     └── Heuristics          ← signals, confidence, health
#     │
#     ▼
#   LLM (gpt-4.1 / gpt-4.1-mini by intent)
#     │
#     ▼
#   Structured Response
#
# Enhancements log:
#   [1]  Redis-backed embedding cache      — shared across workers, survives restarts
#   [2]  LLM-based intent detection        — falls back to keyword method on error
#   [3]  Persistent active pod             — follow-ups resolve correctly across turns
#   [4]  Session snapshot tier removed     — Watch agent keeps Redis real-time
#   [5]  Pod name disambiguation           — ambiguous matches ask user to clarify
#   [6]  Model routing by intent           — gpt-4.1-mini for informational, gpt-4.1 for diagnostic/knowledge
#   [7]  Token usage tracking              — tokens logged per request for cost visibility
#   [8]  Graceful RAG fallback             — __NO_DOCS__ sentinel prevents hallucinated docs
#   [9]  Status-aware pod suggestions      — suggestion text matches actual failure state
#   [10] Disambiguation state storage      — reply to disambiguation resolved without full pipeline
#   [11] kubectl executor                  — runs real kubectl commands when user asks for output
#   [12] Session expiry notification       — warns user when session has expired
#   [13] Node recommendation engine        — live node scoring and ranked deployment suggestion
#   [14] kubectl pipe filter               — grep/head/tail/awk applied in Python (no shell=True)

import pysqlite3
import sys
sys.modules["sqlite3"] = pysqlite3

import os
import re
import time
import hashlib
import logging
import subprocess
from concurrent.futures import ThreadPoolExecutor
from difflib import get_close_matches
from dotenv import load_dotenv
from openai import OpenAI
from ingest.cluster_agent import get_cluster_pods, get_cluster_nodes, start_background_agent
import chromadb
import sys

from ingest.metrics import log_event
from ingest.cache import cache_get, cache_set
from ingest.kube_tools import (
    cluster_health,
    collect_diagnostics,
    get_pods,
    get_nodes,
    describe_pod,
    get_logs,
    get_pods_by_status
)

from ingest.conversation import (
    get_history,
    append_turn,
    format_history_for_prompt,
    save_cluster_snapshot,
    get_cluster_snapshot,
    save_pod_context,
    get_saved_pod_context,
    set_active_pod,
    get_active_pod,
)
from ingest.prompt_builders import (
    build_pod_prompt,
    build_status_prompt,
    build_cluster_prompt,
    build_knowledge_prompt,
    build_informational_prompt,
)


# =========================================================
# ⚙️ SETUP
# =========================================================
logging.basicConfig(level=logging.INFO, stream=sys.stderr)

# Force ALL handlers (including third-party like chromadb/httpx) to stderr
for handler in logging.root.handlers:
    handler.stream = sys.stderr

# Also fix any already-registered library loggers
for name in logging.root.manager.loggerDict:
    lib_logger = logging.getLogger(name)
    for handler in lib_logger.handlers:
        if hasattr(handler, 'stream'):
            handler.stream = sys.stderr

if os.getenv("ENV") != "prod":
    load_dotenv()

DB_PATH = "/app/vectorstore"
client  = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

chroma     = chromadb.PersistentClient(path=DB_PATH)
collection = chroma.get_or_create_collection(name="k8s_docs")

logging.info(f"📦 Chroma DB path: {DB_PATH}")
try:
    logging.info(f"📊 Collection count: {collection.count()}")
except Exception as e:
    logging.warning(f"⚠️ Unable to fetch collection count: {e}")


# =========================================================
# ⏱️ INTENT-AWARE CACHE TTLs (seconds)
# diagnostic    → short  (live cluster state changes fast)
# informational → medium (pod/node counts change moderately)
# knowledge     → long   (runbook concepts rarely change)
# =========================================================
TTL_BY_INTENT = {
    "diagnostic":    60,
    "informational": 120,
    "knowledge":     600,
}

# =========================================================
# [6] MODEL ROUTING BY INTENT
# gpt-4.1-mini for informational queries (cheap, fast).
# Full model for diagnostic and knowledge (needs reasoning).
# Falls back to MODEL_NAME env var for diagnostic/knowledge.
# =========================================================
MODEL_BY_INTENT = {
    "diagnostic":    os.getenv("MODEL_NAME", "gpt-4.1"),
    "informational": "gpt-4.1-mini",
    "knowledge":     os.getenv("MODEL_NAME", "gpt-4.1"),
}


# =========================================================
# 🔤 SPELL CORRECTION
# Normalizes common user typos before any processing.
# Works on substrings so partial typos are also caught.
# =========================================================

KNOWN_TERMS = {
    # ImagePullBackOff variants
    "imagepullback":      "imagepullbackoff",
    "imagepull":          "imagepullbackoff",
    "image pull":         "imagepullbackoff",
    "img pull":           "imagepullbackoff",
    "imgepull":           "imagepullbackoff",

    # CrashLoopBackOff variants
    "crasheloopbackoff":  "crashloopbackoff",
    "crashloop":          "crashloopbackoff",
    "crash loop":         "crashloopbackoff",
    "crashlop":           "crashloopbackoff",
    "crashloopback":      "crashloopbackoff",

    # OOMKilled variants
    "oomkill":            "oomkilled",
    "out of memory":      "oomkilled",

    # Other
    "evict":              "evicted",
    "errimage":           "errimagepull",
}

VALID_TERMS = [
    "imagepullbackoff",
    "crashloopbackoff",
    "oomkilled",
    "errimagepull",
    "pending",
    "evicted",
    "unknown",
]


def normalize_query(query: str) -> tuple:
    """
    Correct known typos + fuzzy match + optional general correction.
    """
    q = query.lower()

    # 1. Known terms
    for typo, canonical in KNOWN_TERMS.items():
        if typo in q:
            corrected = q.replace(typo, canonical)
            note = f"✏️ Interpreted '{typo}' as '{canonical}'"
            return corrected, note

    # 2. Fuzzy match
    words = q.split()
    for word in words:
        if len(word) < 5:
            continue
        matches = get_close_matches(word, VALID_TERMS, n=1, cutoff=0.75)
        if matches:
            corrected = q.replace(word, matches[0])
            note = f"✏️ Interpreted '{word}' as '{matches[0]}'"
            return corrected, note

    # 3. Optional general correction (TextBlob)
    try:
        from textblob import TextBlob
        if not any(term in q for term in VALID_TERMS):
            corrected = str(TextBlob(q).correct())
            if corrected != q:
                note = f"✏️ Interpreted '{q}' as '{corrected}'"
                return corrected, note
    except Exception:
        pass

    return q, None


# =========================================================
# 🔍 INTENT DETECTION
# [2] Primary: LLM-based classification (gpt-4.1-mini).
#     Fast, cheap (~$0.000002/query), eliminates keyword
#     misclassification (e.g. "describe cluster" no longer
#     hits the "describe" → diagnostic keyword incorrectly).
#     Falls back to keyword method on any error.
# =========================================================

FAILURE_STATES = [
    "imagepullbackoff",
    "crashloopbackoff",
    "oomkilled",
    "errimagepull",
    "pending",
    "evicted",
    "unknown",
]


def detect_intent(query: str) -> str:
    """
    Keyword-based intent detection — used as fallback.
    Priority order is top-down, first match wins.
    """
    q = query.lower()

    # 1. Explicit failure state → diagnostic
    if any(s in q for s in FAILURE_STATES):
        return "diagnostic"

    # 2. Real-time pod/cluster check → diagnostic
    realtime = ["why is", "is my", "is the", "why are", "check", "health of", "status of"]
    if any(k in q for k in realtime):
        return "diagnostic"

    # 3. Action/debug keywords → diagnostic
    action = [
        "analyze", "analysis", "describe", "logs", "debug",
        "fix", "resolve", "issue", "problem", "failing", "crash"
    ]
    if any(k in q for k in action):
        return "diagnostic"

    # 4. Concept questions → knowledge (RAG only)
    concept = ["what is", "what are", "explain", "how does", "tell me about"]
    if any(k in q for k in concept):
        return "knowledge"

    # 5. Listing/counting → informational
    informational = [
        "how many", "number of", "count",
        "list nodes", "list pods",
        "show nodes", "show pods",
        "list services", "show services"
    ]
    if any(k in q for k in informational):
        return "informational"

    return "diagnostic"


def detect_intent_llm(query: str) -> str:
    """
    [2] LLM-based intent classification.
    Uses gpt-4.1-mini for speed and cost efficiency.
    Falls back to keyword detect_intent() on any failure.
    """
    try:
        resp = client.chat.completions.create(
            model="gpt-4.1-mini",
            messages=[{
                "role": "user",
                "content": (
                    "Classify this Kubernetes assistant query into exactly one of: "
                    "diagnostic, informational, knowledge\n\n"
                    "Rules:\n"
                    "- diagnostic   : something is broken, a pod is failing, logs needed, cluster health\n"
                    "- informational: counts, listings, status summaries (how many, list pods)\n"
                    "- knowledge    : concept questions, explanations, how-things-work\n\n"
                    f"Query: {query}\n\n"
                    "Reply with only the single word, lowercase."
                )
            }],
            max_tokens=5,
            temperature=0,
        )
        intent = resp.choices[0].message.content.strip().lower()
        if intent in ("diagnostic", "informational", "knowledge"):
            logging.info(f"🧠 LLM intent: {intent}")
            return intent
    except Exception as e:
        logging.warning(f"⚠️ LLM intent detection failed: {e} — falling back to keywords")

    return detect_intent(query)


# =========================================================
# 🔍 POD NAME EXTRACTION
# [5] Three passes: exact match → scored prefix → regex.
# When multiple pods score above threshold, returns an
# ambiguous sentinel dict instead of guessing silently.
# =========================================================

POD_STOP_WORDS = {
    "is", "the", "any", "are", "pod", "pods",
    "why", "how", "what", "show", "list", "get",
    "in", "on", "at", "for", "and", "not", "all",
    "of", "status", "there", "this", "that", "with",
    "from", "into", "failing", "running", "crash",
    "error", "cluster", "my", "check", "health",
}


def extract_pod_name(query: str):
    """
    Returns:
      - str  : single resolved pod name
      - dict : {"ambiguous": True, "candidates": [...]} when multiple match
      - None : no match found
    """
    q = query.lower()

    pods = get_cluster_pods()
    if not pods:
        return None

    # -------------------------------------------------
    # Pass 1 — exact full pod name match (fastest)
    # -------------------------------------------------
    for p in pods:
        name = p["name"].lower()
        if name in q:
            return p["name"]

    # -------------------------------------------------
    # Pass 2 — score-based prefix/partial matching
    # [5] Collect ALL candidates above threshold,
    #     not just the single best — enables disambiguation.
    # -------------------------------------------------
    words = sorted(
        [w for w in q.split() if w not in POD_STOP_WORDS and len(w) >= 2],
        key=len,
        reverse=True
    )

    scored = {}   # pod_name → best score across all query words

    for word in words:
        for p in pods:
            pod_name = p["name"].lower()
            score    = 0

            if pod_name.startswith(word):
                score += 3
            elif word in pod_name:
                score += 1

            score += len(word) * 0.05

            if score > scored.get(p["name"], 0):
                scored[p["name"]] = score

    # Candidates that clear the threshold
    candidates = [
        name for name, score in scored.items()
        if score >= 3
    ]

    if len(candidates) == 1:
        return candidates[0]

    if len(candidates) > 1:
        # [5] Multiple matches — return ambiguous sentinel
        # Sort by score descending so the UI shows best matches first
        candidates_sorted = sorted(
            candidates,
            key=lambda n: scored[n],
            reverse=True
        )[:3]
        return {"ambiguous": True, "candidates": candidates_sorted}

    # -------------------------------------------------
    # Pass 3 — regex (full typed pod name in query)
    # -------------------------------------------------
    matches = re.findall(r"\b[a-z0-9]+(?:-[a-z0-9]+){2,}\b", q)
    if matches:
        return matches[0]

    return None


# =========================================================
# 📊 HEURISTICS
# Signal extraction + confidence classification + health scoring.
# =========================================================

def extract_signals(logs: str) -> list:
    if not logs:
        return []
    signals = set()
    for line in logs.splitlines():
        l = line.lower()
        if "manifest unknown" in l or "not found" in l:
            signals.add("image_not_found")
        if "no basic auth" in l or "unauthorized" in l or "403" in l:
            signals.add("auth_error")
        if "timeout" in l or "connection refused" in l or "dial tcp" in l:
            signals.add("network_error")
        if "oomkill" in l or "exit code 137" in l:
            signals.add("oom_killed")
        if "liveness probe" in l or "readiness probe" in l:
            signals.add("probe_failure")
        if "pull" in l:
            signals.add("image_pull_issue")
    return list(signals)


def classify_confidence(signals: list) -> str:
    if "image_not_found" in signals:   return "CONFIRMED"
    if "auth_error"      in signals:   return "AUTH"
    if "network_error"   in signals:   return "NETWORK"
    if "oom_killed"      in signals:   return "OOM"
    if "probe_failure"   in signals:   return "PROBE"
    if "image_pull_issue" in signals:  return "LIKELY"
    return "UNKNOWN"


def score_health(pod_info: dict) -> str:
    status   = pod_info.get("status", "")
    restarts = pod_info.get("restarts", 0)
    if status in ["CrashLoopBackOff", "ImagePullBackOff", "OOMKilled"]:
        return "🚨 Critical"
    if status not in ["Running", "Succeeded"]:
        return "❌ Not healthy"
    if restarts > 50:
        return "🚨 Severe (high restarts)"
    if restarts > 20:
        return "⚠️ Degraded (elevated restarts)"
    return "✅ Healthy"


def extract_relevant_logs(logs: str) -> str:
    if not logs:
        return ""
    lines = logs.splitlines()
    error_lines = [
        l for l in lines
        if any(x in l.lower() for x in ["error", "fail", "exception", "fatal"])
    ]
    tail     = lines[-30:]
    combined = list(dict.fromkeys(error_lines + tail))
    return "\n".join(combined[:50])


# =========================================================
# 🔗 RAG — VECTOR CONTEXT
# [1] Embedding cache moved to Redis (was lru_cache).
#     Shared across all workers, survives restarts.
#     TTL = 24 hours — embeddings are deterministic.
# [8] Returns __NO_DOCS__ sentinel instead of generic string
#     so prompt builders can handle missing docs explicitly.
# Signal-aware: enriches the ChromaDB query with the
# detected confidence type for targeted runbook retrieval.
# =========================================================

def embed(text: str):
    """
    [1] Redis-backed embedding cache.
    Key: MD5 of the input text (deterministic).
    Falls back to live OpenAI call on cache miss.
    """
    cache_key = "embed:" + hashlib.md5(text.encode()).hexdigest()

    cached = cache_get(cache_key)
    if cached:
        logging.info("✅ Embedding cache hit")
        return cached

    try:
        response = client.embeddings.create(
            model=os.getenv("EMBEDDING_MODEL", "text-embedding-3-small"),
            input=text
        )
        embedding = response.data[0].embedding
        cache_set(cache_key, embedding, ttl=86400)   # 24-hour TTL
        return embedding
    except Exception as e:
        logging.error(f"Embedding error: {e}")
        return None


def get_vector_context(query: str, confidence_type: str = "UNKNOWN") -> str:
    """
    [8] Returns __NO_DOCS__ sentinel on empty results.
    Callers check for this and handle gracefully instead of
    passing "No documentation available." to the LLM which
    can cause it to hallucinate or say nothing useful.
    """
    signal_prefix_map = {
        "CONFIRMED": "image not found tag missing registry",
        "AUTH":      "authentication credentials ECR secret imagePullSecrets",
        "NETWORK":   "network connectivity timeout registry unreachable",
        "OOM":       "out of memory OOMKilled memory limit resources",
        "PROBE":     "liveness probe readiness probe failing initialDelaySeconds",
        "LIKELY":    "image pull failure",
    }
    prefix   = signal_prefix_map.get(confidence_type, "")
    enriched = f"{prefix} {query}".strip() if prefix else query

    embedding = embed(enriched)
    if embedding is None:
        return "__NO_DOCS__"

    try:
        results = collection.query(query_embeddings=[embedding], n_results=5)
    except Exception as e:
        logging.error(f"Chroma query error: {e}")
        return "__NO_DOCS__"

    docs = results.get("documents", [[]])[0]
    if not docs:
        return "__NO_DOCS__"

    return "\n---\n".join(docs[:5])


def _docs_or_fallback(docs_context: str) -> str:
    """
    [8] Convert __NO_DOCS__ sentinel to a prompt-safe string.
    Used by context builders before passing to prompt builders.
    """
    if docs_context == "__NO_DOCS__":
        return "No runbook available for this issue."
    return docs_context


# =========================================================
# 🔍 QUERY TYPE CLASSIFIER
# Runs after intent detection to decide HOW MUCH data
# is actually needed — avoids full pipeline for simple queries.
# =========================================================

def classify_query_type(query: str) -> str:
    q = query.lower()

    if any(k in q for k in [
        "status", "running", "healthy", "up or down",
        "is it running", "is it up", "is it healthy"
    ]):
        return "status_check"

    if any(k in q for k in [
        "logs", "show logs", "log output", "print logs"
    ]):
        return "log_fetch"

    return "full_diagnostic"


# =========================================================
# 🖥️ NODE RECOMMENDATION ENGINE  [13]
# Intercepts queries asking which node to deploy to.
# Uses live pod + node data from Watch agent Redis state.
# Scores each node on stability, load, and resource health.
# Bypasses intent detection entirely — these queries look
# like knowledge questions but need real-time cluster data.
# =========================================================

def is_node_recommendation_query(query: str) -> bool:
    """
    [13] Detect queries asking which node to deploy to.
    Requires BOTH a node term AND an action/decision term.
    Excludes pure status queries like "node status" which
    are handled by handle_simple_queries().
    """
    q = query.lower()
    node_terms   = ["node", "nodes", "server", "machine", "host"]
    action_terms = [
        "suitable", "best", "recommend", "which", "good for",
        "deploy", "deployment", "schedule", "run", "place",
        "available", "healthy for", "pick", "choose", "select"
    ]
    has_node   = any(t in q for t in node_terms)
    has_action = any(t in q for t in action_terms)
    return has_node and has_action


def analyse_nodes_for_deployment(pods: list, nodes: list) -> str:
    """
    [13] Analyse live node data and return a ranked node recommendation.

    Scoring (100 points total):
      Stability (40pts) — weighted by restart count, failing pods, high-restart pods
      Load      (25pts) — relative pod count vs cluster max
      Resources (25pts) — estimated free CPU + memory ratios
      Penalty   (up to -10pts) — extreme restart counts or very high failing pods

    Lower penalty + higher score = better deployment target.
    """
    if not nodes:
        return "⚠️ No node data available."

    # ── Helpers ───────────────────────────────────────────

    def normalize(value, max_value):
        return value / max_value if max_value else 0

    def format_memory(mem_str):
        try:
            if isinstance(mem_str, str) and mem_str.endswith("Ki"):
                gi = int(mem_str.replace("Ki", "")) / (1024 * 1024)
                return f"{round(gi, 2)} Gi"
        except Exception:
            pass
        return mem_str

    def format_cpu_free(total_cpu, pod_count):
        try:
            total    = int(total_cpu)
            used_est = min(pod_count, total) * 0.3
            return f"{round(max(total - used_est, 0), 2)}"
        except Exception:
            return "?"

    def format_mem_free(mem_str, ratio):
        try:
            if isinstance(mem_str, str) and mem_str.endswith("Ki"):
                gi   = int(mem_str.replace("Ki", "")) / (1024 * 1024)
                return f"{round(gi * ratio, 2)} Gi"
        except Exception:
            pass
        return "?"

    def classify_verdict(score):
        if score < 0:    return "❌ Not eligible"
        if score >= 80:  return "🟢 Excellent"
        if score >= 65:  return "✅ Good"
        if score >= 50:  return "🟡 Acceptable"
        if score >= 30:  return "⚠️ Risky"
        return "❌ Avoid"

    # ── Build per-node stats ──────────────────────────────

    node_stats = {}
    for n in nodes:
        name       = n["name"]
        node_pods  = [p for p in pods if p.get("node") == name]
        failing    = [p for p in node_pods if p.get("status") not in ("Running", "Succeeded")]
        high_rst   = [p for p in node_pods if p.get("restarts", 0) > 50]
        total_rst  = sum(p.get("restarts", 0) for p in node_pods)

        node_stats[name] = {
            "eligible":      n.get("status") == "Ready",
            "status":        n.get("status", "Unknown"),
            "cpu":           n.get("cpu", "?"),
            "memory":        n.get("memory", "?"),
            "pod_count":     len(node_pods),
            "failing_pods":  len(failing),
            "high_restart":  len(high_rst),
            "total_restarts": total_rst,
            # cpu_free_ratio / mem_free_ratio are not available from Watch agent
            # without kubectl top — use a conservative 0.5 as default estimate
            "cpu_free_ratio": n.get("cpu_free_ratio", 0.5),
            "mem_free_ratio": n.get("mem_free_ratio", 0.5),
        }

    # ── Cluster-wide maximums for normalisation ───────────

    cluster_max = {
        "restarts":    max((s["total_restarts"] for s in node_stats.values()), default=1) or 1,
        "failing":     max((s["failing_pods"]   for s in node_stats.values()), default=1) or 1,
        "high_restart": max((s["high_restart"]  for s in node_stats.values()), default=1) or 1,
        "pods":        max((s["pod_count"]       for s in node_stats.values()), default=1) or 1,
    }

    # ── Scoring function ──────────────────────────────────

    def score_node(s):
        if not s["eligible"]:
            return -1

        stability = 40 * (1 - (
            0.5 * normalize(s["total_restarts"], cluster_max["restarts"]) +
            0.3 * normalize(s["failing_pods"],   cluster_max["failing"])  +
            0.2 * normalize(s["high_restart"],   cluster_max["high_restart"])
        ))
        load      = 25 * (1 - normalize(s["pod_count"], cluster_max["pods"]))
        resource  = 25 * (0.6 * s["cpu_free_ratio"] + 0.4 * s["mem_free_ratio"])

        penalty = 0
        if s["high_restart"] > 5:      penalty += 5
        if s["total_restarts"] > 5000: penalty += 5

        return round(stability + load + resource - penalty, 2)

    # ── Rank nodes ────────────────────────────────────────

    scored = [(name, score_node(stats)) for name, stats in node_stats.items()]
    ranked = sorted(scored, key=lambda x: x[1], reverse=True)

    # ── Table output ──────────────────────────────────────

    lines = ["### Node Analysis for Deployment\n"]
    lines.append(
        "| Rank | Node | Status | CPU | CPU Free (est) | Memory | Mem Free (est) | "
        "Pods | Failing | High-Restart | Total Restarts | Verdict |\n"
        "|------|------|--------|-----|----------------|--------|----------------|"
        "------|---------|--------------|----------------|---------|"
    )

    valid_scores = []
    for i, (name, score) in enumerate(ranked):
        s          = node_stats[name]
        verdict    = classify_verdict(score)
        rank_label = "🥇" if i == 0 and score >= 0 else str(i + 1)

        if score >= 0:
            valid_scores.append(score)

        lines.append(
            f"| {rank_label} | {name} | {s['status']} | {s['cpu']} "
            f"| {format_cpu_free(s['cpu'], s['pod_count'])} "
            f"| {format_memory(s['memory'])} "
            f"| {format_mem_free(s['memory'], s['mem_free_ratio'])} "
            f"| {s['pod_count']} | {s['failing_pods']} | {s['high_restart']} "
            f"| {s['total_restarts']} | {verdict} |"
        )

    # ── Cluster verdict ───────────────────────────────────

    good_nodes = [sc for sc in valid_scores if sc >= 65]
    if not good_nodes:
        lines.append("\n⚠️ **Cluster Verdict:** No fully healthy nodes — cluster shows instability signals.")
    elif len(good_nodes) == 1:
        lines.append("\n🟡 **Cluster Verdict:** Only one good node available — risk of hotspot.")
    else:
        lines.append("\n✅ **Cluster Verdict:** Multiple healthy nodes available.")

    # ── Final recommendation ──────────────────────────────

    best_name, best_score = ranked[0]

    node_selector_yaml = (
        f"spec:\n"
        f"  nodeSelector:\n"
        f"    kubernetes.io/hostname: {best_name}"
    )
    node_affinity_yaml = (
        f"spec:\n"
        f"  affinity:\n"
        f"    nodeAffinity:\n"
        f"      preferredDuringSchedulingIgnoredDuringExecution:\n"
        f"      - weight: 100\n"
        f"        preference:\n"
        f"          matchExpressions:\n"
        f"          - key: kubernetes.io/hostname\n"
        f"            operator: In\n"
        f"            values:\n"
        f"            - {best_name}"
    )

    if best_score >= 65:
        lines.append(
            f"\n✅ **Recommended node: `{best_name}`** (score: {best_score}/100)\n"
            f"Lowest combined load with no critical issues.\n\n"
            f"Pin your deployment to this node:\n"
            f"```yaml\n{node_selector_yaml}\n```\n"
            f"Or use soft affinity (allows rescheduling if node becomes unhealthy):\n"
            f"```yaml\n{node_affinity_yaml}\n```"
        )
    elif best_score >= 0:
        lines.append(
            f"\n🟡 **Best available: `{best_name}`** (score: {best_score}/100)\n"
            f"No fully clean node found. The cluster has instability signals — "
            f"resolve failing pods on other nodes to improve scheduling options.\n\n"
            f"To force scheduling on this node:\n"
            f"```yaml\n{node_selector_yaml}\n```"
        )
    else:
        lines.append(
            "\n❌ **No schedulable nodes available.** "
            "All nodes are NotReady — check node health before deploying."
        )

    return "\n".join(lines)


# =========================================================
# ⚙️ KUBECTL EXECUTOR  [11] [14]
# Detects kubectl commands in the user query, runs them
# live via subprocess, and feeds real output to the LLM.
# Only allows read-only verbs — never mutates the cluster.
# Pipe filters (grep/head/tail/awk) applied in Python [14]
# to avoid shell=True security risk.
# =========================================================

KUBECTL_READONLY_VERBS = {
    "get", "describe", "logs", "top", "explain",
    "version", "cluster-info", "api-resources", "api-versions"
}


def extract_kubectl_command(query: str) -> str:
    """
    Extract a kubectl command from the user query if present.
    Returns the full command string or None.
    """
    match = re.search(r"(kubectl\s+\S.*?)(?:\s*$)", query.strip(), re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return None


def is_safe_kubectl(command: str) -> bool:
    """
    [11] Only allow read-only kubectl verbs.
    Blocks apply, delete, patch, exec, port-forward, etc.
    """
    parts = command.strip().split()
    if len(parts) < 2:
        return False
    verb = parts[1].lower()
    return verb in KUBECTL_READONLY_VERBS


def _apply_pipe_filter(output: str, filter_cmd: str) -> str:
    """
    [14] Apply a simple pipe filter to kubectl output in Python.
    Avoids shell=True which is a security risk.
    Supports:
      grep [-i] [-v] <pattern>
      head [-n N]
      tail [-n N]
      awk '{print $N}'  ← basic single-field only
    Falls back to returning full output if filter is unrecognised.
    """
    parts = filter_cmd.strip().split()
    if not parts:
        return output

    cmd = parts[0].lower()

    # ── grep ──────────────────────────────────────────────
    if cmd == "grep":
        ignore_case = False
        invert      = False
        pattern     = None

        i = 1
        while i < len(parts):
            arg = parts[i]
            if arg in ("-i", "--ignore-case"):
                ignore_case = True
            elif arg in ("-v", "--invert-match"):
                invert = True
            elif arg.startswith("-"):
                # Handle combined flags like -iE, -vi
                if "i" in arg:
                    ignore_case = True
                if "v" in arg:
                    invert = True
            else:
                pattern = arg   # first non-flag argument is the pattern
                break
            i += 1

        if not pattern:
            return output

        result_lines = []
        for line in output.splitlines():
            haystack = line.lower() if ignore_case else line
            needle   = pattern.lower() if ignore_case else pattern
            matched  = needle in haystack
            if matched and not invert:
                result_lines.append(line)
            elif not matched and invert:
                result_lines.append(line)

        return "\n".join(result_lines) if result_lines else "(no matching lines)"

    # ── head ──────────────────────────────────────────────
    if cmd == "head":
        n = 10
        if len(parts) >= 3 and parts[1] == "-n":
            try:
                n = int(parts[2])
            except ValueError:
                pass
        return "\n".join(output.splitlines()[:n])

    # ── tail ──────────────────────────────────────────────
    if cmd == "tail":
        n = 10
        if len(parts) >= 3 and parts[1] == "-n":
            try:
                n = int(parts[2])
            except ValueError:
                pass
        return "\n".join(output.splitlines()[-n:])

    # ── awk (basic single field) ───────────────────────────
    if cmd == "awk":
        m = re.search(r"\$(\d+)", filter_cmd)
        if m:
            field_idx    = int(m.group(1)) - 1   # awk is 1-indexed
            result_lines = []
            for line in output.splitlines():
                fields = line.split()
                if 0 <= field_idx < len(fields):
                    result_lines.append(fields[field_idx])
            return "\n".join(result_lines) if result_lines else "(no output)"

    # ── unrecognised filter — return full output ───────────
    return output


def run_kubectl(command: str) -> str:
    """
    [11][14] Execute a kubectl command and return its output.
    Splits on pipe — kubectl part runs via subprocess (no shell),
    filter part applied in Python via _apply_pipe_filter().
    Times out after 15 seconds.
    """
    try:
        if "|" in command:
            kubectl_part, _, filter_part = command.partition("|")
            kubectl_part = kubectl_part.strip()
            filter_part  = filter_part.strip()
        else:
            kubectl_part = command.strip()
            filter_part  = None

        result = subprocess.run(
            kubectl_part.split(),
            capture_output=True,
            text=True,
            timeout=15,
        )

        output = result.stdout.strip() or result.stderr.strip()
        if not output:
            return "Command returned no output."

        if filter_part:
            output = _apply_pipe_filter(output, filter_part)

        return output

    except subprocess.TimeoutExpired:
        return "❌ Command timed out after 15 seconds."
    except Exception as e:
        return f"❌ Failed to run command: {e}"


# =========================================================
# 📦 CACHED KUBERNETES DATA LAYER
# [4] Session snapshot tier removed — the Watch agent keeps
#     Redis continuously up-to-date, so get_cluster_pods()
#     is already authoritative. The three-tier fallback
#     was designed for polling and is no longer needed.
# =========================================================

def get_pods_session(session_id: str = None) -> list:
    """
    [4] Simplified — Watch agent keeps Redis real-time.
    Reads directly from agent Redis state.
    Falls back to live API only if agent hasn't bootstrapped yet.
    """
    return get_cluster_pods()


def get_nodes_session(session_id: str = None) -> list:
    """
    [4] Simplified — same rationale as get_pods_session.
    """
    return get_cluster_nodes()


def get_pod_detail_cached(namespace: str, name: str) -> dict:
    cache_key = f"pod_detail:{namespace}:{name}"
    cached = cache_get(cache_key)
    if cached:
        logging.info(f"✅ Pod detail cache hit: {name}")
        return cached

    detail = describe_pod(namespace, name)
    if detail:
        cache_set(cache_key, detail, ttl=30)
    return detail


def get_logs_cached(namespace: str, name: str) -> str:
    cache_key = f"pod_logs:{namespace}:{name}"
    cached = cache_get(cache_key)
    if cached:
        logging.info(f"✅ Pod logs cache hit: {name}")
        return cached

    logs = get_logs(namespace, name)
    if logs:
        cache_set(cache_key, logs, ttl=30)
    return logs


def get_last_pod_context(session_id: str):
    """
    [3] Now checks active pod store first (set_active_pod/get_active_pod),
    then falls back to scanning turn metadata for backward compatibility.
    """
    # Primary: persistent active pod (survives knowledge/informational turns)
    active = get_active_pod(session_id)
    if active:
        logging.info("✅ Using active pod from session store")
        return active

    # Fallback: scan history metadata (legacy behaviour)
    history = get_history(session_id)
    if not history:
        return None

    for turn in reversed(history):
        meta     = turn.get("metadata", {})
        pod_info = meta.get("pod_info")
        if pod_info:
            logging.info("✅ Using pod context from session history (legacy)")
            return pod_info

    return None


# =========================================================
# 📊 FAST PATH FORMATTERS
# No LLM. Pure structured data — instant response.
# Never intercepts failure state queries.
# =========================================================

# [9] Status-aware suggestion templates.
# Each failure state gets a specific, actionable follow-up question
# instead of a generic "why is X pod failing?" for all states.
SUGGESTIONS_BY_STATUS = {
    "ImagePullBackOff": "why is {name} pod failing to pull its image?",
    "ErrImagePull":     "why is {name} pod failing to pull its image?",
    "CrashLoopBackOff": "why is {name} pod crashing?",
    "OOMKilled":        "why is {name} pod running out of memory?",
    "Pending":          "why is {name} pod stuck in Pending?",
    "Evicted":          "why was {name} pod evicted?",
    "Unknown":          "what happened to {name} pod?",
}


def format_pod_status(pod_info: dict) -> str:
    status   = pod_info.get("status", "Unknown")
    restarts = pod_info.get("restarts", 0)
    health   = score_health(pod_info)
    name     = pod_info["name"]

    # [9] Extract a clean short name for the suggestion.
    # Handles both Deployment pods (name-<rs>-<pod>) and
    # StatefulSet pods (name-0, name-1, name-2).
    short = re.sub(r'-[a-z0-9]+-[a-z0-9]+$', '', name)   # deployment pods
    short = re.sub(r'-\d+$', '', short)                    # statefulset pods

    response = f"""### Pod Status
- Name:      {name}
- Namespace: {pod_info['namespace']}
- Status:    {status}
- Restarts:  {restarts}
- Health:    {health}
"""
    if status not in ["Running", "Succeeded"] or restarts > 5:
        template   = SUGGESTIONS_BY_STATUS.get(status, "what is wrong with {name} pod?")
        suggestion = template.format(name=short)
        response  += f'\n⚠️ Pod shows issues. Ask: "{suggestion}"'

    return response


def analyze_nodes(nodes: list) -> str:
    not_ready = [n for n in nodes if n.get("status") != "Ready"]
    if not_ready:
        names = ", ".join(n["name"] for n in not_ready)
        return f"⚠️ {len(not_ready)} node(s) not ready: {names}"
    return "✅ All nodes healthy"


def analyze_pods(pods: list) -> str:
    failing = [p for p in pods if p.get("status") not in ["Running", "Succeeded"]]
    severe  = [p for p in pods if p.get("restarts", 0) > 50]
    high    = [p for p in pods if 20 < p.get("restarts", 0) <= 50]

    msg = []
    if failing:
        msg.append(f"⚠️ {len(failing)} pods not running")
    if severe:
        msg.append(f"🚨 {len(severe)} pods with severe restarts (>50)")
    if high:
        msg.append(f"⚠️ {len(high)} pods with elevated restarts (20-50)")

    return " | ".join(msg) if msg else "✅ Pods healthy"


def format_nodes(nodes: list) -> str:
    lines = [
        f"- {n['name']} | {n.get('status','?')} | CPU: {n['cpu']} | Mem: {n['memory']}"
        for n in nodes
    ]
    return f"### Nodes ({len(nodes)} total)\n{chr(10).join(lines)}\n\n{analyze_nodes(nodes)}"


def format_pods(pods: list) -> str:
    lines = [
        f"- {p['name']} ({p['namespace']}) | {p['status']} | Restarts: {p['restarts']}"
        for p in pods[:30]
    ]
    return f"### Pods ({len(pods)} total)\n{chr(10).join(lines)}\n\n{analyze_pods(pods)}"


def handle_simple_queries(query: str):
    """
    Fast path — returns structured data without calling the LLM.
    Uses cached Kubernetes data where possible.
    Never intercepts failure state queries.
    Never intercepts node recommendation queries — those are
    handled earlier in run_query() before this is called.
    """
    q = query.lower()

    if any(s in q for s in FAILURE_STATES):
        return None

    # [13] Guard: do not intercept node recommendation queries here.
    # is_node_recommendation_query() checks for action terms like
    # "suitable", "deploy", "recommend" so this guard prevents
    # "which node is suitable" from being caught by the node status check below.
    if is_node_recommendation_query(q):
        return None

    if "node" in q and "status" in q:
        nodes     = get_cluster_nodes()
        lines     = [f"- {n['name']} | {n.get('status','Unknown')}" for n in nodes]
        not_ready = sum(1 for n in nodes if n.get("status") != "Ready")
        health    = f"⚠️ {not_ready} not ready" if not_ready else "✅ All ready"
        return f"### Node Status\n{chr(10).join(lines)}\n\n{health}"

    if "node" in q and any(k in q for k in ["how many", "count", "list"]):
        return format_nodes(get_cluster_nodes())

    if "pods" in q and any(k in q for k in ["list", "show"]):
        return format_pods(get_cluster_pods())

    return None


# =========================================================
# 🏗️ CONTEXT BUILDER (UNIFIED + LAZY)
# Builds only what the query actually needs.
# query_type controls which data sources are fetched.
# status_check    → pod list only    (~50ms cache hit)
# log_fetch       → logs only        (~200ms)
# full_diagnostic → everything       (~400ms parallel)
# =========================================================

def build_pod_context(
    pod_info: dict,
    query: str,
    query_type: str = "full_diagnostic",
    session_id: str = None
) -> dict:

    namespace = pod_info["namespace"]
    name      = pod_info["name"]
    health    = score_health(pod_info)

    if query_type == "status_check":
        return {
            "pod_info":        pod_info,
            "health":          health,
            "desc":            {},
            "logs":            "",
            "signals":         [],
            "confidence_type": "UNKNOWN",
            "docs_context":    "No runbook available for this issue.",
        }

    if query_type == "log_fetch":
        raw_logs = get_logs_cached(namespace, name)
        logs     = extract_relevant_logs(raw_logs)
        signals  = extract_signals(logs)
        return {
            "pod_info":        pod_info,
            "health":          health,
            "desc":            {},
            "logs":            logs,
            "signals":         signals,
            "confidence_type": classify_confidence(signals),
            "docs_context":    "No runbook available for this issue.",
        }

    # full_diagnostic — check session cache first
    desc     = None
    raw_logs = None

    if session_id:
        saved = get_saved_pod_context(session_id, name)
        if saved:
            logging.info(f"✅ Pod context from session: {name}")
            desc     = saved["desc"]
            raw_logs = saved["logs"]

    if desc is None or raw_logs is None:
        with ThreadPoolExecutor(max_workers=3) as executor:
            f_desc = executor.submit(get_pod_detail_cached, namespace, name) if desc is None else None
            f_logs = executor.submit(get_logs_cached, namespace, name) if raw_logs is None else None
            f_docs = executor.submit(get_vector_context, query, "UNKNOWN")

            desc     = f_desc.result() if f_desc else desc
            raw_logs = f_logs.result() if f_logs else raw_logs
            docs_pre = f_docs.result()

        if session_id:
            save_pod_context(session_id, name, desc, raw_logs)
    else:
        docs_pre = get_vector_context(query, "UNKNOWN")

    logs            = extract_relevant_logs(raw_logs)
    signals         = extract_signals(logs)
    confidence_type = classify_confidence(signals)

    docs_raw = (
        get_vector_context(query, confidence_type)
        if confidence_type != "UNKNOWN"
        else docs_pre
    )

    return {
        "pod_info":        pod_info,
        "health":          health,
        "desc":            desc,
        "logs":            logs,
        "signals":         signals,
        "confidence_type": confidence_type,
        "docs_context":    _docs_or_fallback(docs_raw),
    }


def build_status_context(matched_status: str, query: str) -> dict:
    affected_pods = get_pods_by_status(matched_status)
    docs_raw      = get_vector_context(query, matched_status.upper())
    return {
        "matched_status": matched_status,
        "affected_pods":  affected_pods,
        "docs_context":   _docs_or_fallback(docs_raw),
    }


def build_cluster_context(query: str) -> dict:
    docs_raw = get_vector_context(query)
    return {
        "cluster":      cluster_health(),
        "diagnostics":  collect_diagnostics(),
        "docs_context": _docs_or_fallback(docs_raw),
    }


def build_knowledge_context(query: str) -> dict:
    docs_raw = get_vector_context(query)
    return {"docs_context": _docs_or_fallback(docs_raw)}


# =========================================================
# 🧠 CORE AGENT
# Orchestrates: normalize → cache check → fast path →
#               intent → context build → prompt → LLM →
#               cache write → response
# =========================================================

def run_query(query: str, session_id: str = None) -> str:

    # ── [10] Disambiguation resolution ───────────────────────────────────
    if session_id:
        candidates = cache_get(f"disambig:{session_id}")
        if candidates:
            q       = query.strip().lower()
            matched = next(
                (c for c in candidates if c.lower() == q or c.lower().startswith(q)),
                None
            )
            if matched:
                cache_set(f"disambig:{session_id}", None, ttl=1)
                return run_query(matched, session_id=session_id)
    # ─────────────────────────────────────────────────────────────────────

    # Step 1 — Normalize
    normalized, correction_note = normalize_query(query)
    prefix = f"{correction_note}\n\n" if correction_note else ""

    # Step 2 — Load conversation history
    history      = get_history(session_id) if session_id else []
    history_text = format_history_for_prompt(history)

    # ── [12] Session expiry detection ────────────────────────────────────
    if session_id:
        born_key = f"session_born:{session_id}"
        if not cache_get(born_key):
            cache_set(born_key, "1", ttl=1800)
        elif not history and not get_active_pod(session_id):
            prefix = "⚠️ Your previous session expired (30 min idle). Starting a fresh session.\n\n" + prefix
    # ─────────────────────────────────────────────────────────────────────

    # Step 3 — Cache check
    cache_key = "query:" + hashlib.md5(
        f"{session_id or ''}:{normalized.strip()}".encode()
    ).hexdigest()

    cached = cache_get(cache_key)
    if cached:
        logging.info("✅ Cache hit")
        return prefix + cached

    # ── [11][14] kubectl command detection ───────────────────────────────
    kubectl_cmd = extract_kubectl_command(normalized)

    if kubectl_cmd:
        if not is_safe_kubectl(kubectl_cmd):
            return prefix + (
                f"⚠️ Only read-only kubectl commands are allowed "
                f"(get, describe, logs, top, explain).\n"
                f"Blocked: `{kubectl_cmd}`"
            )

        logging.info(f"⚙️ Running kubectl: {kubectl_cmd}")
        cmd_output = run_kubectl(kubectl_cmd)

        kubectl_prompt = f"""You are a senior Kubernetes SRE.

The user ran this command:
{kubectl_cmd}

Real output:
{cmd_output}

Conversation history:
{history_text}

Provide:
1. Summary      — what the output tells us about the pod/resource state
2. Details      — structured breakdown of key fields (status, events, restarts, image, etc.)
3. Observations — any issues, anomalies, or recommended next steps

Be direct and actionable. Use only the real output above — do not invent any data."""

        try:
            response = client.chat.completions.create(
                model=os.getenv("MODEL_NAME", "gpt-4.1"),
                messages=[
                    {"role": "system", "content": "You are a senior Kubernetes SRE assistant."},
                    {"role": "user",   "content": kubectl_prompt}
                ],
                temperature=0.2,
                max_tokens=1500,
            )

            usage  = response.usage
            result = response.choices[0].message.content

            log_event({
                "query":             normalized,
                "intent":            "kubectl",
                "latency_ms":        0,
                "status":            "success",
                "tokens_prompt":     usage.prompt_tokens,
                "tokens_completion": usage.completion_tokens,
                "tokens_total":      usage.total_tokens,
                "model":             os.getenv("MODEL_NAME", "gpt-4.1"),
            })

            if session_id:
                append_turn(session_id, normalized, result)

            cache_set(cache_key, result, ttl=30)
            return prefix + result

        except Exception as e:
            logging.error(f"LLM error on kubectl output: {e}")
            return prefix + f"⚙️ Command output:\n```\n{cmd_output}\n```"
    # ─────────────────────────────────────────────────────────────────────

    # ── [13] Node recommendation fast path ───────────────────────────────
    # Intercept before intent detection — these queries look like knowledge
    # questions ("which node...") but need live node + pod data.
    # Must come BEFORE handle_simple_queries() which has a node status check.
    if is_node_recommendation_query(normalized):
        logging.info("🖥️ Node recommendation query detected")
        pods   = get_pods_session(session_id)
        nodes  = get_nodes_session(session_id)
        result = analyse_nodes_for_deployment(pods, nodes)
        if session_id:
            append_turn(session_id, normalized, result)
        cache_set(cache_key, result, ttl=60)
        return prefix + result
    # ─────────────────────────────────────────────────────────────────────

    # Step 4 — Query type classification
    query_type = classify_query_type(normalized)

    # Step 5 — Generic fast path (node/pod listings, no LLM)
    fast = handle_simple_queries(normalized)
    if fast:
        result = fast
        if session_id:
            append_turn(session_id, normalized, result)
        cache_set(cache_key, result, ttl=TTL_BY_INTENT["informational"])
        return prefix + result

    # Step 5.1 — Pod status fast path (no LLM)
    if query_type == "status_check":
        pod_name = extract_pod_name(normalized)

        if isinstance(pod_name, dict) and pod_name.get("ambiguous"):
            candidates = pod_name["candidates"]
            names      = "\n".join(f"  {i+1}. {n}" for i, n in enumerate(candidates))
            result     = f"🤔 Multiple pods match your query. Which one did you mean?\n\n{names}"
            if session_id:
                cache_set(f"disambig:{session_id}", candidates, ttl=300)
                append_turn(session_id, normalized, result)
            return prefix + result

        if pod_name:
            pods     = get_pods_session(session_id)
            pod_info = next((p for p in pods if pod_name in p["name"]), None)
            if pod_info:
                result = format_pod_status(pod_info)
                if session_id:
                    append_turn(
                        session_id, normalized, result,
                        metadata={
                            "pod_name":  pod_info["name"],
                            "namespace": pod_info["namespace"],
                            "pod_info":  pod_info,
                        }
                    )
                    set_active_pod(session_id, pod_info)
                cache_set(cache_key, result, ttl=30)
                return prefix + result

    # Step 6 — Intent detection
    intent = detect_intent_llm(normalized)
    logging.info(f"Query: {normalized} | Intent: {intent} | Type: {query_type}")

    model  = MODEL_BY_INTENT.get(intent, os.getenv("MODEL_NAME", "gpt-4.1"))
    prompt = None

    # =========================================================
    # 🔍 DIAGNOSTIC FLOW
    # =========================================================
    if intent == "diagnostic":
        pod_name = extract_pod_name(normalized)
        pod_info = None

        if isinstance(pod_name, dict) and pod_name.get("ambiguous"):
            candidates = pod_name["candidates"]
            names      = "\n".join(f"  {i+1}. {n}" for i, n in enumerate(candidates))
            result     = f"🤔 Multiple pods match your query. Which one did you mean?\n\n{names}"
            if session_id:
                cache_set(f"disambig:{session_id}", candidates, ttl=300)
                append_turn(session_id, normalized, result)
            return prefix + result

        if session_id and not pod_name:
            last_ctx = get_last_pod_context(session_id)
            if last_ctx:
                pod_info = last_ctx if "name" in last_ctx else last_ctx.get("pod_info")

        if pod_name:
            pods     = get_pods_session(session_id)
            pod_info = next((p for p in pods if pod_name in p["name"]), None)
            if not pod_info:
                return prefix + f"⚠️ Pod '{pod_name}' not found in cluster."

        if pod_info:
            if session_id:
                set_active_pod(session_id, pod_info)
            ctx    = build_pod_context(pod_info, normalized, query_type, session_id)
            prompt = build_pod_prompt(ctx, normalized, history_text)

        else:
            matched_status = next(
                (s for s in FAILURE_STATES if s in normalized), None
            )
            if matched_status:
                ctx = build_status_context(matched_status, normalized)
                if not ctx["affected_pods"]:
                    result = (
                        f"✅ No pods found in {matched_status.upper()} state.\n\n"
                        f"Validate: kubectl get pods -A | grep -i {matched_status}"
                    )
                    if session_id:
                        append_turn(session_id, normalized, result)
                    return prefix + result
                prompt = build_status_prompt(ctx, normalized, history_text)
            else:
                ctx    = build_cluster_context(normalized)
                prompt = build_cluster_prompt(ctx, normalized, history_text)

    # =========================================================
    # 📘 INFORMATIONAL FLOW
    # =========================================================
    elif intent == "informational":
        cluster = cluster_health()
        prompt  = build_informational_prompt(cluster, normalized, history_text)

    # =========================================================
    # 📚 KNOWLEDGE FLOW
    # =========================================================
    else:
        ctx = build_knowledge_context(normalized)
        if ctx["docs_context"] == "No runbook available for this issue.":
            return prefix + "⚠️ No documentation found for this query."
        prompt = build_knowledge_prompt(ctx, normalized, history_text)

    # =========================================================
    # 🤖 LLM CALL
    # =========================================================
    try:
        start_time = time.time()

        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": "You are a senior Kubernetes SRE assistant."},
                {"role": "user",   "content": prompt}
            ],
            temperature=0.2,
            max_tokens=1500,
        )

        latency = int((time.time() - start_time) * 1000)
        usage   = response.usage

        log_event({
            "query":             normalized,
            "intent":            intent,
            "latency_ms":        latency,
            "status":            "success",
            "tokens_prompt":     usage.prompt_tokens,
            "tokens_completion": usage.completion_tokens,
            "tokens_total":      usage.total_tokens,
            "model":             model,
        })

        result = response.choices[0].message.content

        if session_id:
            append_turn(session_id, normalized, result)

        ttl = TTL_BY_INTENT.get(intent, 300)
        cache_set(cache_key, result, ttl=ttl)

        return prefix + result

    except Exception as e:
        log_event({
            "query":      normalized,
            "intent":     intent,
            "latency_ms": 0,
            "status":     "error",
        })
        logging.error(f"LLM error: {e}")
        return prefix + "⚠️ Error occurred while generating response."


# =========================================================
# CLI
# =========================================================
def main():
    if len(sys.argv) < 2:
        print("Usage:")
        print("  Single query : python -m ingest.ask 'your query'")
        print("  Chat mode    : python -m ingest.ask --chat")
        sys.exit(1)

    if sys.argv[1] != "--chat":
        query  = sys.argv[1]
        print(f"[*] Query: {query}")
        result = run_query(query)
        print("\n" + "=" * 50)
        print("KUBESCOUT RESPONSE")
        print("=" * 50 + "\n")
        print(result)
        return

    from ingest.conversation import new_session_id, clear_session
    logging.getLogger().setLevel(logging.WARNING)

    logging.info("🚀 Starting background cluster agent...")
    agent_thread, agent_stop = start_background_agent()

    session_id = new_session_id()
    print(f"\n💬 KubeScout Chat Mode")
    print(f"   Session : {session_id[:8]}...")
    print(f"   Commands: 'exit' to quit · 'reset' to clear history")
    print("=" * 50 + "\n")

    try:
        while True:
            try:
                query = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nGoodbye.")
                break

            if not query:
                continue

            if query.lower() == "exit":
                print("Goodbye.")
                break

            if query.lower() == "reset":
                clear_session(session_id)
                session_id = new_session_id()
                print(f"✅ History cleared. New session: {session_id[:8]}...\n")
                continue

            result = run_query(query, session_id=session_id)
            print(f"\nKubeScout: {result}\n")

    finally:
        agent_stop.set()
        agent_thread.join(timeout=5)
        logging.info("🛑 Cluster agent stopped")


if __name__ == "__main__":
    main()
