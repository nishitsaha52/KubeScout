# KubeScout Codebase Map

Last validated: 2026-07-28

Related documents: [Project context](PROJECT_CONTEXT.md) · [Architecture](ARCHITECTURE.md) · [Development guide](DEVELOPMENT_GUIDE.md) · [Roadmap](ROADMAP.md)

## Maintained repository tree

Generated dependencies, runtime data, archives, images, and backup copies are omitted.

```text
.
├── AGENTS.md
├── ARCHITECTURE.md
├── CODEBASE_MAP.md
├── DEVELOPMENT_GUIDE.md
├── PROJECT_CONTEXT.md
├── ROADMAP.md
├── genai-k8s-assistant-back/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── verify_db.py
│   ├── ingest/
│   │   ├── ask.py
│   │   ├── cache.py
│   │   ├── cluster_agent.py
│   │   ├── conversation.py
│   │   ├── ingest.py
│   │   ├── kube_tools.py
│   │   ├── llm.py
│   │   ├── main.py
│   │   ├── metrics.py
│   │   └── prompt_builders.py
│   └── redis/
│       └── docker-compose.yaml
├── genai-k8s-assistant-front/
│   ├── Dockerfile
│   ├── nginx.conf
│   ├── package.json
│   ├── package-lock.json
│   ├── README.md
│   ├── public/
│   │   └── index.html
│   └── src/
│       ├── App.js
│       ├── App.css
│       ├── ClusterOverview.js
│       ├── ClusterOverview.css
│       ├── MetricsDashboard.js
│       ├── MetricsDashboard.css
│       ├── UploadDocs.js
│       ├── UploadDocs.css
│       └── index.js
└── k8s-setup/
    ├── genai-backend-dep-svc.yml
    ├── genai-frontend-dep-svc.yml
    ├── genai-pvc.yml
    ├── genai-redis.yml
    └── rbac.yml
```

## Excluded/non-maintained content

- `genai-k8s-assistant-back/genai/`: checked-in Python virtual environment and site packages.
- `genai-k8s-assistant-front/src-bak/`, `Dockerfile-bak`: backup sources.
- `*.tar`, `*.zip`: image/source archives.
- `.env`: local secret-bearing environment file; never inspect or document values.
- Redis data, vectorstore/ChromaDB files, metrics logs, uploaded docs, caches, and build output: runtime/generated state.

## Backend files

| File | Responsibility |
|---|---|
| `ingest/main.py` | FastAPI app, lifecycle, routes, SSE envelopes, upload/ingestion trigger, health, metrics aggregation |
| `ingest/ask.py` | Main query engine, intent/type routing, Fast Paths, kubectl executor, context builders, OpenAI calls, CLI |
| `ingest/cluster_agent.py` | Kubernetes LIST bootstrap, pod/node Watch streams, Redis Agent state, alerts, heartbeats |
| `ingest/kube_tools.py` | CoreV1 client, pod/node/event/log/detail reads, status filtering, diagnostics |
| `ingest/cache.py` | Redis client and JSON `get`/`setex`/delete helpers |
| `ingest/conversation.py` | Session history, active pod, cached pod context, reset, prompt history formatting |
| `ingest/ingest.py` | `.txt` loading/chunking, OpenAI embedding batches, ChromaDB collection writes |
| `ingest/prompt_builders.py` | Pod, status, cluster, knowledge, and informational prompts and evidence rules |
| `ingest/metrics.py` | JSONL metrics append |
| `ingest/llm.py` | Unused Gemini client factory |
| `verify_db.py` | Print ChromaDB collection chunk count |
| `requirements.txt` | Unpinned Python dependencies |
| `Dockerfile` | Python 3.10/Uvicorn backend image with kubectl v1.29.0 |
| `redis/docker-compose.yaml` | Local Redis only; persistence disabled |

## Frontend files

| File | Responsibility |
|---|---|
| `src/index.js` | React root bootstrap |
| `src/App.js` | Chat UI, browser session ID, ask SSE parser, alerts, message actions, view selection |
| `src/ClusterOverview.js` | Overview polling and status card; currently substitutes dummy data on error |
| `src/MetricsDashboard.js` | Metrics polling/charts; currently substitutes dummy data on error |
| `src/UploadDocs.js` | Client file validation, upload, then ingestion trigger |
| `src/*.css` | Component-specific styling and theming |
| `package.json` | CRA commands and React/UI dependencies |
| `nginx.conf` | SPA serving/fallback only |
| `Dockerfile` | Node 18 build and nginx runtime |
| `README.md` | Generic Create React App instructions; not KubeScout architecture documentation |

## API route map

All routes are registered in `genai-k8s-assistant-back/ingest/main.py`.

| Method | Backend path | Frontend consumer | Behavior |
|---|---|---|---|
| GET | `/` | none found | Legacy API/Agent status |
| GET | `/health` | Kubernetes probes are commented out | Dependency/heartbeat report |
| GET | `/alerts` | `src/App.js` | Redis pub/sub to SSE |
| POST | `/ask` | `src/App.js` | Query request to SSE-framed full result |
| GET | `/cluster/overview` | `src/ClusterOverview.js` | Pod/node counts and health |
| POST | `/upload-doc` | `src/UploadDocs.js` | Save uploaded file |
| DELETE | `/session/{session_id}` | reset flow in `src/App.js` | Clear session keys |
| POST | `/ingest` | `src/UploadDocs.js` | Run ingestion and clear answer caches |
| GET | `/metrics` | none found | Last 500 raw metric entries |
| GET | `/metrics/summary` | `src/MetricsDashboard.js` | Aggregated metrics |

