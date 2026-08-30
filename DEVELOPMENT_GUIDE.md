# KubeScout Development Guide

Last validated: 2026-07-28

Related documents: [Codex instructions](AGENTS.md) · [Project context](PROJECT_CONTEXT.md) · [Architecture](ARCHITECTURE.md) · [Codebase map](CODEBASE_MAP.md) · [Roadmap](ROADMAP.md)

Commands below are limited to those supported by repository files. Examples use placeholders and contain no credentials, real addresses, or tokens.

## Prerequisites

- Python 3.10 (the backend Dockerfile uses 3.10).
- `pip`.
- Node.js/npm (the frontend Dockerfile uses Node 18).
- Redis 7 or a compatible Redis endpoint.
- A reachable Kubernetes cluster and either:
  - an in-cluster service account, or
  - a deliberately selected local kubeconfig context.
- OpenAI API access for query classification, answer generation, and embeddings.
- Writable docs and vectorstore directories matching the runtime layout.
- Docker for image/local Redis workflows.
- `kubectl` for command-query support and manifest validation.

ChromaDB is embedded in the backend process; there is no separate Chroma service in this repository.

## Environment variables

Documented names only:

| Variable | Required/status | Consumer |
|---|---|---|
| `OPENAI_API_KEY` | Required for active LLM and embedding flows | `ingest/ask.py`, `ingest/ingest.py` |
| `MODEL_NAME` | Optional; default is `gpt-4.1` | `ingest/ask.py` |
| `EMBEDDING_MODEL` | Optional; set explicitly to keep ingestion/retrieval aligned | `ingest/ask.py`, `ingest/ingest.py` |
| `ENV` | Optional; `prod` prevents `ask.py` from loading `.env` | `ingest/ask.py`, Kubernetes ConfigMap |
| `REDIS_HOST` | Optional; default `localhost` | `ingest/cache.py` |
| `REDIS_PORT` | Optional; default `6379` | `ingest/cache.py` |
| `REDIS_DB` | Optional; default `0` | `ingest/cache.py` |
| `GEMINI_API_KEY` | Only required by currently unused `ingest/llm.py` | `ingest/llm.py` |

Do not commit `.env` files. The repository has no safe `.env.example`; creating one is a recommended documentation/security task, provided it contains names and non-secret placeholders only.

## Backend setup

From `genai-k8s-assistant-back/`:

```bash
pip install -r requirements.txt
```

The repository contains a checked-in `genai/` virtual environment built for Linux. Do not rely on, edit, or commit it; create an environment appropriate to the current platform outside that directory.

Important local-layout constraint: active code hard-codes `/app/vectorstore` for ChromaDB and metrics. The Docker/Kubernetes layout supplies it. A host-native run must make that path available/writable or the code must be explicitly changed in a separate task to support configurable paths.

## Redis

Start the repository-provided local Redis service from the backend directory:

```bash
docker compose -f redis/docker-compose.yaml up
```

This Compose file starts Redis only and disables RDB/AOF persistence. It is suitable for disposable development state, not production. Set `REDIS_HOST`, `REDIS_PORT`, and optionally `REDIS_DB` for non-default endpoints.

## Kubernetes connectivity

`get_k8s_client()` in `ingest/kube_tools.py` tries in-cluster configuration first and local kubeconfig second.

Before a local run:

```bash
kubectl config current-context
kubectl auth can-i list pods --all-namespaces
kubectl auth can-i watch pods --all-namespaces
kubectl auth can-i list nodes
```

These are read-only checks. Do not switch context or mutate a cluster without explicit intent. The supplied service account requires read access to pods, pod logs, nodes, and events as declared in `k8s-setup/rbac.yml`.

## Start the Cluster Agent

The normal FastAPI startup starts an in-process Agent automatically (`ingest/main.py`). For standalone investigation, from the backend directory:

```bash
python -m ingest.cluster_agent
```

Do not normally run the standalone Agent at the same time as FastAPI: duplicate Watch streams can race on Redis state and duplicate alerts.

The standalone process writes `cluster_agent.log` in its working directory. Treat logs as potentially sensitive cluster data and do not commit them.

## Document ingestion

Place non-sensitive `.txt` documents in the runtime docs directory and run:

```bash
python -m ingest.ingest
python verify_db.py
```

Confirmed behavior:

- only files ending in `.txt` are loaded;
- sections split on blank lines;
- sections shorter than 50 characters are skipped;
- unchanged chunks are skipped by content hash;
- embeddings are cached in Redis for 24 hours;
- collection name is `k8s_docs`.

The UI accepts PDF and JSON, but the ingestion code does not parse them. Until fixed, use `.txt`. Ensure `EMBEDDING_MODEL` is the same for ingestion and retrieval.

## Start FastAPI

From `genai-k8s-assistant-back/`:

