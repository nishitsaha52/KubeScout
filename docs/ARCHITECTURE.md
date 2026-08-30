# KubeScout Architecture

Last validated: 2026-07-28

Related documents: [Project context](PROJECT_CONTEXT.md) · [Codebase map](CODEBASE_MAP.md) · [Development guide](DEVELOPMENT_GUIDE.md) · [Roadmap](ROADMAP.md)

Every implementation claim below names the relevant source or configuration path.

## High-level architecture

```mermaid
flowchart LR
    U["React UI<br/>src/App.js"] -->|"HTTP/SSE via /k8s-ai-api"| A["FastAPI<br/>ingest/main.py"]
    A --> Q["Query engine<br/>ingest/ask.py"]
    Q --> C["Redis cache/state<br/>ingest/cache.py"]
    Q --> K["Kubernetes read layer<br/>ingest/kube_tools.py"]
    Q --> V["ChromaDB<br/>/app/vectorstore"]
    Q --> O["OpenAI chat + embeddings"]
    W["Cluster Agent<br/>ingest/cluster_agent.py"] -->|"LIST + Watch"| API["Kubernetes CoreV1 API"]
    W --> C
    W -->|"Redis pub/sub"| A
    K --> API
    I["Document ingestion<br/>ingest/ingest.py"] --> V
    I --> O
```

Evidence: `genai-k8s-assistant-front/src/App.js`, `genai-k8s-assistant-back/ingest/{main,ask,cache,kube_tools,cluster_agent,ingest}.py`.

## Frontend-to-backend request flow

1. `src/App.js` creates a browser UUID with `crypto.randomUUID()` and sends `{query, session_id}` to `POST /k8s-ai-api/ask`.
2. External routing is expected to strip or route `/k8s-ai-api`; FastAPI itself registers `POST /ask` in `ingest/main.py`. The checked-in `nginx.conf` has no API proxy, and no Ingress is present.
3. `/ask` computes an `api:*` key from session plus lowercase query. A hit is returned through SSE with source `cache`.
4. On a miss, the route runs synchronous `run_query()` in an executor, stores the final string for 120 seconds, and emits the entire result as one `token` event followed by a completion event.
5. `src/App.js` reads SSE lines, accumulates token text, and replaces the streaming placeholder.

Status: **Implemented**, but answer streaming is buffered rather than token-by-token (`ingest/main.py`, `src/App.js`).

Other frontend flows:

- `EventSource("/k8s-ai-api/alerts")` receives Redis pub/sub alerts (`src/App.js`, `ingest/main.py`).
- Cluster overview polls `/cluster/overview` every 30 seconds (`src/ClusterOverview.js`).
- Metrics polls `/metrics/summary` every 10 seconds (`src/MetricsDashboard.js`).
- Upload posts `/upload-doc`, then triggers `/ingest` (`src/UploadDocs.js`).

## FastAPI responsibilities

`genai-k8s-assistant-back/ingest/main.py` owns:

| Route/lifecycle | Responsibility |
|---|---|
| Startup | Ingest when `/app/vectorstore` is missing/empty; start in-process Cluster Agent |
| Shutdown | Set the Cluster Agent stop event |
| `GET /` | Legacy status and Agent metadata |
| `GET /health` | Redis, ChromaDB, Kubernetes, and watch-heartbeat checks |
| `GET /alerts` | SSE bridge from Redis channel `cluster:alerts` |
| `POST /ask` | Session creation, API cache, executor handoff, SSE envelope |
| `GET /cluster/overview` | Pod/node counts from Agent state, with suspicious-node-count live fallback |
| `POST /upload-doc` | Save uploaded file under `/app/data/docs` |
| `DELETE /session/{session_id}` | Clear session-related Redis state |
| `POST /ingest` | Run ingestion and invalidate `query:*`/`api:*` |
| `GET /metrics` | Return up to 500 JSONL metrics records |
| `GET /metrics/summary` | Aggregate daily, intent, model, token, latency, and error statistics |

