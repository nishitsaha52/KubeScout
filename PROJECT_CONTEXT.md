# KubeScout Project Context

Last validated: 2026-07-28

Related documents: [Architecture](ARCHITECTURE.md) · [Codebase map](CODEBASE_MAP.md) · [Development guide](DEVELOPMENT_GUIDE.md) · [Roadmap](ROADMAP.md) · [Codex instructions](AGENTS.md)

## Status vocabulary

- **Implemented**: active code/configuration provides the behavior.
- **Partial**: active code provides part of the behavior or has a known integration gap.
- **Planned**: stated or implied by repository artifacts but not active end to end.
- **Unknown**: repository evidence is insufficient.

## Problem statement

Kubernetes troubleshooting requires correlating rapidly changing workload state, logs, events, and operational guidance. KubeScout aims to provide one conversational interface that answers factual cluster questions quickly and produces evidence-grounded diagnostics when deeper analysis is required.

## Goals

| Status | Goal | Evidence |
|---|---|---|
| **Implemented** | Answer Kubernetes cluster and pod questions through web and CLI interfaces. | `genai-k8s-assistant-front/src/App.js`, `genai-k8s-assistant-back/ingest/main.py`, `genai-k8s-assistant-back/ingest/ask.py` |
| **Implemented** | Avoid LLM calls for selected factual status/listing/recommendation queries. | `handle_simple_queries()`, pod status branch, and node recommendation branch in `ingest/ask.py` |
| **Implemented** | Ground diagnostics in Kubernetes data, logs, events, signals, and retrieved runbooks. | `ingest/ask.py`, `ingest/kube_tools.py`, `ingest/prompt_builders.py` |
| **Implemented** | Keep pod/node snapshots fresh through Kubernetes Watch streams. | `ingest/cluster_agent.py` |
| **Partial** | Let operators add documentation through the UI and retrieve it through RAG. | UI accepts PDF/TXT/JSON, but `ingest/ingest.py` loads only `.txt`. |
| **Partial** | Provide operational health and usage visibility. | Dependency health and JSONL summaries exist; HTTP status semantics, probes, and Prometheus-format metrics do not. |
| **Unknown** | Multi-user, production-grade hosted service. | No authentication, tenant isolation, rate limiting, or production routing contract is present. |

## Intended users

**Inferred**: Kubernetes operators, SREs, platform engineers, and developers who need a concise view of pod/node health or guided diagnosis. This is inferred from the SRE prompts, cluster-wide RBAC, dashboard, and query examples in `ingest/prompt_builders.py`, `k8s-setup/rbac.yml`, and `src/App.js`; the repository does not contain a formal persona specification.

## Current features

### User interfaces

- **Implemented**: React chat with Markdown/code rendering, quick prompts, dark mode, editable/resendable questions, session identifier, and abortable browser request (`src/App.js`).
- **Implemented**: live pod-failure alerts delivered from Redis pub/sub through `/alerts` SSE (`ingest/cluster_agent.py`, `ingest/main.py`, `src/App.js`).
- **Implemented**: cluster-overview bar polling every 30 seconds (`src/ClusterOverview.js`, `/cluster/overview` in `ingest/main.py`).
- **Implemented**: metrics dashboard polling every 10 seconds (`src/MetricsDashboard.js`, `/metrics/summary`).
- **Partial**: document upload and ingestion UI (`src/UploadDocs.js`); file-type behavior is inconsistent with the backend ingestion loader.
- **Implemented**: query CLI and interactive chat CLI (`ingest/ask.py`).

### Query capabilities

- **Implemented**: spelling/term normalization for common Kubernetes failure states.
- **Implemented**: LLM intent classification into diagnostic, informational, and knowledge categories, with keyword fallback.
- **Implemented**: pod-name extraction with exact, partial, and regex matching plus session-scoped disambiguation.
- **Implemented**: deterministic node/pod listings, node status, pod status, absence of a requested failure state, and node deployment recommendations.
- **Implemented**: pod diagnostic context from description/events, recent logs, extracted signals, health classification, conversation context, and RAG.
- **Implemented**: cluster-wide diagnostic context and RAG-assisted knowledge responses.
- **Implemented**: selected read-only `kubectl` commands, with optional Python-implemented `grep`, `head`, `tail`, or simple `awk` filtering.

