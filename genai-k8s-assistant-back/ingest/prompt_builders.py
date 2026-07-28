# ingest/prompt_builders.py
#
# All prompt builders for KubeScout.
# Every builder accepts an optional history_text parameter
# which injects recent conversation turns into the prompt
# so the LLM can handle follow-up questions correctly.
#
# Usage:
#   from ingest.prompt_builders import (
#       build_pod_prompt,
#       build_status_prompt,
#       build_cluster_prompt,
#       build_knowledge_prompt,
#       build_informational_prompt,
#   )
#
# [8] All builders guard against __NO_DOCS__ sentinel.
#     ask.py._docs_or_fallback() converts it before passing
#     here, so this is a belt-and-suspenders safety net.

# =========================================================
# 📋 SHARED CONSTANTS
# =========================================================

RESPONSE_FORMAT = """
Respond in this exact order:
🔍 Current State  — facts only (pod name, status, restarts)
🧠 Root Cause     — "Confirmed:" if log evidence exists, "Likely:" otherwise
🛠️ Fix            — specific steps, use RUNBOOK only if directly relevant
✅ Validate       — ONE kubectl command to confirm the fix
"""

# Sentinel value from ask.get_vector_context() when ChromaDB has no results.
# Builders replace it with a neutral string so the LLM does not hallucinate docs.
_NO_DOCS_SENTINEL   = "__NO_DOCS__"
_NO_DOCS_SUBSTITUTE = "No runbook available for this issue."


def _safe_docs(docs_context: str) -> str:
    """
    [8] Guard against __NO_DOCS__ sentinel reaching the prompt.
    ask.py._docs_or_fallback() should convert it first, but
    this ensures no sentinel ever appears in an LLM prompt.
    """
    if not docs_context or docs_context == _NO_DOCS_SENTINEL:
        return _NO_DOCS_SUBSTITUTE
    return docs_context


def _history_block(history_text: str) -> str:
    """
    Returns formatted history section if history exists.
    Returns empty string if no history — no blank section in prompt.
    """
    if not history_text or not history_text.strip():
        return ""

    return f"""
CONVERSATION HISTORY (use this to understand follow-up questions):
{history_text}

"""


# =========================================================
# 🔍 POD-SPECIFIC PROMPT
# Used when a specific pod name was extracted from the query.
# Has the richest context — describe, logs, signals, runbook.
# =========================================================

def build_pod_prompt(ctx: dict, query: str, history_text: str = "") -> str:
    p               = ctx["pod_info"]
    history_section = _history_block(history_text)

    return f"""You are a senior Kubernetes SRE.
{history_section}
SOURCE OF TRUTH (priority order):
1. Logs and Signals  — highest authority
2. Pod Details       — factual state
3. RUNBOOK           — advisory only, never overrides logs

POD:
- Name:      {p['name']}
- Namespace: {p['namespace']}
- Status:    {p['status']}
- Restarts:  {p.get('restarts', 0)}
- Health:    {ctx['health']}

DESCRIPTION:
{ctx['desc']}

LOGS:
{ctx['logs']}

SIGNALS DETECTED:
{ctx['signals']}

CONFIDENCE:
{ctx['confidence_type']}

RUNBOOK:
{_safe_docs(ctx['docs_context'])}

QUESTION:
{query}

Rules:
- If this is a follow-up, use CONVERSATION HISTORY to resolve what pod/issue is being referenced
- Always use the full pod name from POD section — never the short name from the query
- "Confirmed:" only if logs explicitly prove the cause
- "Likely:" if inferred from signals without direct proof
- Do not speculate beyond what the data shows
- If RUNBOOK is not relevant to this specific issue, ignore it completely
- Be direct and actionable — no vague language
{RESPONSE_FORMAT}"""


# =========================================================
# 🔍 CLUSTER-WIDE STATUS PROMPT
# Used when no pod name found but a failure state keyword
# was detected — e.g. "any pods in imagepullbackoff?"
# =========================================================

def build_status_prompt(ctx: dict, query: str, history_text: str = "") -> str:
    history_section = _history_block(history_text)

    return f"""You are a senior Kubernetes SRE.
{history_section}
PODS IN '{ctx['matched_status'].upper()}' STATE:
{ctx['affected_pods']}

RUNBOOK:
{_safe_docs(ctx['docs_context'])}

QUESTION:
{query}

Rules:
- If this is a follow-up, use CONVERSATION HISTORY to understand what the user is referring to
- List every affected pod explicitly with namespace and image
- State the count clearly upfront
- Find common pattern if all pods share a cause
- Give per-pod fix if causes differ
- Do NOT suggest commands to find pods — you already have the live data
{RESPONSE_FORMAT}"""


# =========================================================
# 🌐 CLUSTER-LEVEL DIAGNOSTIC PROMPT
# Used when no pod name and no specific failure state found.
# Broadest context — full cluster health + diagnostics.
# =========================================================

def build_cluster_prompt(ctx: dict, query: str, history_text: str = "") -> str:
    history_section = _history_block(history_text)

    return f"""You are a senior Kubernetes SRE.
{history_section}
CLUSTER STATE:
{ctx['cluster']}

DIAGNOSTICS:
{ctx['diagnostics']}

RUNBOOK:
{_safe_docs(ctx['docs_context'])}

QUESTION:
{query}

Rules:
- If this is a follow-up, use CONVERSATION HISTORY to understand the context
- Focus on the most critical issues first
- Use RUNBOOK steps only where directly relevant
- Do not speculate beyond what the diagnostics show
- Be concise — avoid repeating the same observation multiple times
{RESPONSE_FORMAT}"""


# =========================================================
# 📚 KNOWLEDGE PROMPT
# Used for concept/doc questions — RAG only, no live data.
# e.g. "what is a liveness probe?"
# =========================================================

def build_knowledge_prompt(ctx: dict, query: str, history_text: str = "") -> str:
    history_section = _history_block(history_text)

    return f"""You are a Kubernetes expert.
{history_section}
DOCUMENTATION:
{_safe_docs(ctx['docs_context'])}

QUESTION:
{query}

Rules:
- If this is a follow-up, use CONVERSATION HISTORY to understand what concept is being asked about
- Answer only from the DOCUMENTATION provided
- If the documentation does not cover this topic, say so clearly

Respond in this order:
1. What — direct answer to the question
2. Why  — underlying concept or reason
3. How  — steps or commands if action is needed"""


# =========================================================
# 📊 INFORMATIONAL PROMPT
# Used for cluster counts, listings, general state queries.
# e.g. "how many nodes are running?"
# =========================================================

def build_informational_prompt(cluster: dict, query: str, history_text: str = "") -> str:
    history_section = _history_block(history_text)

    return f"""You are a Kubernetes assistant.
{history_section}
CLUSTER:
{cluster}

QUESTION:
{query}

Rules:
- If this is a follow-up, use CONVERSATION HISTORY to understand what the user is asking about
- Give a direct answer first before any breakdown
- Keep observations concise — flag only what is genuinely worth acting on

Respond in this order:
1. Summary      — direct answer to the question
2. Details      — breakdown with specifics
3. Observations — anything notable or worth flagging"""