Health checks return a `healthy` Boolean but do not change the HTTP response code. Most route exceptions return an error dictionary rather than an HTTP error (`ingest/main.py`).

## Query engine and intent routing

```mermaid
flowchart TD
    Q["run_query(query, session_id)"] --> D0{"Pending disambiguation?"}
    D0 -->|resolved| Q
    D0 -->|no| N["Normalize terms/spelling"]
    N --> H["Load history and check query cache"]
    H --> K{"Embedded kubectl?"}
    K -->|read-only| KE["Run command; LLM interprets output"]
    K -->|unsafe| KB["Block"]
    K -->|no| NR{"Node recommendation?"}
    NR -->|yes| NF["Deterministic scoring"]
    NR -->|no| F{"Generic/pod-status Fast Path?"}
    F -->|yes| FR["Structured response; no answer LLM"]
    F -->|no| I["LLM intent classifier; keyword fallback"]
    I --> DI["Diagnostic"]
    I --> IN["Informational"]
    I --> KN["Knowledge"]
    DI --> L["Context + prompt + OpenAI"]
    IN --> L
    KN --> L
```

Evidence: `run_query()`, `detect_intent_llm()`, `detect_intent()`, and helpers in `ingest/ask.py`.

The LLM classifier uses `gpt-4.1-mini`; diagnostic and knowledge generation default to `MODEL_NAME` or `gpt-4.1`, while informational generation uses `gpt-4.1-mini` (`MODEL_BY_INTENT` in `ingest/ask.py`).

## Fast Path

Status: **Implemented**.

Fast Path branches in `ingest/ask.py`:

- node deployment recommendation (`is_node_recommendation_query()`, `analyse_nodes_for_deployment()`),
- node status,
- node count/list,
- pod list,
- specific pod status,
- explicit failure state with zero affected pods.

These use Cluster Agent pod/node state through `get_cluster_pods()`/`get_cluster_nodes()` and format deterministic answers. They can still perform Redis access and session writes, but they do not call the answer-generation LLM. Preserve these branches when changing routing.

Nuance: API-level caching in `ingest/main.py` occurs outside `run_query()`, so repeated Fast Path requests may be served by `api:*`.

## Diagnostic Path

### Specific pod

1. Resolve pod from Agent state, disambiguation, or session active-pod context.
2. Classify query as `status_check`, `log_fetch`, or `full_diagnostic`.
3. For full diagnostics, fetch description/events and logs concurrently; retrieve initial RAG context concurrently.
4. Extract relevant log lines and rule-based signals.
5. Optionally re-query RAG with a signal-specific prefix.
6. Build a prompt that ranks logs/signals above pod details and runbook context.
7. Call OpenAI, log metrics, append the session turn, and cache the response.

Evidence: `build_pod_context()`, `extract_signals()`, `get_vector_context()`, and the diagnostic branch in `ingest/ask.py`; `describe_pod()`, `get_events()`, and `get_logs()` in `ingest/kube_tools.py`; `build_pod_prompt()` in `ingest/prompt_builders.py`.

### Failure-state and cluster-wide

- An explicit failure status calls `build_status_context()` and `get_pods_by_status()`, then RAG and an LLM (`ingest/ask.py`, `ingest/kube_tools.py`).
- A broad diagnostic calls `cluster_health()` and `collect_diagnostics()`, retrieving details/logs for at most five problem pods (`ingest/kube_tools.py`).

Status: **Partial**. `get_pods_by_status()` calls `get_cluster_pods()` without importing it. Broad `cluster_health()` and `detect_problem_pods()` use `get_pods()`/`get_nodes()` rather than the Agent readers, so the historical claim that cached Agent state is the uniform source is not true.

## Knowledge/RAG Path

Status: **Implemented** for `.txt` sources.

`build_knowledge_context()` embeds the query, retrieves up to five ChromaDB chunks, converts empty/error results to a safe fallback, and refuses the knowledge response when no documentation exists. `build_knowledge_prompt()` directs the LLM to answer only from provided documentation (`ingest/ask.py`, `ingest/prompt_builders.py`).