```bash
uvicorn ingest.main:app --host 0.0.0.0 --port 8000
```

Startup may run ingestion synchronously when the vectorstore is empty and will start the Cluster Agent in a background thread. Redis, Kubernetes, the docs/vectorstore path, and OpenAI configuration should be ready first.

Backend image:

```bash
docker build -t k8s-ai-assistant:latest .
```

The image installs `kubectl` v1.29.0 and launches the same Uvicorn command.

## Start the frontend

From `genai-k8s-assistant-front/`:

```bash
npm install
npm start
```

Production build/image:

```bash
npm run build
docker build -t k8s-ai-ui:latest .
```

The UI calls `/k8s-ai-api/*`. The checked-in development/package and nginx configuration does not proxy that prefix. A local reverse proxy or repository change is required to connect a browser-served UI to FastAPI; no supported proxy command is currently documented in the repository.

## Example API and CLI usage

CLI:

```bash
python -m ingest.ask "How many nodes are in the cluster?"
python -m ingest.ask --chat
```

API examples, assuming the API is locally reachable:

```bash
curl http://localhost:8000/health
curl -N -H "Content-Type: application/json" \
  -d '{"query":"list nodes","session_id":"example-session"}' \
  http://localhost:8000/ask
curl -X DELETE http://localhost:8000/session/example-session
```

Do not place credentials, production pod logs, or sensitive resource data in example queries.

## Tests and validation

### Repository-supported checks

Frontend:

```bash
npm test
npm run build
```

No maintained frontend test files were found, so `npm test` may report no tests. `npm run build` is the strongest existing frontend validation.

Backend:

```bash
python verify_db.py
```

There is no repository-defined backend test/lint command. `verify_db.py` validates only that the ChromaDB collection is readable and reports its count.

Kubernetes manifests:

```bash
kubectl apply --dry-run=client -f k8s-setup/
```

Repository hygiene:

```bash
git diff --check
git status --short
```

These Git commands are meaningful only after the repository has an index. At last validation, `.git` had no index or commit history.

## Troubleshooting

### Backend fails during import/startup

- Confirm `/app/vectorstore` exists and is writable; `ingest/ask.py` creates a persistent Chroma client at import time.
- Confirm Python dependencies from `requirements.txt` installed successfully.
- Confirm `OPENAI_API_KEY` is available without printing it.
- Confirm Redis is reachable using the configured host/port.

### Agent is not ready

- Confirm the selected Kubernetes context and read permissions.
- Inspect backend/Agent stderr for bootstrap errors.
- Query `/health` and inspect the Agent/check fields.
- Remember that heartbeats are updated on Watch events, not periodic timers; a quiet cluster can show stale heartbeat keys.

### Failure-state query raises an error

There is a confirmed code defect: `get_pods_by_status()` in `ingest/kube_tools.py` references `get_cluster_pods()` without importing it. Fixing application code is outside this documentation task; see `ROADMAP.md`.

### Cluster overview displays offline/fake resource values

`src/ClusterOverview.js` substitutes static dummy data when the API fails. The backend overview does not return CPU, memory, or `pending`, while the component expects them. Treat the displayed fallback as non-authoritative.

### Document upload succeeds but retrieval cannot find content

- Confirm the uploaded file is `.txt`; PDF/JSON are currently ignored.
- Trigger `/ingest` after upload.
- Run `python verify_db.py`.
- Confirm ingestion and retrieval use the same `EMBEDDING_MODEL`.
- Uploaded content is additive; deleting/replacing a source file does not remove old chunks.

### Browser UI cannot reach the backend

The UI uses `/k8s-ai-api`, but checked-in nginx has no proxy and no Ingress is defined. Verify the external route or implement a reviewed proxy/Ingress change.

### Metrics are empty

Only generated LLM/kubectl success/error paths call `log_event()` consistently. Fast Paths and some early returns are absent from the metrics file. Also confirm `/app/vectorstore` is writable.

## Production considerations

Observed requirements/gaps:

- Rotate the exposed credential and remove it from manifests/history before any use.
- Add authentication/authorization, request size limits, rate limiting, upload validation, safe error responses, and sensitive-data logging policy.
- Separate the Cluster Agent from web replicas or implement leader election before scaling.
- Replace local hostPath storage and fixed node affinity with an environment-appropriate storage/scheduling design.
- Define TLS and `/k8s-ai-api` routing.
- Enable meaningful liveness/readiness probes with correct HTTP status semantics.
- Pin and scan dependencies/images; align Kubernetes client and bundled kubectl versions with supported clusters.
- Add backup/retention policies for ChromaDB, uploaded docs, metrics, and Redis.
- Add NetworkPolicies, pod/container security contexts, and resource/availability controls.

Priorities and evidence are in [ROADMAP.md](ROADMAP.md).
