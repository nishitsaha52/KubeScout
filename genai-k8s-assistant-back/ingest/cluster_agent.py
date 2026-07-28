# ingest/cluster_agent.py
#
# Background agent that keeps Redis in sync with the Kubernetes cluster.
# Replaces the 30-second polling loop with the Kubernetes Watch API.
#
# Boot sequence:
#   1. bootstrap_cluster_state() — LIST pods + nodes → seed Redis → capture resourceVersion
#   2. _watch_pods()  — runs in a daemon thread, streams pod events
#   3. _watch_nodes() — runs in a daemon thread, streams node events
#
# ask.py is completely unaware of this change.
# It reads the same Redis keys (cluster:pods, cluster:nodes) as before.
#
# Run as a separate process:
#   python -m ingest.cluster_agent
#
# Or start alongside FastAPI in main.py startup event (unchanged).

import time
import json
import logging
import sys
import threading
import os
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, stream=sys.stderr)

# ── kubernetes watch import ────────────────────────────────────────────────────
from kubernetes import watch as k8s_watch

# import after load_dotenv so env vars are available
from ingest.kube_tools import get_pods, get_nodes, get_events, get_k8s_client
from ingest.cache import cache_set, cache_get


# =========================================================
# ⚙️  CONFIG
# =========================================================
PODS_TTL       = 60     # Redis TTL for pod list   (seconds)
NODES_TTL      = 120    # Redis TTL for node list  (seconds)
EVENTS_TTL     = 60     # Redis TTL for events     (seconds)
WATCH_TIMEOUT  = 300    # renew Watch stream every N seconds
MAX_BACKOFF    = 60     # cap on reconnect wait    (seconds)
ALERT_COOLDOWN = 1800   # seconds between repeated alerts for the same pod+status (30 min)

# Heartbeat TTL — slightly longer than WATCH_TIMEOUT so the key
# persists across normal stream renewals. If a watch thread dies
# silently, the heartbeat key will expire and /health will report it.
HEARTBEAT_TTL  = WATCH_TIMEOUT + 60

# Redis keys — shared with ask.py (UNCHANGED)
KEY_PODS      = "cluster:pods"
KEY_NODES     = "cluster:nodes"
KEY_EVENTS    = "cluster:events"
KEY_LAST_POLL = "cluster:last_poll"

# Heartbeat keys — written by each watch thread on every event
# and checked by the /health endpoint in main.py.
KEY_HB_PODS  = "watch:pods:heartbeat"
KEY_HB_NODES = "watch:nodes:heartbeat"

# =========================================================
# 🔕  ALERT SUPPRESSION CONFIG
# Pod name substrings in this list will never trigger alerts.
# Add any other noisy scheduled-job patterns here.
# =========================================================
SUPPRESSED_POD_PATTERNS = [
    "ecr-registry-helper",   # scheduled ECR token refresh jobs — always cycle through Pending
]


# =========================================================
# 🔧  POD / NODE SHAPERS
# Watch delivers raw kubernetes API objects — these convert
# them to the exact dict shape that ask.py already expects.
# Must stay in sync with kube_tools.get_pods() /
# kube_tools.get_nodes() output.
# =========================================================

def _shape_pod(p) -> dict:
    """
    Convert a raw kubernetes pod API object → ask.py dict.
    Mirrors the logic in kube_tools.get_pods() exactly.
    Returns None if the object is malformed.
    """
    try:
        cs_list  = p.status.container_statuses or []
        restarts = sum(c.restart_count for c in cs_list)
        status   = p.status.phase or "Unknown"

        for c in cs_list:
            if c.state and c.state.waiting and c.state.waiting.reason:
                status = c.state.waiting.reason
                break
            if c.state and c.state.terminated and c.state.terminated.reason:
                status = c.state.terminated.reason
                break

        return {
            "name":      p.metadata.name,
            "namespace": p.metadata.namespace,
            "status":    status,
            "node":      p.spec.node_name,
            "restarts":  restarts,
            "uid":       p.metadata.uid,          # ← used for upsert/delete identity
        }
    except Exception as e:
        logging.warning(f"⚠️ Could not shape pod object: {e}")
        return None


def _shape_node(n) -> dict:
    """
    Convert a raw kubernetes node API object → ask.py dict.
    Mirrors the logic in kube_tools.get_nodes() exactly.
    Returns None if the object is malformed.
    """
    try:
        status = "Unknown"
        for c in (n.status.conditions or []):
            if c.type == "Ready":
                status = "Ready" if c.status == "True" else "NotReady"
                break

        cap = n.status.capacity or {}
        return {
            "name":   n.metadata.name,
            "status": status,
            "cpu":    cap.get("cpu"),
            "memory": cap.get("memory"),
        }
    except Exception as e:
        logging.warning(f"⚠️ Could not shape node object: {e}")
        return None


