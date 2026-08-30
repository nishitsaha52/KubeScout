# KubeScout

KubeScout is an AI-assisted Kubernetes operations tool for cluster visibility, troubleshooting, and runbook-based guidance. It combines live Kubernetes data, a Redis-backed watch agent, deterministic fast paths, ChromaDB retrieval, and OpenAI models behind a FastAPI API and React interface.

> [!IMPORTANT]
> KubeScout is a working prototype, not a production-ready control plane. The repository currently has no authentication or tenant isolation, and the Kubernetes manifests contain a plaintext credential that must be revoked and removed before deployment. See [Security and known limitations](#security-and-known-limitations).

## Features

- Conversational pod, node, and cluster troubleshooting through the web UI or CLI.
- Deterministic answers for common status, count, listing, and node-placement questions without an answer-generation LLM call.
- Evidence-grounded diagnostics using pod state, events, recent logs, extracted failure signals, and retrieved runbooks.
- Kubernetes `LIST` and `Watch` synchronization for pod and node snapshots in Redis.
- Session-aware follow-up questions, pod-name disambiguation, and 30-minute conversation context.
- Proactive pod failure alerts over Redis pub/sub and Server-Sent Events (SSE).
- Text-runbook ingestion with OpenAI embeddings and persistent ChromaDB retrieval.
- Cluster overview, document upload, and JSONL-based usage metrics in the React UI.
- Interpretation of an allowlisted set of read-only `kubectl` commands.

## Architecture

```mermaid
flowchart LR
    UI["React UI"] -->|"HTTP / SSE via /k8s-ai-api"| API["FastAPI"]
    API --> Query["Query engine"]
    Query --> Redis["Redis cache and session state"]
    Query --> K8s["Kubernetes API"]
    Query --> Chroma["ChromaDB runbooks"]
    Query --> OpenAI["OpenAI chat and embeddings"]
    Agent["Cluster Agent"] -->|"LIST + Watch"| K8s
    Agent --> Redis
    Agent -->|"alerts"| API
    Ingest["Document ingestion"] --> Chroma
    Ingest --> OpenAI
```

The main request path is:

1. Normalize the query and load session context.
2. Serve a cached response or a deterministic fast path when possible.
3. Classify other requests as diagnostic, informational, or knowledge queries.
4. Assemble live cluster evidence and, where relevant, retrieved documentation.
5. Generate a structured response and record model usage metrics.

Live cluster evidence is intentionally ranked above retrieved runbook content in diagnostic prompts.

## Technology stack

| Area | Technology |
|---|---|
| API and query engine | Python 3.10, FastAPI, Uvicorn, Pydantic |
| Kubernetes integration | Kubernetes Python client, CoreV1 `LIST`/`Watch`, `kubectl` 1.29 in the backend image |
| Cache and state | Redis 7 |
| Retrieval | ChromaDB with OpenAI embeddings |
| LLM | OpenAI Chat Completions (`gpt-4.1` and `gpt-4.1-mini` defaults) |
| Frontend | React 19, Create React App, React Markdown, Recharts |
| Packaging | Docker, nginx, Kubernetes manifests |

## Repository layout

```text
.
├── genai-k8s-assistant-back/
│   ├── ingest/
│   │   ├── main.py              # FastAPI routes and lifecycle
│   │   ├── ask.py               # Query routing, RAG, LLM, CLI, kubectl guard
│   │   ├── cluster_agent.py     # Kubernetes watches, Redis state, alerts
│   │   ├── kube_tools.py        # Kubernetes reads, logs, events, diagnostics
│   │   ├── ingest.py            # Text chunking, embeddings, ChromaDB writes
│   │   ├── conversation.py      # Session and active-pod context
│   │   ├── cache.py             # Redis helpers
│   │   └── prompt_builders.py   # Evidence-grounded prompts
│   ├── data/docs/               # Bundled text runbooks
│   └── redis/docker-compose.yaml
├── genai-k8s-assistant-front/   # React UI and nginx image
├── k8s-setup/                   # Workloads, services, storage, Redis, and RBAC
└── docs/                        # Architecture, development, roadmap, and code map
```

## Prerequisites

- Python 3.10 and `pip`
- Node.js 18 and npm
- Docker, if using the provided Redis service or container images
- Redis 7 or a compatible Redis endpoint
- A deliberately selected Kubernetes context, or an in-cluster service account
- OpenAI API access
- `kubectl` for command interpretation and manifest validation
- Writable `/app/vectorstore` and `/app/data/docs` paths for the backend runtime

ChromaDB is embedded in the backend; it does not require a separate service.

## Configuration

Create a local `.env` from `genai-k8s-assistant-back/.env.example` and keep it out of version control.

| Variable | Required | Default / purpose |
|---|---:|---|
| `OPENAI_API_KEY` | Yes | OpenAI chat and embedding access |
| `MODEL_NAME` | No | `gpt-4.1` for diagnostic and knowledge responses |
| `EMBEDDING_MODEL` | Recommended | Set one model explicitly for both ingestion and retrieval |
| `REDIS_HOST` | No | `localhost` |
| `REDIS_PORT` | No | `6379` |
| `REDIS_DB` | No | `0` |
| `ENV` | No | Set to `prod` to prevent `ask.py` from loading `.env` |
| `GEMINI_API_KEY` | No | Used only by the inactive Gemini helper |

The ingestion and retrieval code currently have different embedding-model defaults. Always set `EMBEDDING_MODEL` explicitly before building or querying an index.

## Development setup

### 1. Install the backend

Create and activate a Python virtual environment suitable for your platform, then run:

```bash
cd genai-k8s-assistant-back
pip install -r requirements.txt
```

The backend currently uses absolute `/app/...` storage paths. Host-native development must provide writable `/app/vectorstore` and `/app/data/docs` paths; the Docker and Kubernetes layouts are designed around this convention.

### 2. Start Redis

From `genai-k8s-assistant-back/`:

```bash
docker compose -f redis/docker-compose.yaml up
```

This service is intended for disposable development state and has Redis persistence disabled.

### 3. Verify Kubernetes access

KubeScout tries in-cluster configuration first and then the active local kubeconfig. Confirm the context and read permissions before starting it:

```bash
kubectl config current-context
kubectl auth can-i list pods --all-namespaces
kubectl auth can-i watch pods --all-namespaces
kubectl auth can-i list nodes
```

KubeScout needs read access to pods, pod logs, nodes, and events. The supplied RBAC is cluster-wide but read-only.

### 4. Ingest runbooks

Only `.txt` files are currently indexed. Place non-sensitive files under `genai-k8s-assistant-back/data/docs/`, then run:

```bash
python -m ingest.ingest
python verify_db.py
```

Documents are split on blank lines, sections shorter than 50 characters are skipped, and unchanged chunks are deduplicated by content hash.

### 5. Start the API

From `genai-k8s-assistant-back/`:

```bash
uvicorn ingest.main:app --host 0.0.0.0 --port 8000
```

FastAPI starts the Cluster Agent in-process. Do not also run `python -m ingest.cluster_agent` unless you intentionally want a standalone agent; running both creates duplicate watches and may duplicate alerts.

### 6. Start the frontend

In another terminal:

```bash
cd genai-k8s-assistant-front
npm install
npm start
```

The UI calls `/k8s-ai-api/*`, while FastAPI exposes unprefixed routes such as `/ask`. The checked-in CRA/nginx/Kubernetes configuration does not provide this proxy or an Ingress. Add an external reverse-proxy rule that maps `/k8s-ai-api/*` to the backend and strips the prefix before expecting the UI to connect.

## Usage

### CLI

From `genai-k8s-assistant-back/`:

```bash
python -m ingest.ask "How many nodes are in the cluster?"
python -m ingest.ask --chat
```

Example questions:

- `List all pods that are not running.`
- `Why is checkout-api-7d9f8 restarting?`
- `Which node is the best target for a new deployment?`
- `What does CrashLoopBackOff mean according to the runbooks?`
- `Run kubectl get pods -A and summarize the result.`

### HTTP API

```bash
curl http://localhost:8000/health

curl -N -H "Content-Type: application/json" \
  -d '{"query":"list nodes","session_id":"example-session"}' \
  http://localhost:8000/ask

curl -X DELETE http://localhost:8000/session/example-session
```

`POST /ask` uses SSE framing, but the backend currently sends the completed answer in one token event rather than streaming model tokens incrementally.

### API routes

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/health` | Redis, ChromaDB, Kubernetes, and watch status |
| `GET` | `/alerts` | Pod-failure alert stream over SSE |
| `POST` | `/ask` | Session-aware query endpoint over SSE |
| `GET` | `/cluster/overview` | Pod/node summary from agent state |
| `POST` | `/upload-doc` | Save a document to the runtime docs directory |
| `POST` | `/ingest` | Run ingestion and invalidate answer caches |
| `DELETE` | `/session/{session_id}` | Reset conversation state |
| `GET` | `/metrics` | Last 500 JSONL metric records |
| `GET` | `/metrics/summary` | Aggregated usage, model, token, latency, and error data |

## Containers and Kubernetes

Build the images from their component directories:

```bash
# genai-k8s-assistant-back/
docker build -t k8s-ai-assistant:latest .

# genai-k8s-assistant-front/
docker build -t k8s-ai-ui:latest .
```

Before using the Kubernetes manifests, inspect their node affinity, hostPath storage, image names, service exposure, and credential handling. A safe client-side validation is:

```bash
kubectl apply --dry-run=client -f k8s-setup/
```

The manifests target a single backend replica, a single frontend replica, Redis, read-only cluster RBAC, and node-local persistent storage. They are environment-specific and should not be applied unchanged to a production cluster.

## Validation

The repository has no maintained backend test suite or CI workflow. Available checks are:

```bash
# Backend: verifies that the ChromaDB collection can be read
python verify_db.py

# Frontend
npm test
npm run build

# Kubernetes manifests
kubectl apply --dry-run=client -f k8s-setup/
```

No project-owned frontend test files are currently present, so `npm test` may report that no tests were found. `npm run build` is the strongest existing frontend check.

## Security and known limitations

- A plaintext credential exists in `k8s-setup/genai-backend-dep-svc.yml`. Treat it as compromised: revoke and rotate it, remove it from repository history/artifacts, and use external secret injection.
- There is no authentication, authorization, rate limiting, or tenant isolation.
- The upload route does not yet enforce safe filenames, MIME type, extension, or file-size limits.
- The UI accepts PDF, TXT, and JSON, but ingestion only processes `.txt` files.
- `/health` reports dependency failures in its body but still returns HTTP 200.
- Some route errors expose dependency exception text and also return HTTP 200.
- Redis agent snapshots and watch heartbeats can expire on a quiet cluster because refreshes are event-driven.
- `get_pods_by_status()` references an unimported agent-state reader, which can break explicit failure-state queries.
- The overview and metrics UIs use synthetic fallback values when their APIs fail; do not treat fallback values as cluster evidence.
- Every API process starts a Cluster Agent, so scaling the backend duplicates Kubernetes watches and alert producers.
- Metrics are stored as local JSONL and include normalized query text; treat the file as potentially sensitive.

See the [roadmap](docs/ROADMAP.md) for the prioritized remediation plan.

## Project documentation

- [Project context](docs/PROJECT_CONTEXT.md) — goals, implemented capabilities, and constraints
- [Architecture](docs/ARCHITECTURE.md) — request flows, state contracts, and deployment design
- [Codebase map](docs/CODEBASE_MAP.md) — file ownership and call relationships
- [Development guide](docs/DEVELOPMENT_GUIDE.md) — detailed local setup and troubleshooting
- [Roadmap](docs/ROADMAP.md) — known defects and prioritized improvements