RAG is also supporting context in diagnostic prompts. It is not intended to override live evidence.

## Kubernetes Watch API and Cluster Agent

`ingest/cluster_agent.py` performs:

1. `bootstrap_cluster_state()`: full pod and node LIST, shape objects, seed Redis, capture resource versions.
2. `_watch_pods()`: stream all-namespace pod changes and upsert/delete by UID.
3. `_watch_nodes()`: stream node changes and upsert/delete by node name.
4. Reconnect with exponential backoff; re-bootstrap after a `410 Gone`.
5. Publish selected pod failure transitions to `cluster:alerts`, with pattern suppression and a 30-minute per-pod/status cooldown.

Pod/node watch threads are daemon threads beneath a daemon Cluster Agent thread when started by FastAPI. Startup returns before bootstrap success is known (`ingest/main.py`, `ingest/cluster_agent.py`).

Heartbeats are written only when an event arrives. Their 360-second TTL can expire on quiet streams. Events are not watched; `get_events_all()` is retained but not used by the Watch loop.

## `kube_tools` responsibilities

`ingest/kube_tools.py`:

- creates and memoizes a CoreV1 client, preferring in-cluster config and falling back to local kubeconfig;
- lists and shapes pods/nodes;
- lists warning events for a pod;
- reads pod details and recent logs;
- filters pods by status;
- builds cluster-health payloads and parallel diagnostics;
- applies short Redis caches to direct Kubernetes calls.

Supplied RBAC limits the service account to `get`, `list`, and `watch` on pods, pod logs, nodes, and events (`k8s-setup/rbac.yml`).

The separate `kubectl` executor is in `ingest/ask.py`, not `kube_tools.py`. It allows a fixed set of read-only verbs and avoids `shell=True`, but option parsing is not a complete security policy.

## Redis key strategy and TTL behavior

All writes use `cache_set()`, which calls Redis `SETEX`; there is no persistent/no-TTL cache helper (`ingest/cache.py`).

| Key pattern | TTL | Purpose/evidence |
|---|---:|---|
| `cluster:pods` | 60 s | Agent pod snapshot (`cluster_agent.py`) |
| `cluster:nodes` | 120 s | Agent node snapshot |
| `cluster:last_poll` | 120 s | Bootstrap metadata |
| `cluster:events` | 60 s configured | Reader/key exists; Watch loop does not populate it |
| `watch:pods:heartbeat`, `watch:nodes:heartbeat` | 360 s | Event-driven stream liveness metadata |
| `alert_sent:{pod}:{status}` | 1,800 s | Alert cooldown |
| `session:{id}` | 1,800 s | Up to ten conversation turns |
| `session_active_pod:{id}` | 1,800 s | Follow-up pod resolution |
| `session_snapshot:{id}` | 1,800 s | Implemented helper, but current query data getters do not use it |
| `session_pod_ctx:{id}:{pod}` | 120 s | Description/log reuse |
| `session_born:{id}` | 1,800 s | Session-expiry marker |
| `disambig:{id}` | 300 s | Pod candidates |
| `query:{md5}` | 30–600 s | Query-engine result, intent/path dependent |
| `api:{md5}` | 120 s | API response wrapper cache |
| `embed:{md5}` | 86,400 s | Query/document embeddings |
| `pod_detail:*`, `pod_logs:*` | 30 s | Query-layer live detail/log caches |
| `pods:*`, `nodes`, `events:*`, `describe:*`, `logs:*`, `pods_status:*` | 10–60 s | Kubernetes access-layer caches |

Historical `cluster:*` persistence without TTL is **not implemented**.

## ChromaDB ingestion and retrieval

`ingest/ingest.py`:

- reads `.txt` files from the backend data/docs location;
- splits documents on blank lines and skips sections shorter than 50 characters;
- hashes text to generate stable chunk IDs;
- skips existing collection IDs;
- reuses 24-hour Redis-cached embeddings;
- embeds batches in up to three worker threads;
- writes to persistent ChromaDB collection `k8s_docs`.

