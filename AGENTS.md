# KubeScout Codex Instructions

Last validated: 2026-07-28

This is the primary persistent instruction file for Codex sessions working on KubeScout. Read [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md), [ARCHITECTURE.md](ARCHITECTURE.md), [CODEBASE_MAP.md](CODEBASE_MAP.md), [DEVELOPMENT_GUIDE.md](DEVELOPMENT_GUIDE.md), and [ROADMAP.md](ROADMAP.md) before making cross-component changes.

## Project purpose

KubeScout is a Kubernetes operations assistant. It combines cached and live cluster evidence, deterministic query paths, documentation retrieval, and an LLM to answer cluster-status, diagnostic, and Kubernetes-knowledge questions. It also provides a React UI, proactive pod-state alerts, document ingestion, and basic usage metrics.

Status: **Implemented**, with the limitations recorded in [ROADMAP.md](ROADMAP.md).

## Repository structure

- `genai-k8s-assistant-back/`: FastAPI API, query engine, Kubernetes integration, Cluster Agent, Redis cache helpers, ChromaDB ingestion, prompts, and backend container files.
- `genai-k8s-assistant-front/`: React/Create React App UI and nginx container.
- `k8s-setup/`: Kubernetes workload, Service, storage, Redis, and RBAC manifests.
- `genai-k8s-assistant-back/genai/`: checked-in Python virtual environment; generated dependency content, not application source.
- `genai-k8s-assistant-front/src-bak/`, `Dockerfile-bak`, archives (`*.tar`, `*.zip`): backups/build artifacts, not active entry points.

See [CODEBASE_MAP.md](CODEBASE_MAP.md) for the maintained-file map.

## Important entry points

- API application: `genai-k8s-assistant-back/ingest/main.py` (`app`).
- Query orchestration and CLI: `genai-k8s-assistant-back/ingest/ask.py` (`run_query()`, `main()`).
- Cluster Agent process: `genai-k8s-assistant-back/ingest/cluster_agent.py` (`run_agent()`, `start_background_agent()`).
- RAG ingestion process: `genai-k8s-assistant-back/ingest/ingest.py` (`main()`).
- React bootstrap: `genai-k8s-assistant-front/src/index.js`.
- Main React component: `genai-k8s-assistant-front/src/App.js`.
- Backend container: `genai-k8s-assistant-back/Dockerfile`.
- Frontend container: `genai-k8s-assistant-front/Dockerfile`.

## Component ownership

- `ingest/main.py`: HTTP/SSE boundary, lifecycle, uploads, health, metrics endpoints.
- `ingest/ask.py`: query normalization, routing, Fast Paths, context assembly, LLM calls, query caching, CLI.
- `ingest/prompt_builders.py`: prompt formats and evidence-ordering instructions.
- `ingest/kube_tools.py`: Kubernetes CoreV1 reads and their direct caches.
- `ingest/cluster_agent.py`: initial LIST, pod/node Watch streams, Redis cluster state, alert publication, watch heartbeats.
- `ingest/cache.py`: Redis connection and JSON cache primitives.
- `ingest/conversation.py`: session history, active pod, short-lived pod context, reset behavior.
- `ingest/ingest.py`: `.txt` loading, chunking, embeddings, ChromaDB writes.
- `ingest/metrics.py`: append-only JSONL event logging.
- `src/App.js`: chat/session/SSE/alert UI and top-level navigation.
- `src/ClusterOverview.js`: cluster-overview polling and presentation.
- `src/MetricsDashboard.js`: metrics polling and charts.
- `src/UploadDocs.js`: upload and ingestion trigger workflow.
- `k8s-setup/`: Kubernetes deployment contract, storage, service account, and read-only RBAC.

## Supported commands

Run commands from the indicated directory. These are the commands explicitly supported by repository files; do not invent additional task aliases.

### Backend

From `genai-k8s-assistant-back/`:

```bash
pip install -r requirements.txt
uvicorn ingest.main:app --host 0.0.0.0 --port 8000
python -m ingest.cluster_agent
python -m ingest.ingest
python -m ingest.ask "your query"
python -m ingest.ask --chat
python verify_db.py
docker build -t k8s-ai-assistant:latest .
docker compose -f redis/docker-compose.yaml up
```

### Frontend

From `genai-k8s-assistant-front/`:

```bash
npm install
npm start
npm test
npm run build
docker build -t k8s-ai-ui:latest .
```

There is no dedicated backend test, lint, format, or type-check command in the repository. The frontend has Create React App's test and build scripts but no maintained test files were found.

### Kubernetes validation and deployment

The manifests can be inspected safely with:

```bash
kubectl apply --dry-run=client -f k8s-setup/
```

Actual `kubectl apply` changes cluster state and requires explicit approval. The checked-in manifests assume cluster-specific node labels and local storage; review them before any deployment.

## Coding conventions observed

- Python modules use snake_case functions, module-level constants, type hints selectively, and sectioned comments.
- Backend code commonly returns plain dictionaries and catches dependency exceptions locally.
- Cache values are JSON-serialized through `cache_set()` and decoded through `cache_get()`.
- React uses functional components and hooks; API paths use the `/k8s-ai-api` prefix.
- Kubernetes reads should remain centralized in `ingest/kube_tools.py` or the Watch Agent, not be scattered through routes/UI code.
- Prompt changes belong in `ingest/prompt_builders.py` unless the prompt is specific to a narrowly scoped execution branch in `ingest/ask.py`.

