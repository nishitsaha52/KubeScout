# ingest/kube_tools.py

from kubernetes import client, config
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor

try:
    from ingest.cache import cache_get, cache_set
except:
    from cache import cache_get, cache_set


# =========================================================
# 🔌 K8s CLIENT (MERGED)
# =========================================================
@lru_cache()
def get_k8s_client():
    try:
        config.load_incluster_config()
    except:
        config.load_kube_config()

    return client.CoreV1Api()


# =========================================================
# 🧩 GET PODS (STRUCTURED + CACHED)
# limit parameter removed — fetches all pods across all
# namespaces so the Watch agent and ask.py always have
# the complete pod list regardless of cluster size.
# =========================================================
#def get_pods(namespace=None, limit=50):
#    cache_key = f"pods:{namespace}:{limit}"
#    cached = cache_get(cache_key)
#    if cached:
#        return cached
#
#    v1 = get_k8s_client()
#
#    try:
#        if namespace:
#            pods = v1.list_namespaced_pod(namespace)
#        else:
#            pods = v1.list_pod_for_all_namespaces()
#
#        results = []
#
#        for p in pods.items:
#            status = p.status.phase
#
#            if p.status.container_statuses:
#                for c in p.status.container_statuses:
#                    if c.state and c.state.waiting and c.state.waiting.reason:
#                        status = c.state.waiting.reason
#                        break
#                    elif c.state and c.state.terminated and c.state.terminated.reason:
#                        status = c.state.terminated.reason
#                        break
#
#            restarts = sum(
#                c.restart_count for c in (p.status.container_statuses or [])
#            )
#
#            results.append({
#                "namespace": p.metadata.namespace,
#                "name": p.metadata.name,
#                "status": status,
#                "node": p.spec.node_name,
#                "restarts": restarts
#            })
#
#        results = results[:limit]
#
#        cache_set(cache_key, results, ttl=20)
#        return results
#
#    except Exception as e:
#        return [{"error": str(e)}]
#
#def get_pods(namespace=None, limit=50):
#    cache_key = f"pods:{namespace}:{limit}"
#    cached = cache_get(cache_key)
#    if cached:
#        return cached
#
#    v1 = get_k8s_client()
#
#    import json
#
#    try:
#        # 🔥 USE RAW RESPONSE (VERY IMPORTANT)
#        if namespace:
#            resp = v1.list_namespaced_pod(
#                namespace,
#                _preload_content=False
#            )
#        else:
#            resp = v1.list_pod_for_all_namespaces(
#                _preload_content=False
#            )
#
#        data = json.loads(resp.data)
#
#        results = []
#
#        for p in data.get("items", []):
#            status = p["status"].get("phase", "Unknown")
#
#            # container-level override
#            for c in p["status"].get("containerStatuses", []) or []:
#                state = c.get("state", {})
#
#                if "waiting" in state and state["waiting"].get("reason"):
#                    status = state["waiting"]["reason"]
#                    break
#
#                if "terminated" in state and state["terminated"].get("reason"):
#                    status = state["terminated"]["reason"]
#                    break
#
#            restarts = sum(
#                c.get("restartCount", 0)
#                for c in p["status"].get("containerStatuses", [])
#            )
#
#            results.append({
#                "namespace": p["metadata"]["namespace"],
#                "name": p["metadata"]["name"],
#                "status": status,
#                "node": p["spec"].get("nodeName"),
#                "restarts": restarts,
#                "uid": p["metadata"]["uid"],
#            })
#
#        results = results[:limit]   # ← removed in current version
#
#        cache_set(cache_key, results, ttl=20)
#        return results
#
#    except Exception as e:
#        return [{"error": str(e)}]