Frontend calls add `/k8s-ai-api`; reverse routing is not defined in the checked-in nginx/manifests.

## Core call relationships

```text
main.ask()
└── ask.run_query()
    ├── conversation.get_history()/append_turn()/active-pod helpers
    ├── cache.cache_get()/cache_set()
    ├── handle_simple_queries() / pod status / node recommendation
    │   └── cluster_agent.get_cluster_pods()/get_cluster_nodes()
    ├── detect_intent_llm()
    │   └── OpenAI Chat Completions
    ├── build_pod_context()
    │   ├── kube_tools.describe_pod() → kube_tools.get_events()
    │   ├── kube_tools.get_logs()
    │   ├── extract_signals()
    │   └── get_vector_context() → OpenAI embeddings → ChromaDB
    ├── build_status_context()
    │   └── kube_tools.get_pods_by_status() + RAG
    ├── build_cluster_context()
    │   └── kube_tools.cluster_health()/collect_diagnostics() + RAG
    ├── build_knowledge_context()
    │   └── RAG
    ├── prompt_builders.*
    ├── OpenAI Chat Completions
    └── metrics.log_event()
```

Agent flow:

```text
main.startup()
└── cluster_agent.start_background_agent()
    └── run_agent()
        ├── bootstrap_cluster_state() → Kubernetes LIST → cluster:* Redis
        ├── _watch_pods() → Kubernetes Watch → cluster:pods/heartbeat/alerts
        └── _watch_nodes() → Kubernetes Watch → cluster:nodes/heartbeat
```

Ingestion flow:

```text
UploadDocs → POST /upload-doc → POST /ingest
└── ingest.main()
    ├── load_documents() [*.txt only]
    ├── split_documents()
    ├── Redis embed:* lookup
    ├── OpenAI embeddings
    └── ChromaDB k8s_docs
```

## Kubernetes integration files

- `ingest/cluster_agent.py`: Watch-based state synchronization and alert generation.
- `ingest/kube_tools.py`: direct Kubernetes read APIs.
- `ingest/ask.py`: separately executes allowlisted read-only `kubectl` commands.
- `k8s-setup/rbac.yml`: cluster-wide read-only CoreV1 permissions.
- `k8s-setup/genai-backend-dep-svc.yml`: backend deployment/service/config/secret reference.
- `k8s-setup/genai-frontend-dep-svc.yml`: UI deployment/service.
- `k8s-setup/genai-redis.yml`: Redis deployment/service.
- `k8s-setup/genai-pvc.yml`: local hostPath PV/PVC.

## Redis/cache files

- Connection and serialization: `ingest/cache.py`.
- Agent keys and TTLs: `ingest/cluster_agent.py`.
- Query, embedding, detail, log, and disambiguation keys: `ingest/ask.py`.
- Direct Kubernetes caches: `ingest/kube_tools.py`.
- Session keys: `ingest/conversation.py`.
- API cache/invalidation: `ingest/main.py`.

See [ARCHITECTURE.md](ARCHITECTURE.md#redis-key-strategy-and-ttl-behavior) for the key table.

## RAG, prompt, and LLM files

- `ingest/ingest.py`: ChromaDB ingestion and document embeddings.
- `ingest/ask.py`: query embeddings, retrieval, model selection, prompt dispatch, chat calls.
- `ingest/prompt_builders.py`: reusable prompt templates and evidence rules.
- `ingest/llm.py`: Gemini factory, currently unused.
- `verify_db.py`: collection-count diagnostic.

## Deployment and configuration files

- Backend runtime: `genai-k8s-assistant-back/Dockerfile`.
- Frontend runtime: `genai-k8s-assistant-front/Dockerfile`, `nginx.conf`.
- Local Redis: `genai-k8s-assistant-back/redis/docker-compose.yaml`.
- Kubernetes: all files under `k8s-setup/`.
- Environment names occur in code/manifests; no safe checked-in environment template exists.

## Tests

Status: **Unknown/Absent**.

No project-owned Python test files, pytest configuration, React test files, coverage configuration, or CI workflow were found outside generated dependencies. `npm test` exists because Create React App provides the script. Do not interpret dependency-package tests inside the checked-in virtual environment as KubeScout tests.

## High-change-impact files

- `ingest/ask.py`: central router; affects every query category, cache, session, metrics, RAG, and LLM behavior.
- `ingest/cache.py`: serialization/failure behavior shared by all Redis state.
- `ingest/cluster_agent.py` and `ingest/kube_tools.py`: shared pod/node shapes and cluster truth.
- `ingest/conversation.py`: value encoding and session follow-up semantics.
- `ingest/prompt_builders.py`: answer grounding and remediation wording.
- `ingest/main.py`: public API contract, lifecycle, and data ingestion boundary.
- `src/App.js`: frontend/backend request and SSE/session contract.
- `k8s-setup/rbac.yml`: cluster security boundary.
- `k8s-setup/genai-backend-dep-svc.yml`: environment, secret reference, storage, and runtime contract.
- `requirements.txt`, `package.json`, `package-lock.json`: dependency and build reproducibility.