Preserve the established style in a touched file. Do not copy commented-out legacy implementations as a model for new code.

## Required change discipline

1. Inspect the complete related call path before changing a shared function. At minimum, search its definitions, imports, callers, cache keys, response consumers, and tests.
2. When modifying diagnostic, intent, RAG, or prompt behavior, preserve the deterministic Fast Paths in `handle_simple_queries()`, pod status handling, and node recommendations in `ingest/ask.py`.
3. Do not turn a factual Fast Path into an LLM-dependent path without explicit approval.
4. Keep live Kubernetes state, logs, events, and extracted signals higher priority than retrieved documentation. RAG is advisory context.
5. Keep `kube_tools` and `cluster_agent` pod/node shapes synchronized.
6. Treat Redis key names and value shapes as shared interfaces. Review all readers and writers before changing them.
7. Kubernetes-facing changes must be validated without mutating a real cluster first: unit tests/mocks where available, manifest client dry-run, and read-only commands against a deliberately selected context.
8. Never assume the current kubeconfig context is safe. Confirm the target cluster/namespace before any state-changing command.

## Security restrictions

- Never read aloud, log, paste, commit, or document secret values from `.env`, kubeconfig, Kubernetes Secrets, credentials, tokens, certificates, or private keys.
- `k8s-setup/genai-backend-dep-svc.yml` currently contains a plaintext credential. Treat it as compromised and do not reproduce it. Remediation requires credential revocation/rotation and history cleanup, not merely masking documentation.
- Do not add credentials to manifests or source. Use secret references and an external secret-creation/deployment process.
- Do not broaden `k8s-setup/rbac.yml` beyond read-only access without explicit security review.
- Preserve or strengthen the read-only `kubectl` boundary in `ingest/ask.py`; do not enable mutating verbs, shell execution, or untrusted subprocess composition.
- Treat upload filenames/content as untrusted input.
- Do not expose raw dependency exceptions, filesystem paths, cluster details, logs, or query contents to unauthenticated clients without an explicit decision.

## Files requiring explicit approval

Do not modify these without explicit approval and a stated reason:

- Any `.env`, kubeconfig, Secret, certificate, credential, or private-key file.
- `k8s-setup/rbac.yml` or service-account bindings.
- Dependency lock/manifests: `requirements.txt`, `package.json`, `package-lock.json`.
- Deployment/storage manifests in `k8s-setup/`.
- Dockerfiles and nginx configuration.
- Generated/backed-up content: `genai-k8s-assistant-back/genai/`, `src-bak/`, `*.tar`, `*.zip`, `*-bak`.
- Persistent runtime data under Redis, ChromaDB/vectorstore, metrics, or document volumes.

Application files may be changed only within the user's requested scope.

## Verification expectations

After code changes:

- Run the narrowest relevant checks, then broader supported checks when feasible.
- Backend: at minimum import/compile affected modules in the intended Python environment; exercise affected route/query behavior with dependencies mocked or safely available.
- Frontend: run `npm test` when relevant tests exist and `npm run build` for UI changes.
- Kubernetes: run client-side dry-run for changed manifests and inspect RBAC/storage/context assumptions.
- RAG: verify ingestion and retrieval with non-sensitive test documents; confirm an empty collection fails safely.
- Redis/session changes: verify exact keys, serialization shape, TTL refresh, expiry, and reset behavior.
- Fast Path changes: prove no LLM call is made for covered factual queries.
- Report commands actually run and their results. Never claim tests passed unless they completed successfully.

## Git and scope discipline

- Inspect `git status --short` before and after work when Git metadata supports it.
- Preserve unrelated user changes; do not reset or overwrite them.
- Keep changes limited to the requested scope and avoid opportunistic refactors.
- Do not commit generated environments, runtime data, archives, or secrets.
- Use `git diff --check` before handoff when a Git index exists.
- The repository was initialized without an index, branch ref, or commit history when last validated; verify whether that has changed before relying on Git diffs.

## Known architectural constraints

- The FastAPI process starts an in-process Cluster Agent; running a separate agent simultaneously can duplicate watches and alerts.
- Cluster Agent state is short-lived, not persistent: `cluster:pods` is 60 seconds and `cluster:nodes`/`cluster:last_poll` are 120 seconds.
- Watch heartbeats are event-driven. A quiet cluster can appear stale after 360 seconds even if a watch stream remains connected.
- `cluster:events` is defined but the Watch loop does not populate it.
- Some cluster-wide helpers in `kube_tools.py` use their own live/read caches rather than Cluster Agent state.
- The API uses SSE framing but emits the completed answer as a single token payload.
- The upload UI accepts PDF/JSON, while ingestion loads only `.txt`.
- Metrics are local JSONL on the vectorstore volume, not a Prometheus endpoint.
- Checked-in frontend/nginx/Kubernetes configuration does not define the `/k8s-ai-api` reverse-proxy/Ingress route used by the UI.
- One backend replica is declared. Scaling would start one Watch Agent per API process unless the architecture is separated.