def get_pods(namespace=None):
    """
    Fetch all pods — no limit cap.
    cache_key no longer includes limit since it's removed.
    uid included for Watch agent upsert/delete identity.
    """
    cache_key = f"pods:{namespace}"
    cached = cache_get(cache_key)
    if cached:
        return cached

    v1 = get_k8s_client()

    import json

    try:
        # USE RAW RESPONSE — avoids SDK object overhead
        if namespace:
            resp = v1.list_namespaced_pod(
                namespace,
                _preload_content=False
            )
        else:
            resp = v1.list_pod_for_all_namespaces(
                _preload_content=False
            )

        data    = json.loads(resp.data)
        results = []

        for p in data.get("items", []):
            status = p["status"].get("phase", "Unknown")

            # container-level status override
            for c in p["status"].get("containerStatuses", []) or []:
                state = c.get("state", {})

                if "waiting" in state and state["waiting"].get("reason"):
                    status = state["waiting"]["reason"]
                    break

                if "terminated" in state and state["terminated"].get("reason"):
                    status = state["terminated"]["reason"]
                    break

            restarts = sum(
                c.get("restartCount", 0)
                for c in p["status"].get("containerStatuses", [])
            )

            results.append({
                "namespace": p["metadata"]["namespace"],
                "name":      p["metadata"]["name"],
                "status":    status,
                "node":      p["spec"].get("nodeName"),
                "restarts":  restarts,
                "uid":       p["metadata"]["uid"],
            })

        # No [:limit] slice — return all pods
        cache_set(cache_key, results, ttl=20)
        return results

    except Exception as e:
        return [{"error": str(e)}]


# =========================================================
# 🧩 GET EVENTS (STRUCTURED + CACHED)
# =========================================================
def get_events(namespace, pod_name):
    cache_key = f"events:{namespace}:{pod_name}"
    cached = cache_get(cache_key)
    if cached:
        return cached

    v1 = get_k8s_client()
    try:
        events = v1.list_namespaced_event(namespace)
        result = [
            {
                "reason": e.reason,
                "message": e.message,
                "count": e.count,
                "type": e.type
            }
            for e in events.items
            if e.involved_object.name == pod_name
            and e.type == "Warning"
        ]

        cache_set(cache_key, result, ttl=30)
        return result

    except Exception as ex:
        return [{"error": str(ex)}]


# =========================================================
# 🚨 DETECT PROBLEM PODS
# =========================================================
#def detect_problem_pods():
#    pods = get_pods()
#
#    return [
#        p for p in pods
#        if isinstance(p, dict) and p.get("status") not in ["Running", "Succeeded"]
#    ]
#def detect_problem_pods():
#    pods = get_cluster_pods()
#
#    return [
#        p for p in pods
#        if isinstance(p, dict) and p.get("status") not in ["Running", "Succeeded"]
#    ]

def detect_problem_pods():
    pods = get_pods()
    return [
        p for p in pods
        if isinstance(p, dict) and p.get("status") not in ["Running", "Succeeded"]
    ]