# =========================================================
# 🚀  BOOTSTRAP
# Must run before watch streams start.
# Does a full LIST to seed Redis and returns the
# resourceVersions that the watch streams resume from.
# Also called on 410 Gone reconnects to re-sync state.
# =========================================================

def bootstrap_cluster_state() -> tuple:
    """
    Full LIST of pods + nodes → seed Redis → return (pod_rv, node_rv).
    Called once on startup; called again whenever a 410 Gone is received.
    """
    try:
        start = time.time()
        v1    = get_k8s_client()

        pod_list  = v1.list_pod_for_all_namespaces()
        node_list = v1.list_node()

        pods  = [d for d in (_shape_pod(p)  for p in pod_list.items)  if d]
        nodes = [d for d in (_shape_node(n) for n in node_list.items) if d]

        cache_set(KEY_PODS,  pods,  ttl=PODS_TTL)
        cache_set(KEY_NODES, nodes, ttl=NODES_TTL)
        cache_set(KEY_LAST_POLL, {
            "timestamp": time.time(),
            "pods":      len(pods),
            "nodes":     len(nodes),
            "mode":      "watch",               # ← distinguishes watch from old poll
        }, ttl=NODES_TTL)

        elapsed = int((time.time() - start) * 1000)
        logging.info(
            f"✅ Bootstrap complete — {len(pods)} pods · "
            f"{len(nodes)} nodes · {elapsed}ms"
        )

        return (
            pod_list.metadata.resource_version,
            node_list.metadata.resource_version,
        )

    except Exception as e:
        logging.error(f"❌ Bootstrap failed: {e}")
        return None, None


# =========================================================
# 👁️  WATCH — PODS
# Long-lived stream. Mutates Redis in-place per event.
# Reconnects with exponential backoff on errors.
# Re-bootstraps on 410 Gone (resourceVersion too old).
#
# Alert rules:
#   [1] Pods matching SUPPRESSED_POD_PATTERNS never alert.
#   [2] Per-pod+status cooldown of ALERT_COOLDOWN seconds
#       prevents repeated alerts for the same condition.
#       Cooldown key includes status so a pod transitioning
#       ErrImagePull → ImagePullBackOff still fires once.
#
# Heartbeat:
#   Written to KEY_HB_PODS on every successful event.
#   TTL = HEARTBEAT_TTL. If the thread dies silently,
#   the key expires and /health reports "stale or not started".
# =========================================================

def _watch_pods(stop_event, rv):
    v1      = get_k8s_client()
    w       = k8s_watch.Watch()
    backoff = 1

    while not stop_event.is_set():
        try:
            logging.info(f"👁️ Pod watch stream opened (rv={rv})")

            for event in w.stream(
                v1.list_pod_for_all_namespaces,
                resource_version=rv,
                timeout_seconds=WATCH_TIMEOUT,
            ):
                if stop_event.is_set():
                    w.stop()
                    return

                etype = event["type"]
                pod   = event["object"]
                rv    = pod.metadata.resource_version

                pod_dict = _shape_pod(pod)
                if not pod_dict:
                    continue

                uid  = pod_dict["uid"]
                pods = cache_get(KEY_PODS) or []

                if etype in ("ADDED", "MODIFIED"):
                    pods = [p for p in pods if p.get("uid") != uid]
                    pods.append(pod_dict)

                elif etype == "DELETED":
                    pods = [p for p in pods if p.get("uid") != uid]

                # ── Write updated pod list to Redis ───────────────────
                cache_set(KEY_PODS, pods, ttl=PODS_TTL)
                backoff = 1

                # ── Heartbeat — confirm this thread is alive ──────────
                cache_set(KEY_HB_PODS, {
                    "timestamp": time.time(),
                    "rv":        rv,
                    "pod_count": len(pods),
                }, ttl=HEARTBEAT_TTL)

                # ── Proactive alerting via Redis pub/sub ──────────────
                if etype == "MODIFIED" and pod_dict["status"] in (
                    "CrashLoopBackOff", "ImagePullBackOff", "OOMKilled",
                    "ErrImagePull", "Pending", "Evicted", "Unknown"
                ):
                    pod_name = pod_dict["name"]

                    # [1] Suppress noisy scheduled-job pods entirely —
                    # check against SUPPRESSED_POD_PATTERNS list.
                    if any(pattern in pod_name for pattern in SUPPRESSED_POD_PATTERNS):
                        logging.debug(f"🔕 Alert suppressed (pattern match): {pod_name}")

                    else:
                        try:
                            from ingest.cache import r

                            # [2] Per-pod+status cooldown — 30 minutes.
                            # Key is scoped to both name AND status so a
                            # pod transitioning ErrImagePull → ImagePullBackOff
                            # still fires once as a new distinct alert.
                            cooldown_key = f"alert_sent:{pod_name}:{pod_dict['status']}"

                            if not cache_get(cooldown_key):
                                r.publish("cluster:alerts", json.dumps({
                                    "pod":       pod_name,
                                    "namespace": pod_dict["namespace"],
                                    "status":    pod_dict["status"],
                                    "restarts":  pod_dict.get("restarts", 0),
                                    "timestamp": time.time(),
                                }))
                                # Mark alert as sent — expires after ALERT_COOLDOWN seconds
                                cache_set(cooldown_key, "1", ttl=ALERT_COOLDOWN)
                                logging.info(
                                    f"🚨 Alert: {pod_name} → {pod_dict['status']}"
                                )
                            else:
                                logging.debug(
                                    f"🔕 Alert suppressed (cooldown active): "
                                    f"{pod_name} → {pod_dict['status']}"
                                )

                        except Exception as e:
                            logging.warning(f"⚠️ Alert publish failed: {e}")

        except Exception as e:
            err = str(e)

            if "410" in err or "Gone" in err:
                new_rv, _ = bootstrap_cluster_state()
                if new_rv:
                    rv = new_rv
                continue

            logging.error(f"❌ Pod watch error: {e}")
            stop_event.wait(timeout=backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)


