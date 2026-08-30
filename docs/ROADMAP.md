# KubeScout Roadmap

Last validated: 2026-07-28

Related documents: [Project context](PROJECT_CONTEXT.md) · [Architecture](ARCHITECTURE.md) · [Codebase map](CODEBASE_MAP.md) · [Development guide](DEVELOPMENT_GUIDE.md)

This file separates observed implementation state from recommendations. Priorities mean:

- **P0** — security, correctness, or data-loss risk.
- **P1** — required for a reliable working release.
- **P2** — maintainability and operational improvement.
- **P3** — future enhancement.

## Confirmed completed capabilities

| Status | Capability | Evidence |
|---|---|---|
| **Implemented** | FastAPI routes for chat, health, alerts, overview, uploads, ingestion, sessions, and metrics | `genai-k8s-assistant-back/ingest/main.py` |
| **Implemented** | React chat, overview, metrics, and upload interfaces | `genai-k8s-assistant-front/src/` |
| **Implemented** | Kubernetes pod/node bootstrap and Watch streams | `ingest/cluster_agent.py` |
| **Implemented** | Read-only Kubernetes CoreV1 access and supplied RBAC | `ingest/kube_tools.py`, `k8s-setup/rbac.yml` |
| **Implemented** | Deterministic Fast Paths for selected factual queries and node recommendations | `ingest/ask.py` |
| **Implemented** | Diagnostic context using pod state, details/events, logs, signals, RAG, and LLM | `ingest/ask.py`, `ingest/prompt_builders.py` |
| **Implemented** | RAG ingestion/retrieval for `.txt` documents using ChromaDB/OpenAI embeddings | `ingest/ingest.py`, `ingest/ask.py` |
| **Implemented** | Thirty-minute session history/active-pod context and pod disambiguation | `ingest/conversation.py`, `ingest/ask.py` |
| **Implemented** | Redis alert pub/sub with suppression/cooldown | `ingest/cluster_agent.py`, `ingest/main.py` |
| **Implemented** | JSONL model/intent/token/latency metrics and UI summaries | `ingest/metrics.py`, `ingest/main.py`, `src/MetricsDashboard.js` |
| **Implemented** | Kubernetes/Docker deployment artifacts for one backend, UI, and Redis | `Dockerfile` files, `k8s-setup/` |

## Partially implemented capabilities

| Priority | Status | Finding and evidence | Recommended completion |
|---|---|---|---|
| P1 | **Partial** | UI accepts PDF/TXT/JSON, while `ingest/ingest.py` reads only `.txt` (`src/UploadDocs.js`). | Align accepted types with actual parsers or implement secure PDF/JSON extraction. |
| P1 | **Partial** | UI requires `/k8s-ai-api`, but checked-in nginx/Kubernetes files provide no proxy/Ingress. | Define and test one environment-neutral routing contract. |
| P1 | **Partial** | SSE API returns a completed answer in one payload (`ingest/main.py`). | Either implement actual token streaming or document/use normal JSON semantics. |
| P1 | **Partial** | Health performs dependency checks but returns HTTP 200 even when unhealthy; Kubernetes probes are commented (`ingest/main.py`, backend manifest). | Use readiness/liveness-specific status codes and enable reviewed probes. |
| P1 | **Partial** | Watch handles pods/nodes only; `cluster:events` is never maintained (`ingest/cluster_agent.py`). | Remove the unused claim/key or implement event watch/polling with bounded retention. |
| P1 | **Partial** | Agent state is not used uniformly; broad cluster helpers call `get_pods()`/`get_nodes()` (`ingest/kube_tools.py`). | Define one source-of-truth interface and consistent fallback semantics. |
| P2 | **Partial** | Metrics omit Fast Paths/cache hits and are JSONL rather than scrapeable telemetry. | Add consistent request instrumentation and a bounded/exportable metrics design. |
| P2 | **Partial** | Gemini client/dependencies exist but are unused (`ingest/llm.py`, `requirements.txt`). | Remove dead integration or implement an explicit provider abstraction. |

## Known defects and technical debt