# =========================================================
# 🔍 GET PODS BY STATUS (CACHED, LOGIC UNCHANGED)
# =========================================================
#def get_pods_by_status(status_filter: str):
#    cache_key = f"pods_status:{status_filter}"
#    cached = cache_get(cache_key)
#    if cached:
#        return cached
#
#    v1 = get_k8s_client()
#
#    try:
#        pods = v1.list_pod_for_all_namespaces()
#        matches = []
#
#        status = status_filter.lower()
#
#        for p in pods.items:
#
#            # -----------------------------------------
#            # 1. Pod Phase
#            # -----------------------------------------
#            phase = (p.status.phase or "").lower()
#
#            if status in ["pending", "running", "failed", "unknown", "succeeded"]:
#                if phase == status:
#
#                    if status == "unknown" and p.status.container_statuses:
#                        all_running = all(
#                            cs.state and cs.state.running
#                            for cs in p.status.container_statuses
#                        )
#                        if all_running:
#                            continue
#
#                    matches.append({
#                        "namespace": p.metadata.namespace,
#                        "name": p.metadata.name,
#                        "status": phase,
#                        "node": p.spec.node_name,
#                        "restarts": sum(
#                            c.restart_count for c in (p.status.container_statuses or [])
#                        )
#                    })
#                    continue
#
#            # -----------------------------------------
#            # 2. Pod-level reason
#            # -----------------------------------------
#            pod_reason = (p.status.reason or "").lower()
#            if pod_reason == status:
#                matches.append({
#                    "namespace": p.metadata.namespace,
#                    "name": p.metadata.name,
#                    "status": pod_reason,
#                    "node": p.spec.node_name,
#                    "restarts": sum(
#                        c.restart_count for c in (p.status.container_statuses or [])
#                    )
#                })
#                continue
#
#            # -----------------------------------------
#            # 3. Container states
#            # -----------------------------------------
#            for cs in (p.status.container_statuses or []):
#
#                reasons = []
#
#                if cs.state:
#                    if cs.state.waiting and cs.state.waiting.reason:
#                        reasons.append(cs.state.waiting.reason.lower())
#
#                    if cs.state.terminated and cs.state.terminated.reason:
#                        reasons.append(cs.state.terminated.reason.lower())
#
#                if cs.last_state:
#                    if cs.last_state.waiting and cs.last_state.waiting.reason:
#                        reasons.append(cs.last_state.waiting.reason.lower())
#
#                    if cs.last_state.terminated and cs.last_state.terminated.reason:
#                        reasons.append(cs.last_state.terminated.reason.lower())
#
#                if any(r == status for r in reasons):
#                    matched_reason = next(r for r in reasons if r == status)
#
#                    matches.append({
#                        "namespace": p.metadata.namespace,
#                        "name": p.metadata.name,
#                        "status": matched_reason,
#                        "node": p.spec.node_name,
#                        "restarts": sum(
#                            c.restart_count for c in (p.status.container_statuses or [])
#                        )
#                    })
#                    break
#
#            # -----------------------------------------
#            # 4. Init container states
#            # -----------------------------------------
#            for cs in (p.status.init_container_statuses or []):
#
#                if cs.state and cs.state.waiting and cs.state.waiting.reason:
#                    if cs.state.waiting.reason.lower() == status:
#                        matches.append({
#                            "namespace": p.metadata.namespace,
#                            "name": p.metadata.name,
#                            "status": status,
#                            "node": p.spec.node_name,
#                            "restarts": sum(
#                                c.restart_count for c in (p.status.container_statuses or [])
#                            )
#                        })
#                        break
#
#        cache_set(cache_key, matches, ttl=20)
#        return matches
#
#    except Exception as e:
#        return [{"error": str(e)}]

def get_pods_by_status(status_filter: str):
    """
    Fast + intelligent status filter using agent data.
    No Kubernetes API calls.
    """
    cache_key = f"pods_status:{status_filter}"
    cached = cache_get(cache_key)
    if cached:
        return cached

    pods   = get_cluster_pods()
    status = status_filter.lower()

    matches = []

    for p in pods:
        pod_status = (p.get("status") or "").lower()
        restarts   = p.get("restarts", 0)

        # -------------------------------------------------
        # 1. Direct phase match
        # -------------------------------------------------
        if status in ["running", "pending", "failed", "succeeded", "unknown"]:
            if pod_status == status:
                matches.append(p)
                continue

        # -------------------------------------------------
        # 2. Common failure states (string match)
        # -------------------------------------------------
        if status in pod_status:
            matches.append(p)
            continue

        # -------------------------------------------------
        # 3. Restart-based heuristics
        # -------------------------------------------------
        if status in ["crashloopbackoff", "crash", "restart"]:
            if restarts > 10:
                matches.append(p)
                continue

        if status in ["severe", "critical"]:
            if restarts > 50:
                matches.append(p)
                continue

        if status in ["warning", "degraded"]:
            if 10 < restarts <= 50:
                matches.append(p)
                continue

        # -------------------------------------------------
        # 4. Image issues (common pattern)
        # -------------------------------------------------
        if status in ["imagepullbackoff", "errimagepull"]:
            if "image" in pod_status or "pull" in pod_status:
                matches.append(p)
                continue

    cache_set(cache_key, matches, ttl=20)
    return matches