# =========================================================
# 👁️  WATCH — NODES
# Same pattern as pod watch. Nodes change far less often
# but still need real-time eviction/add detection.
#
# Heartbeat:
#   Written to KEY_HB_NODES on every successful event.
#   Same TTL and expiry behaviour as the pod heartbeat.
# =========================================================

def _watch_nodes(stop_event, rv):
    v1      = get_k8s_client()
    w       = k8s_watch.Watch()
    backoff = 1

    while not stop_event.is_set():
        try:
            logging.info(f"👁️ Node watch stream opened (rv={rv})")

            for event in w.stream(
                v1.list_node,
                resource_version=rv,
                timeout_seconds=WATCH_TIMEOUT,
            ):
                if stop_event.is_set():
                    w.stop()
                    return

                etype = event["type"]
                node  = event["object"]
                rv    = node.metadata.resource_version

                node_dict = _shape_node(node)
                if not node_dict:
                    continue

                name  = node_dict["name"]
                nodes = cache_get(KEY_NODES) or []

                if etype in ("ADDED", "MODIFIED"):
                    nodes = [n for n in nodes if n["name"] != name]
                    nodes.append(node_dict)
                    logging.debug(f"🔄 Node {etype}: {name}")

                elif etype == "DELETED":
                    before = len(nodes)
                    nodes  = [n for n in nodes if n["name"] != name]
                    logging.info(f"🗑️ Node DELETED: {name} ({before - len(nodes)} removed)")

                cache_set(KEY_NODES, nodes, ttl=NODES_TTL)
                backoff = 1

                # ── Heartbeat — confirm this thread is alive ──────────
                cache_set(KEY_HB_NODES, {
                    "timestamp": time.time(),
                    "rv":        rv,
                }, ttl=HEARTBEAT_TTL)

        except Exception as e:
            err = str(e)

            # Mirror _watch_pods() 410 Gone handling
            if "410" in err or "Gone" in err:
                logging.warning("⚠️ Node watch: resourceVersion expired — re-bootstrapping")
                _, new_node_rv = bootstrap_cluster_state()
                if new_node_rv:
                    rv = new_node_rv
                continue

            logging.error(f"❌ Node watch error: {e}")
            stop_event.wait(timeout=backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)


# =========================================================
# 🔁  BACKGROUND LOOP
# Replaces run_agent()'s polling loop.
# Bootstraps synchronously, then launches two watch threads.
# The calling thread (or daemon thread from start_background_agent)
# blocks on stop_event so shutdown remains clean.
# =========================================================