| Priority | Status | Defect/evidence | Recommended action |
|---|---|---|---|
| P0 | **Implemented defect** | `k8s-setup/genai-backend-dep-svc.yml` contains a plaintext API credential. | Revoke/rotate it immediately, remove it from the manifest and any history/artifacts, and adopt external secret injection. |
| P0 | **Implemented defect** | `/upload-doc` joins an untrusted filename directly to `/app/data/docs` and lacks backend validation (`ingest/main.py`). | Normalize to a safe basename/generated name; enforce allowlist, size, content validation, overwrite policy, and atomic writes. |
| P1 | **Implemented defect** | `get_pods_by_status()` calls `get_cluster_pods()` without importing it (`ingest/kube_tools.py`). | Add a cycle-safe Agent-state dependency or relocate filtering to a shared state interface; add regression tests. |
| P1 | **Inconsistency** | Retrieval default embedding model differs from ingestion default (`ingest/ask.py`, `ingest/ingest.py`). | Centralize configuration and fail startup when stored/query embedding dimensions do not match. |
| P1 | **Correctness risk** | Agent state TTLs (60/120 seconds) refresh only on bootstrap/events; quiet clusters can lose cached state. Heartbeats are also event-driven (`ingest/cluster_agent.py`). | Refresh keys/heartbeats periodically or store state persistently with explicit staleness metadata. |
| P1 | **Correctness risk** | `/cluster/overview` falls back to live nodes when fewer than two are cached, invalid for legitimate one-node clusters (`ingest/main.py`). | Base fallback on missing/stale state, not an assumed minimum cluster size. |
| P1 | **Correctness risk** | Frontend overview expects `pending`, `cpu`, and `memory`, which backend does not return; fallback data is synthetic (`src/ClusterOverview.js`, `ingest/main.py`). | Align the schema and show explicit unavailable/offline states without invented values. |
| P1 | **Correctness risk** | Broad route errors return HTTP 200 and raw exception text (`ingest/main.py`). | Use typed error responses, safe messages, and server-side correlation IDs. |
| P1 | **Operational risk** | Every API process starts its own Agent (`ingest/main.py`); scaling replicas duplicates watches and alerts. | Deploy Agent separately or add leadership/ownership. |
| P2 | **Technical debt** | Large commented legacy implementations and backups obscure active code (`ingest/kube_tools.py`, `ingest/conversation.py`, `src-bak/`, `*-bak`). | Remove after Git history/provenance is established. |
| P2 | **Technical debt** | Checked-in Python virtual environment and binary/archive artifacts enlarge/obscure the repository. | Add correct ignore rules and remove generated artifacts from version control/history. |
| P2 | **Data lifecycle gap** | Ingestion only adds chunks; deleted/changed source documents do not remove stale chunks (`ingest/ingest.py`). | Store source metadata and implement safe upsert/delete/reindex behavior. |
| P2 | **Scalability risk** | Full pod lists enter cluster prompts, and only the first five problem pods receive deep diagnostics (`ingest/kube_tools.py`). | Introduce bounded, evidence-preserving selection/summarization with tests. |
| P2 | **Time semantics** | Metrics use naive UTC timestamps and direct file reads (`ingest/metrics.py`, `ingest/main.py`). | Emit timezone-aware UTC and move to structured telemetry/storage. |

## Security and production hardening

| Priority | Status | Task |
|---|---|---|
| P0 | **Planned** | Complete credential incident response: revoke, rotate, scan artifacts/history, and prevent secret commits. |
| P0 | **Planned** | Secure the upload boundary and ensure uploaded documents cannot escape the target directory or exhaust storage/CPU. |
| P1 | **In Progress** | Add JWT user authentication, password hashing, signup/login UI page, and route protection to all API and frontend routes. |
| P1 | **Planned** | Review `kubectl` command parsing beyond the first verb; constrain flags, contexts, namespaces, output size, and sensitive resources. |
| P1 | **Planned** | Redact sensitive query/log/event data from prompts, responses, metrics, and application logs. |
| P1 | **Planned** | Restrict CORS to configured origins and reconcile credentials behavior. |
| P1 | **Planned** | Add TLS, NetworkPolicies, security contexts, read-only root filesystem where feasible, and least-privilege filesystem mounts. |
| P1 | **Planned** | Replace inline Secret data with external secret delivery; keep RBAC read-only and review cluster-wide scope. |
| P2 | **Planned** | Pin and scan Python/npm/container dependencies and establish a controlled upgrade policy. |
| P2 | **Planned** | Add retention, backup, restore, and capacity policies for docs, pgvector, Redis, and metrics. |

## Testing gaps

| Priority | Status | Gap |
|---|---|---|
| P1 | **Planned** | Unit tests for normalization, intent fallback, pod extraction/disambiguation, query type, signal extraction, health scoring, kubectl allowlist/filtering, and node scoring. |
| P1 | **Planned** | Fast Path tests that assert no OpenAI call occurs. |
| P1 | **Planned** | Redis contract tests for serialization, key names, TTL refresh, session expiry/reset, alert cooldown, and cache failure. |
| P1 | **Planned** | Kubernetes mocked tests for shaping, status filtering, Watch ADDED/MODIFIED/DELETED, reconnect, 410 re-bootstrap, and quiet-stream behavior. |
| P1 | **Planned** | API tests for schemas, SSE framing, status codes, upload security, health semantics, cache hits, and dependency failures. |
| P1 | **Planned** | RAG tests for ingestion idempotency, empty/mismatched embeddings, source deletion, retrieval grounding, and prompt fallback. |
| P1 | **Planned** | Frontend tests for SSE parsing, reset/session updates, alert errors, overview schema, and upload workflow. |
| P2 | **Planned** | End-to-end test against disposable Redis and a fake/local Kubernetes API. |
| P2 | **Planned** | Coverage thresholds and CI checks; no CI configuration exists. |