`ingest/ask.py` uses a potentially different default embedding model than ingestion: retrieval defaults to `text-embedding-3-small`, while ingestion defaults to `text-embedding-3-large`. The Kubernetes ConfigMap sets one `EMBEDDING_MODEL`, aligning them in that deployment, but local defaults are inconsistent.

Uploaded files are saved by `ingest/main.py`; ingestion is not automatic until `/ingest` is called. The UI does call both endpoints. PDF and JSON parsing are not implemented.

## Conversation/session lifecycle

```mermaid
sequenceDiagram
    participant UI as React UI
    participant API as FastAPI
    participant Q as Query engine
    participant R as Redis
    UI->>API: POST /ask with browser UUID
    API->>Q: run_query(query, session_id)
    Q->>R: load session history / active pod
    Q->>R: refresh history and context TTLs
    API-->>UI: SSE result + session_id
    UI->>API: DELETE /session/{id}
    API->>R: expire session-related keys
    UI->>UI: generate a new UUID
```

Evidence: `src/App.js`, `ingest/main.py`, `ingest/conversation.py`, `ingest/ask.py`.

Sessions are unauthenticated identifiers supplied by the client. History retains ten turns; only the last five, with responses tail-truncated to 200 characters, enter prompts. Session reset writes short-lived empty/null values rather than deleting every key. API and query result caches include the session ID.

## LLM prompts and guardrails

Active LLM client: OpenAI in `ingest/ask.py` and `ingest/ingest.py`. `ingest/llm.py` creates a Gemini client but is unused by active imports.

Prompt controls in `ingest/prompt_builders.py`:

- state an evidence priority: logs/signals, pod facts, then runbook;
- require “Confirmed” only with explicit log evidence and “Likely” for inference;
- prohibit speculation beyond supplied data;
- tell the knowledge path to answer only from retrieved documentation;
- use a structured response format with a single validation command.

Execution guardrail in `ingest/ask.py`: only enumerated read-only `kubectl` verbs are accepted, command execution uses argument arrays without a shell, and supported pipe filters run in Python.

Status: **Partial guardrails**. These are prompt instructions and a simple verb check; there is no output verifier, authorization layer, namespace policy, sensitive-data redaction, or formal remediation allowlist.

## Observability and error handling

- Python logging is configured at INFO and forced to stderr in `ingest/ask.py`.
- LLM successes/errors are appended as JSONL by `ingest/metrics.py`.
- Metrics include intent, model, latency, and token counts on successful generated answers.
- Fast Path/API-cache requests are not consistently logged to metrics.
- `/metrics` and `/metrics/summary` read the file on every request (`ingest/main.py`).
- `/health` checks Redis, ChromaDB, Kubernetes, and watch-heartbeat keys.
- Watch reconnect/backoff and alert publication failures are logged (`ingest/cluster_agent.py`).

Error handling is mostly broad `except Exception`; user routes often return HTTP 200 error dictionaries. Dependency exception strings may leak operational detail. `metrics.log` records full normalized user queries, which may contain sensitive data.

## Deployment architecture

`k8s-setup/` declares:

- one backend Deployment and NodePort Service;
- one frontend Deployment and NodePort Service;
- one Redis Deployment and ClusterIP Service;
- one hostPath PV/PVC shared via subPaths for vectorstore/docs/Redis;
- a service account with cluster-wide read-only CoreV1 RBAC;
- node affinity requiring a repository-specific node label.

The backend mounts `/app/vectorstore` and `/app/data/docs`; metrics share the vectorstore mount. Redis enables AOF in Kubernetes. Health probes are present but commented out. No Ingress, TLS, NetworkPolicy, PodDisruptionBudget, autoscaling, authentication, or external secret integration is defined.

The frontend image serves the CRA build from nginx. Its `nginx.conf` handles SPA fallback only and does not proxy `/k8s-ai-api`. The required external routing is therefore **Unknown/Planned outside this repository**.