def run_agent(stop_event: threading.Event = None):
    """
    Entry point — called by start_background_agent() and __main__.
    Interface is identical to the old polling run_agent()
    so main.py and ask.py need zero changes.
    """
    logging.info("🚀 Cluster agent starting (Watch mode)")

    if stop_event is None:
        stop_event = threading.Event()

    # Step 1 — Synchronous bootstrap: LIST → Redis → get resourceVersions
    pod_rv, node_rv = bootstrap_cluster_state()

    if not pod_rv or not node_rv:
        logging.error("❌ Bootstrap failed — cluster agent cannot start")
        return

    # Step 2 — Start watch streams in parallel daemon threads
    pod_thread = threading.Thread(
        target=_watch_pods,
        args=(stop_event, pod_rv),
        daemon=True,
        name="watch-pods",
    )
    node_thread = threading.Thread(
        target=_watch_nodes,
        args=(stop_event, node_rv),
        daemon=True,
        name="watch-nodes",
    )

    pod_thread.start()
    node_thread.start()
    logging.info("✅ Watch streams active — pods + nodes")

    # Step 3 — Block until stop_event fires (shutdown signal)
    stop_event.wait()
    logging.info("🛑 Cluster agent stop requested — watch threads will exit")


def start_background_agent() -> tuple:
    """
    Start the cluster agent in a daemon thread.
    Returns (thread, stop_event) — identical signature to before.
    main.py calls this exactly as it did with the polling agent.
    """
    stop_event = threading.Event()
    thread = threading.Thread(
        target=run_agent,
        args=(stop_event,),
        daemon=True,
        name="cluster-agent",
    )
    thread.start()
    logging.info("✅ Cluster agent thread started")
    return thread, stop_event


# =========================================================
# 📖  STATE READERS — used by ask.py (UNCHANGED)
# These functions are identical to before.
# The only difference is that the data they read from Redis
# is now updated in real-time instead of every 30 seconds.
# =========================================================

def get_cluster_pods() -> list:
    """Read pod list from agent-maintained Redis state."""
    data = cache_get(KEY_PODS)

    if data:
        logging.info("✅ Pods from cluster agent state")
        return data

    # Fallback: agent not yet bootstrapped (very first request)
    logging.warning("⚠️ Agent not ready — using live pod data (first request)")
    pods = get_pods()
    if pods:
        cache_set(KEY_PODS, pods, ttl=PODS_TTL)
    return pods


def get_cluster_nodes() -> list:
    """Read node list from agent-maintained Redis state."""
    data = cache_get(KEY_NODES)

    if data:
        logging.info("✅ Nodes from cluster agent state")
        return data

    logging.warning("⚠️ Agent not ready — using live node data")
    nodes = get_nodes()
    if nodes:
        cache_set(KEY_NODES, nodes, ttl=NODES_TTL)
    return nodes


def get_cluster_events() -> list:
    """Read warning events from agent-maintained Redis state."""
    data = cache_get(KEY_EVENTS)
    if data:
        return data
    logging.info("ℹ️ No cached events — returning empty list")
    return []


def get_agent_status() -> dict:
    """
    Returns last bootstrap/watch metadata — used by /health endpoint.
    Now includes heartbeat lag so you can see how stale each stream is.
    """
    status  = cache_get(KEY_LAST_POLL)
    pod_hb  = cache_get(KEY_HB_PODS)
    node_hb = cache_get(KEY_HB_NODES)

    if not status:
        return {
            "status":  "not_ready",
            "message": "Agent has not bootstrapped yet",
        }

    # Attach heartbeat data so callers can see stream liveness
    status["watch_pods_alive"]  = pod_hb  is not None
    status["watch_nodes_alive"] = node_hb is not None
    status["watch_pods_lag_s"]  = (
        int(time.time() - pod_hb["timestamp"])  if pod_hb  else None
    )
    status["watch_nodes_lag_s"] = (
        int(time.time() - node_hb["timestamp"]) if node_hb else None
    )

    return status


# =========================================================
# 📊  RETAINED — get_events_all()
# Still available for on-demand event queries.
# Not called by the watch loop (events are not watched).
# =========================================================

def get_events_all() -> list:
    """
    Fetch all warning events across all namespaces.
    Lightweight — only Warning type, last 50.
    """
    v1     = get_k8s_client()
    events = v1.list_event_for_all_namespaces()
    return [
        {
            "namespace": e.metadata.namespace,
            "name":      e.involved_object.name,
            "kind":      e.involved_object.kind,
            "reason":    e.reason,
            "message":   e.message,
            "count":     e.count,
            "type":      e.type,
        }
        for e in events.items
        if e.type == "Warning"
    ][:50]


# =========================================================
# CLI — run as standalone process (UNCHANGED interface)
# =========================================================
if __name__ == "__main__":
    logging.basicConfig(
        filename="cluster_agent.log",
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s"
    )

    logging.info("🚀 Running cluster agent standalone (Watch mode)...")
    run_agent()