## Observability improvements

| Priority | Status | Task |
|---|---|---|
| P1 | **In Progress** | Integrate Langfuse SDK for LLM tracing, prompt monitoring, cost/token tracking, and query execution spans. |
| P1 | **In Progress** | Implement Prometheus metrics endpoint (`/prometheus/metrics`) and Grafana dashboard visualization for API latency, intent counts, token usage, and pod alerts. |
| P1 | **Planned** | Record every request path, including Fast Path, query/API cache hit, RAG miss, dependency failure, and blocked command, without sensitive content. |
| P1 | **Planned** | Separate liveness from readiness and expose correct HTTP statuses. |
| P1 | **Planned** | Add periodic Agent heartbeat and explicit state age/resourceVersion metrics. |
| P2 | **Planned** | Add structured logging, request/session correlation, latency breakdowns, cache metrics, Watch reconnect counters, and alert delivery metrics. |
| P2 | **Planned** | Export metrics in a standard format and avoid rereading an unbounded JSONL file per request. |
| P2 | **Planned** | Add dashboards/alerts for OpenAI errors, Redis/pgvector failures, stale state, ingestion failures, and token/cost budgets. |

## Documentation gaps

| Priority | Status | Task |
|---|---|---|
| P1 | **Planned** | Create a safe `.env.example` containing names/placeholders only. |
| P1 | **Planned** | Document and implement the `/k8s-ai-api` routing/Ingress contract. |
| P1 | **Planned** | Document supported Kubernetes versions, namespaces/scopes, local path configuration, and production storage choices. |
| P2 | **Planned** | Replace the generic frontend README with KubeScout-specific onboarding that links to these root documents. |
| P2 | **Planned** | Add an API schema/examples document once response and error contracts are stabilized. |
| P2 | **Planned** | Record architecture decisions for Agent ownership, state freshness, RAG source lifecycle, and LLM provider/model policy. |

## Urgent active upgrades (In Progress)

| Priority | Status | Capability / Upgrade | Action |
|---|---|---|---|
| P0 / P1 | **Urgent (In Progress)** | **PostgreSQL + pgvector Migration** | Replace/augment ChromaDB with PostgreSQL + `pgvector` for scalable, production-grade vector RAG retrieval, chunk storage, and cosine similarity query performance. |
| P1 | **In Progress** | **User Authentication & Login Page** | Add JWT user authentication, password hashing, signup/login UI page, and route protection to all API and frontend routes. |
| P1 | **In Progress** | **Langfuse LLM Tracing** | Integrate Langfuse SDK for LLM tracing, prompt monitoring, cost/token tracking, and query execution spans. |
| P1 | **In Progress** | **Prometheus & Grafana Observability** | Implement Prometheus metrics endpoint (`/prometheus/metrics`) and Grafana dashboard visualization for API latency, intent counts, token usage, and pod alerts. |

## Recommended next steps

1. **P0: Urgent pgvector Migration.** Implement PostgreSQL + `pgvector` store (`ingest/pgvector_store.py`) to replace/augment ChromaDB for document embeddings ingestion and RAG retrieval.
2. **P0: Credential and upload security response.** Revoke/rotate the exposed key, remove secret material from repository/history, then secure `/upload-doc`.
3. **P1: User Authentication & Login Page.** Deploy FastAPI JWT auth and React Login UI component to secure all UI and API endpoints.
4. **P1: Observability & Tracing.** Enable Langfuse LLM tracing and Prometheus `/prometheus/metrics` instrumentation.
5. **P1: Establish a minimal automated safety suite.** Start with query routing/Fast Path no-LLM tests and the `get_pods_by_status()` regression.

## Future capabilities

| Priority | Status | Capability |
|---|---|---|
| P3 | **Planned** | True incremental token streaming with cancellation propagated to the model request. |
| P3 | **Planned** | Safe, cited evidence panels linking answers to exact pod events/log excerpts/runbook chunks. |
| P3 | **Planned** | Namespace/user scoping and multi-cluster selection with explicit authorization. |
| P3 | **Planned** | Additional Kubernetes resources beyond CoreV1, under reviewed least-privilege RBAC. |
| P3 | **Planned** | Provider abstraction for alternative LLM/embedding backends if required. |
| P3 | **Planned** | Feedback persistence/evaluation; current thumbs controls are UI-local only (`src/App.js`). |
| P3 | **Planned** | Scheduled ingestion, source connectors, document versioning, and retrieval-quality evaluation. |