### State and operations

- **Implemented**: pod/node initial LIST and Watch streams with reconnection/backoff and `410 Gone` re-bootstrap.
- **Implemented**: Redis-backed cluster state, session state, response/detail/log caches, embeddings, disambiguation, heartbeats, and alert cooldowns.
- **Implemented**: ChromaDB persistent collection `k8s_docs`.
- **Implemented**: metrics JSONL persisted under `/app/vectorstore/metrics.log`.
- **Implemented**: Kubernetes deployment, services, read-only RBAC, Redis, and local hostPath-backed persistent volume manifests.

## Technology stack

| Layer | Confirmed implementation |
|---|---|
| Backend | Python 3.10, FastAPI, Uvicorn, Pydantic |
| Kubernetes | `kubernetes` Python client, CoreV1 API, Watch API, bundled `kubectl` v1.29.0 |
| Cache/state | Redis (`redis` Python package); Redis 7 container/manifests |
| Vector retrieval | ChromaDB persistent client; OpenAI embeddings |
| LLM | OpenAI Chat Completions; `gpt-4.1` and `gpt-4.1-mini` defaults |
| Unused alternative LLM | Google GenAI client in `ingest/llm.py`; not imported by active query flow |
| Frontend | React 19, Create React App/react-scripts 5, Axios/fetch, React Markdown, Recharts |
| Serving | nginx frontend container; Uvicorn backend container |
| Deployment | Dockerfiles and Kubernetes YAML; Redis-only Compose file |
| Persistence | Kubernetes hostPath PV/PVC for docs, vectorstore/metrics, and Redis AOF |

Exact declared dependencies are in `genai-k8s-assistant-back/requirements.txt` and `genai-k8s-assistant-front/package.json`.

## Current implementation status

The repository is a working prototype with substantial feature code but no automated backend test suite, no maintained frontend tests, no root build orchestration, no authenticated API boundary, and several production integration/security gaps. The current manifests target one backend and one frontend replica and assume a pre-labelled node plus local hostPath storage.

The `.git` directory was present but had no index, branch ref, or commit history when validated. Consequently, provenance, tracked/untracked state, and historical test status are **Unknown**.

## Supported query categories

| Category | Status | Data path |
|---|---|---|
| Node status/count/list | **Implemented Fast Path** | Cluster Agent Redis state |
| Pod list | **Implemented Fast Path** | Cluster Agent Redis state |
| Specific pod status | **Implemented Fast Path** | Cluster Agent Redis state and session pod resolution |
| Node deployment recommendation | **Implemented Fast Path** | Agent pod/node data and heuristic scoring |
| Explicit failure-state search | **Partial** | Intended Agent-state filter plus RAG/LLM; current `get_cluster_pods()` import defect can break this branch |
| Pod diagnostics | **Implemented** | Agent pod identity + live/cached describe, events, logs + signals + RAG + LLM |
| Cluster diagnostics | **Implemented with inconsistency** | `kube_tools` polling caches/live reads + RAG + LLM, not exclusively Agent state |
| General cluster information | **Implemented** | Some deterministic routes; other queries use cluster data + LLM |
| Kubernetes knowledge | **Implemented** | ChromaDB RAG + LLM; refuses when no documents are found |
| Read-only `kubectl` interpretation | **Implemented** | Local `kubectl` subprocess + LLM; allowed verb check |

## Important design decisions

