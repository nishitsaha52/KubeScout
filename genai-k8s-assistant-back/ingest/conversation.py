# ingest/conversation.py

import json
import uuid
import logging
from ingest.cache import cache_get, cache_set

SESSION_TTL    = 1800   # 30 minutes idle expiry
MAX_TURNS      = 10     # keep last 10 turns to avoid prompt bloat


def new_session_id() -> str:
    return str(uuid.uuid4())


def get_history(session_id: str):
    key = f"session:{session_id}"
    data = cache_get(key)
    if not data:
        return []

    try:
        return json.loads(data)
    except Exception:
        return []


#def save_cluster_snapshot(session_id: str, pods: list, nodes: list):
#    """
#    Save pod and node list to session at the start of a conversation.
#    Reused across all queries in the same session to avoid
#    repeated Kubernetes API calls.
#    TTL matches session TTL — expires with the session.
#    """
#    key = f"session_snapshot:{session_id}"
#    snapshot = {
#        "pods":  pods,
#        "nodes": nodes
#    }
#    cache_set(key, json.dumps(snapshot), ttl=SESSION_TTL)
#    logging.info(f"💾 Cluster snapshot saved for session {session_id[:8]}...")
#
#
#def get_cluster_snapshot(session_id: str) -> dict:
#    """
#    Retrieve saved cluster snapshot for this session.
#    Returns None if not yet saved or expired.
#    """
#    key  = f"session_snapshot:{session_id}"
#    data = cache_get(key)
#    if not data:
#        return None
#    try:
#        return json.loads(data)
#    except Exception:
#        return None
def save_cluster_snapshot(session_id: str, pods: list, nodes: list):
    key      = f"session_snapshot:{session_id}"
    snapshot = {"pods": pods, "nodes": nodes}
    # cache_set already does json.dumps — pass dict directly
    cache_set(key, snapshot, ttl=SESSION_TTL)
    logging.info(f"💾 Cluster snapshot saved for session {session_id[:8]}...")


def get_cluster_snapshot(session_id: str) -> dict:
    key = f"session_snapshot:{session_id}"
    # cache_get already does json.loads — returns dict directly
    return cache_get(key)


def save_pod_context(session_id: str, pod_name: str, desc: dict, logs: str):
    """
    Save pod describe + logs to session after first full diagnostic.
    Follow-up queries on same pod reuse this instead of re-fetching.
    TTL is short — 2 minutes — pod state can change.
    """
    key = f"session_pod_ctx:{session_id}:{pod_name}"
    ctx = {
        "desc": desc,
        "logs": logs
    }
    cache_set(key, json.dumps(ctx), ttl=120)
    logging.info(f"💾 Pod context saved: {pod_name} for session {session_id[:8]}...")


def get_saved_pod_context(session_id: str, pod_name: str) -> dict:
    """
    Retrieve saved pod describe + logs for this session.
    Returns None if not saved or expired.
    """
    key  = f"session_pod_ctx:{session_id}:{pod_name}"
    data = cache_get(key)
    if not data:
        return None
    try:
        return json.loads(data)
    except Exception:
        return None


def append_turn(session_id: str, query: str, response: str, metadata=None):
    """Add a query/response turn to session history with optional metadata."""
    key     = f"session:{session_id}"
    history = get_history(session_id)

    # Ensure metadata is always a dict
    turn = {
        "query":    query,
        "response": response,
        "metadata": metadata or {}
    }

    history.append(turn)

    # Keep only last MAX_TURNS to avoid prompt bloat
    history = history[-MAX_TURNS:]

    cache_set(key, json.dumps(history), ttl=SESSION_TTL)
    logging.info(f"📝 Session {session_id[:8]}... turn {len(history)}")


def clear_session(session_id: str):
    """
    Reset all state for this session.
    Clears: history, active pod, disambiguation state, cluster snapshot,
    and the session born marker so expiry detection resets cleanly.
    """
    cache_set(f"session:{session_id}",             json.dumps([]), ttl=SESSION_TTL)
    cache_set(f"session_active_pod:{session_id}",  None,           ttl=1)
    cache_set(f"disambig:{session_id}",            None,           ttl=1)
    cache_set(f"session_snapshot:{session_id}",    None,           ttl=1)
    cache_set(f"session_born:{session_id}",        None,           ttl=1)
    logging.info(f"🧹 Session cleared: {session_id[:8]}...")


def format_history_for_prompt(history: list) -> str:
    """
    Format conversation history into a compact string
    for injection into the LLM prompt.
    Only includes the last 5 turns to keep prompt size manageable.
    Truncates from the tail of each response (keeps the actionable part,
    not the header).
    """
    if not history:
        return ""

    recent = history[-5:]
    lines  = []

    for i, turn in enumerate(recent, 1):
        lines.append(f"Turn {i}:")
        lines.append(f"  User: {turn['query']}")
        # Truncate long responses — keep TAIL (actionable fix/validate section),
        # not the head (which is usually just the "Current State" header).
        resp = (
            "..." + turn["response"][-200:]
            if len(turn["response"]) > 200
            else turn["response"]
        )
        lines.append(f"  Assistant: {resp}")

    return "\n".join(lines)


def set_active_pod(session_id: str, pod_info: dict):
    """
    Persist the currently active pod for this session.
    Survives across knowledge/informational turns so follow-ups
    like 'show its logs' or 'is it fixed?' resolve correctly.
    """
    key = f"session_active_pod:{session_id}"
    cache_set(key, pod_info, ttl=SESSION_TTL)
    logging.info(f"📌 Active pod set: {pod_info.get('name')} for session {session_id[:8]}...")


def get_active_pod(session_id: str) -> dict:
    """
    Retrieve the active pod for this session.
    Returns None if not set or expired.
    """
    key = f"session_active_pod:{session_id}"
    return cache_get(key)