# =========================================================
# 📄 DESCRIBE POD (CACHED)
# =========================================================
def describe_pod(namespace, pod_name):
    cache_key = f"describe:{namespace}:{pod_name}"
    cached = cache_get(cache_key)
    if cached:
        return cached

    v1 = get_k8s_client()
    try:
        pod    = v1.read_namespaced_pod(pod_name, namespace)
        result = {
            "name":       pod.metadata.name,
            "namespace":  namespace,
            "status":     pod.status.phase,
            "node":       pod.spec.node_name,
            "containers": [
                {"name": c.name, "image": c.image}
                for c in pod.spec.containers
            ],
            "events": get_events(namespace, pod_name)
        }

        cache_set(cache_key, result, ttl=30)
        return result

    except Exception as e:
        return {"error": str(e)}


# =========================================================
# 📜 GET LOGS (CACHED)
# =========================================================
def get_logs(namespace, pod_name, tail_lines=50):
    cache_key = f"logs:{namespace}:{pod_name}:{tail_lines}"
    cached = cache_get(cache_key)
    if cached:
        return cached

    v1 = get_k8s_client()

    try:
        logs = v1.read_namespaced_pod_log(
            name=pod_name,
            namespace=namespace,
            tail_lines=tail_lines
        )

        cache_set(cache_key, logs, ttl=10)
        return logs

    except Exception as e:
        return f"Error fetching logs: {str(e)}"


# =========================================================
# 🖥 GET NODES (CACHED)
# =========================================================
def get_nodes():
    cache_key = "nodes"
    cached    = cache_get(cache_key)
    if cached:
        return cached

    v1 = get_k8s_client()

    try:
        nodes   = v1.list_node()
        results = []

        for n in nodes.items:
            status = "Unknown"

            for c in n.status.conditions:
                if c.type == "Ready":
                    if c.status == "True":
                        status = "Ready"
                    else:
                        status = "NotReady"
                    break

            results.append({
                "name":   n.metadata.name,
                "status": status,
                "cpu":    n.status.capacity.get("cpu"),
                "memory": n.status.capacity.get("memory"),
            })

        cache_set(cache_key, results, ttl=60)
        return results

    except Exception as e:
        return [{"error": str(e)}]


# =========================================================
# 📊 CLUSTER HEALTH
# =========================================================
#def cluster_health():
#    return {
#        "nodes": get_nodes(),
#        "pods": get_pods(limit=30)
#    }

#def cluster_health():
#    pods = get_cluster_pods()
#
#    return {
#        "nodes": get_nodes(),
#        "pods": pods[:30]
#    }

#def cluster_health():
#    return {
#        "nodes": get_nodes(),
#        "pods":  get_pods()[:30]    # ← [:30] removed in current version
#    }

def cluster_health():
    """
    Returns full node list and full pod list.
    No slicing — the LLM prompt receives everything and
    summarises what's relevant. Slicing was hiding pods
    beyond position 30 from diagnostic context.
    """
    return {
        "nodes": get_nodes(),
        "pods":  get_pods(),
    }


# =========================================================
# 🔍 DIAGNOSTICS ENGINE
# =========================================================
#def collect_diagnostics():
#    problems = detect_problem_pods()
#
#    diagnostics = []
#
#    for p in problems[:5]:
#        desc = describe_pod(p["namespace"], p["name"])
#        logs = get_logs(p["namespace"], p["name"])
#
#        diagnostics.append({
#            "pod": p,
#            "description": desc,
#            "logs": logs[:1000] if isinstance(logs, str) else logs
#        })
#
#    return diagnostics

def collect_diagnostics():
    problems = detect_problem_pods()

    def _fetch(p):
        return {
            "pod":         p,
            "description": describe_pod(p["namespace"], p["name"]),
            "logs":        get_logs(p["namespace"], p["name"])[:1000],
        }

    with ThreadPoolExecutor(max_workers=5) as ex:
        return list(ex.map(_fetch, problems[:5]))