- Live Kubernetes evidence outranks RAG guidance in diagnostic prompts (`ingest/prompt_builders.py`).
- Selected factual questions bypass both intent-classification and answer-generation LLM calls (`ingest/ask.py`).
- The Cluster Agent uses an initial LIST followed by separate pod/node Watch streams (`ingest/cluster_agent.py`).
- Agent Redis keys are intentionally short-lived and refreshed by events, despite comments describing real-time authority.
- Kubernetes API access is read-only under the supplied RBAC (`k8s-setup/rbac.yml`).
- Sessions are client-generated UUIDs with a 30-minute Redis TTL and at most ten stored turns (`src/App.js`, `ingest/conversation.py`).
- Query and API cache keys include the session identifier to avoid cross-session response reuse (`ingest/ask.py`, `ingest/main.py`).
- Documentation chunks are content-hash identified, making ingestion additive/idempotent for unchanged chunks (`ingest/ingest.py`).
- Missing RAG results are represented internally by `__NO_DOCS__` and converted before prompting (`ingest/ask.py`, `ingest/prompt_builders.py`).

## Limitations and known issues

Observed facts, not recommendations:

- A plaintext API credential exists in `k8s-setup/genai-backend-dep-svc.yml`. Its value is intentionally omitted.
- There is no API authentication, authorization, rate limiting, or tenant boundary.
- Backend upload handling does not validate extension, MIME type, size, or normalized destination path.
- The frontend accepts PDF/JSON, but ingestion reads only `.txt`.
- `/ask` uses SSE framing but emits a completed response in one payload.
- `/health` reports dependency state in JSON but does not set a failing HTTP status.
- Broad exception handlers often return `{"error": ...}` with HTTP 200 and may expose internal error text.
- Fallback UI data is synthetic and can be mistaken for real cluster/metrics data.
- `kube_tools.get_pods_by_status()` references an unimported `get_cluster_pods()`.
- Pod/node Agent keys expire after 60/120 seconds; on a quiet cluster, event-driven refresh and heartbeat behavior can mark valid streams/state stale.
- Events are fetched on demand for pod descriptions; `cluster:events` is not populated by the agent.
- Cluster-wide diagnostics use only the first five problem pods and include up to 1,000 characters of logs per pod.
- Prompt size can grow with the full pod list because `cluster_health()` no longer slices it.
- The frontend expects `/k8s-ai-api`, but checked-in nginx and Kubernetes manifests do not define that proxy/Ingress mapping.
- Redis Compose disables persistence, while the Kubernetes Redis deployment enables AOF.
- No automated project tests or coverage configuration were found.

See [ROADMAP.md](ROADMAP.md) for prioritized remediation.

## External dependencies

- A reachable Kubernetes API and credentials: in-cluster service account first, local kubeconfig fallback.
- Redis.
- Writable ChromaDB/vectorstore and docs locations.
- OpenAI API access for intent classification, embeddings, and generated answers.
- `kubectl` in the runtime image for command interpretation.
- Browser/runtime routing that maps `/k8s-ai-api` to the FastAPI service.
- Cluster node label and local host path assumed by `k8s-setup/`.

Google GenAI/Gemini is a declared dependency but not an active runtime dependency of the main query pipeline.

## Glossary

- **KubeScout**: UI product name for this Kubernetes assistant.
- **Fast Path**: deterministic response branch in `ingest/ask.py` that does not generate an answer with an LLM.
- **Diagnostic Path**: evidence collection plus prompt/LLM flow for a failing pod, failure status, or cluster.
- **Knowledge Path**: ChromaDB retrieval plus an LLM response constrained to retrieved documentation.
- **Informational Path**: counts/listings/status queries; some are Fast Paths, others use an LLM.
- **Cluster Agent**: Watch-based background process in `ingest/cluster_agent.py` that maintains pod/node state in Redis and publishes alerts.
- **Agent state**: Redis values under `cluster:*`, primarily `cluster:pods` and `cluster:nodes`.
- **Active pod**: session-scoped pod stored under `session_active_pod:*` for follow-up resolution.
- **Disambiguation**: session-scoped candidate list used when a partial pod name matches multiple pods.
- **Signal**: rule-extracted log indicator such as image-not-found, authentication, network, OOM, or probe failure.
- **Runbook/RAG context**: retrieved ChromaDB text used as supporting guidance.
- **Confidence type**: heuristic label (`CONFIRMED`, `AUTH`, `NETWORK`, `OOM`, `PROBE`, `LIKELY`, or `UNKNOWN`) used for prompt wording and retrieval enrichment.
