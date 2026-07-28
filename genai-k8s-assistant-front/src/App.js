import React, { useState, useEffect, useRef, useCallback } from "react";
import axios from "axios";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import { oneLight, oneDark } from "react-syntax-highlighter/dist/esm/styles/prism";
import "./App.css";
import MetricsDashboard from "./MetricsDashboard";
import UploadDocs from "./UploadDocs";
import { useClusterOverview, ClusterOverviewBar } from "./ClusterOverview";

let messageIdCounter = 0;
const createMessage = (role, text, meta = {}) => ({
  id: ++messageIdCounter,
  role,
  text,
  ...meta,
});

const getErrorMessage = (err) => {
  if (err.name === "AbortError" || err.code === "ERR_CANCELED") return null;
  if (err.code === "ECONNABORTED") return "⏱️ Request timed out. Try again.";
  if (err.response?.status >= 500) return "🔥 Server error. Try again later.";
  return "⚠️ Backend connection failed.";
};

// ─── Bot SVG Icon ──────────────────────────────────────────────
function BotIcon({ size = 36 }) {
  return (
    <svg className="avatar-svg" width={size} height={size} viewBox="0 0 36 36" fill="none" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <linearGradient id="botG" x1="0" y1="0" x2="36" y2="36" gradientUnits="userSpaceOnUse">
          <stop stopColor="#1e40af"/><stop offset="1" stopColor="#0ea5e9"/>
        </linearGradient>
      </defs>
      <rect width="36" height="36" rx="10" fill="url(#botG)"/>
      <line x1="18" y1="6" x2="18" y2="10" stroke="white" strokeWidth="1.8" strokeLinecap="round"/>
      <circle cx="18" cy="5.5" r="1.5" fill="white"/>
      <rect x="9" y="10" width="18" height="14" rx="4" fill="white" fillOpacity="0.92"/>
      <circle cx="14" cy="16" r="2" fill="url(#botG)"/>
      <circle cx="22" cy="16" r="2" fill="url(#botG)"/>
      <circle cx="14.7" cy="15.3" r="0.6" fill="white"/>
      <circle cx="22.7" cy="15.3" r="0.6" fill="white"/>
      <rect x="13" y="20" width="10" height="1.5" rx="0.75" fill="url(#botG)" fillOpacity="0.6"/>
      <rect x="13" y="25" width="10" height="4" rx="2" fill="white" fillOpacity="0.4"/>
      <rect x="10" y="27" width="3" height="2" rx="1" fill="white" fillOpacity="0.3"/>
      <rect x="23" y="27" width="3" height="2" rx="1" fill="white" fillOpacity="0.3"/>
    </svg>
  );
}

// ─── User SVG Icon ─────────────────────────────────────────────
function UserIcon({ size = 36 }) {
  return (
    <svg className="avatar-svg" width={size} height={size} viewBox="0 0 36 36" fill="none" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <linearGradient id="userG" x1="0" y1="0" x2="36" y2="36" gradientUnits="userSpaceOnUse">
          <stop stopColor="#0f766e"/><stop offset="1" stopColor="#34d399"/>
        </linearGradient>
      </defs>
      <rect width="36" height="36" rx="10" fill="url(#userG)"/>
      <circle cx="18" cy="13" r="6" fill="white" fillOpacity="0.92"/>
      <path d="M5 32c0-7.18 5.82-11 13-11s13 3.82 13 11" fill="white" fillOpacity="0.5"/>
    </svg>
  );
}

// ─── Inline SVG icons ──────────────────────────────────────────
const CopyIcon      = () => <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>;
const CheckIcon     = () => <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><polyline points="20 6 9 17 4 12"/></svg>;
const EditIcon      = () => <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>;
const ThumbUpIcon   = () => <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3H14z"/><path d="M7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3"/></svg>;
const ThumbDownIcon = () => <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3H10z"/><path d="M17 2h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17"/></svg>;
const SendSmIcon    = () => <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>;
const XIcon         = () => <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>;

// ─── Copy button for code blocks ──────────────────────────────
function CopyButton({ text }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };
  return (
    <button className="copy-btn" onClick={copy} title="Copy code">
      {copied ? <><CheckIcon /> copied</> : <><CopyIcon /> copy</>}
    </button>
  );
}

// ─── Spell correction banner ───────────────────────────────────
function CorrectionBanner({ note }) {
  if (!note) return null;
  return <div className="correction-banner">{note}</div>;
}

// ─── Intent / cache badge ──────────────────────────────────────
function MetaBadge({ intent, cached }) {
  if (!intent) return null;
  return (
    <div className="meta-badges">
      {cached && <span className="badge badge-cached">⚡ cached</span>}
      {intent && <span className={`badge badge-intent badge-${intent}`}>{intent}</span>}
    </div>
  );
}

// ─── User bubble with inline edit ─────────────────────────────
function UserBubble({ msg, onResend }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft]     = useState(msg.text);
  const [copied, setCopied]   = useState(false);
  const taRef                 = useRef(null);

  // Focus + auto-size when edit mode opens
  useEffect(() => {
    if (editing && taRef.current) {
      const ta = taRef.current;
      ta.style.height = "auto";
      ta.style.height = ta.scrollHeight + "px";
      ta.focus();
      ta.selectionStart = ta.selectionEnd = draft.length;
    }
  }, [editing]); // eslint-disable-line

  const startEdit = () => { setDraft(msg.text); setEditing(true); };
  const cancelEdit = () => { setDraft(msg.text); setEditing(false); };

  const confirmEdit = () => {
    if (!draft.trim()) return;
    setEditing(false);
    onResend(draft.trim());
  };

  const handleTaKey = (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); confirmEdit(); }
    if (e.key === "Escape") cancelEdit();
  };

  const copyText = () => {
    navigator.clipboard.writeText(msg.text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  return (
    <div className="message-wrapper user">
      <div className="avatar-wrap" aria-hidden="true"><UserIcon /></div>
      <div className="bubble-col">

        {editing ? (
          /* ── Inline edit mode ── */
          <div className="inline-edit-wrap">
            <textarea
              ref={taRef}
              className="inline-edit-ta"
              value={draft}
              onChange={(e) => {
                setDraft(e.target.value);
                e.target.style.height = "auto";
                e.target.style.height = e.target.scrollHeight + "px";
              }}
              onKeyDown={handleTaKey}
              rows={1}
              aria-label="Edit message"
            />
            <div className="inline-edit-actions">
              <button className="edit-confirm-btn" onClick={confirmEdit} disabled={!draft.trim()}>
                <SendSmIcon />&nbsp;Send
              </button>
              <button className="edit-cancel-btn" onClick={cancelEdit}>
                <XIcon />&nbsp;Cancel
              </button>
            </div>
          </div>
        ) : (
          <div className="message-bubble user-bubble">{msg.text}</div>
        )}

        {!editing && (
          <div className="bubble-actions user-actions">
            <div className="action-btns">
              <button className="action-btn" onClick={copyText} title="Copy">
                {copied ? <CheckIcon /> : <CopyIcon />}
                <span>{copied ? "Copied" : "Copy"}</span>
              </button>
              <button className="action-btn" onClick={startEdit} title="Edit and resend">
                <EditIcon /><span>Edit</span>
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// ─── Bot bubble ────────────────────────────────────────────────
function BotBubble({ msg, darkMode }) {
  const [copied, setCopied]   = useState(false);
  const [reaction, setReaction] = useState(null);

  const copyText = useCallback(() => {
    navigator.clipboard.writeText(msg.text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  }, [msg.text]);

  return (
    <div className="message-wrapper bot">
      <div className="avatar-wrap" aria-hidden="true"><BotIcon /></div>
      <div className="bubble-col">
        {msg.correctionNote && <CorrectionBanner note={msg.correctionNote} />}
        <div className={`message-bubble bot-bubble ${!msg.streaming ? "bot-settled" : ""}`}>
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            components={{
              code({ inline, className, children, ...props }) {
                const match = /language-(\w+)/.exec(className || "");
                const codeText = String(children).replace(/\n$/, "");
                return !inline && match ? (
                  <div className="code-block-wrap">
                    <CopyButton text={codeText} />
                    <SyntaxHighlighter style={darkMode ? oneDark : oneLight} language={match[1]} {...props}>
                      {codeText}
                    </SyntaxHighlighter>
                  </div>
                ) : (
                  <code className={className} {...props}>{children}</code>
                );
              },
            }}
          >
            {msg.text}
          </ReactMarkdown>
          {msg.streaming && <span className="cursor-blink" aria-hidden="true">▊</span>}
        </div>

        {!msg.streaming && (
          <div className="bubble-actions">
            <MetaBadge intent={msg.intent} cached={msg.cached} />
            <div className="action-btns">
              <button className="action-btn" onClick={copyText}>
                {copied ? <CheckIcon /> : <CopyIcon />}
                <span>{copied ? "Copied" : "Copy"}</span>
              </button>
              <button
                className={`action-btn ${reaction === "up" ? "reacted" : ""}`}
                onClick={() => setReaction(r => r === "up" ? null : "up")}
                title="Good response"
              ><ThumbUpIcon /></button>
              <button
                className={`action-btn ${reaction === "down" ? "reacted reacted-down" : ""}`}
                onClick={() => setReaction(r => r === "down" ? null : "down")}
                title="Bad response"
              ><ThumbDownIcon /></button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// Dispatcher — keeps memo boundary tight
const MessageBubble = React.memo(function MessageBubble({ msg, darkMode, onResend }) {
  if (msg.role === "user") return <UserBubble msg={msg} onResend={onResend} />;
  return <BotBubble msg={msg} darkMode={darkMode} />;
});

// ─── Quick prompt cards ────────────────────────────────────────
const QUICK_PROMPTS = [
  { icon: "🔍", label: "Pod status",         query: "What is the status of all pods?" },
  { icon: "🔥", label: "Debug crashing pod", query: "Why is my pod crashing?" },
  { icon: "📊", label: "Node count",          query: "How many nodes are in the cluster?" },
  { icon: "📚", label: "What is OOMKilled?",  query: "What is OOMKilled?" },
];

// Welcome panel — sits in normal document flow inside .chat-window
function WelcomePanel({ onQuickSend, overview, overviewError }) {
  return (
    <div className="welcome-panel">
      <div className="welcome-bot-icon">
        <BotIcon size={54} />
      </div>
      <h1 className="welcome-title">
        Welcome to <span>KubeScout</span>
      </h1>
      <p className="welcome-sub">
        Your intelligent Kubernetes cluster assistant — ask anything or pick a quick start below.
      </p>

      {/* ── Live cluster overview — above the quick-start buttons ── */}
      <ClusterOverviewBar overview={overview} error={overviewError} />

      <div className="quick-grid">
        {QUICK_PROMPTS.map(({ icon, label, query }) => (
          <button key={query} className="quick-card" onClick={() => onQuickSend(query)}>
            <span className="quick-icon">{icon}</span>
            <span className="quick-label">{label}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

// ─── Main App ──────────────────────────────────────────────────
function App() {
  const [messages, setMessages]             = useState([]);
  const [input, setInput]                   = useState("");
  const [loading, setLoading]               = useState(false);
  const [darkMode, setDarkMode]             = useState(false);
  const [activeView, setActiveView]         = useState("chat");
  const [hasStartedChat, setHasStartedChat] = useState(false);

  const scrollRef = useRef(null);
  const inputRef  = useRef(null);
  const abortRef  = useRef(null);
  const sessionId = useRef(crypto.randomUUID());

  // ─── Cluster overview (fetched once, no LLM) ──────────────
  const { overview, error: overviewError } = useClusterOverview();

  useEffect(() => { inputRef.current?.focus(); }, []);
  useEffect(() => () => { abortRef.current?.abort(); }, []);

  useEffect(() => {
    const es = new EventSource("/k8s-ai-api/alerts");
    es.onmessage = (e) => {
      const alert = JSON.parse(e.data);
      setMessages(prev => [...prev, createMessage("bot",
        `🚨 Alert: **${alert.pod}** (${alert.namespace}) entered **${alert.status}** state.`,
        { isAlert: true }
      )]);
    };
    return () => es.close();
  }, []);
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", darkMode ? "dark" : "light");
  }, [darkMode]);
  useEffect(() => {
    if (activeView === "chat") scrollRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading, activeView]);

  // ─── Parse backend response ────────────────────────────────
  const parseResponse = useCallback((data, rawText) => {
    const fullText =
      rawText ||
      data?.answer?.trim() ||
      data?.response?.trim() ||
      "⚠️ No response from AI";
    const m = fullText.match(/^(✏️[^\n]+)\n\n([\s\S]*)$/);
    return {
      text: m ? m[2] : fullText,
      correctionNote: m ? m[1] : null,
      intent: data?.intent || null,
      cached: data?.cached || false,
    };
  }, []);

  // ─── Core query executor ────────────────────────────────────
  const executeQuery = useCallback(async (query) => {
    if (!hasStartedChat) setHasStartedChat(true);
    setLoading(true);

    setMessages(prev => [...prev, createMessage("user", query)]);
    const botId = ++messageIdCounter;
    setMessages(prev => [...prev, { id: botId, role: "bot", text: "", streaming: true }]);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const response = await fetch("/k8s-ai-api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query, session_id: sessionId.current }),
        signal: controller.signal,
      });

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let accumulated = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop(); // Keep incomplete line

        for (const line of lines) {
          if (!line.startsWith("data: ")) continue;
          const dataStr = line.slice(6).trim();
          if (dataStr === "[DONE]") continue;

          try {
            const data = JSON.parse(dataStr);
            if (data.token) {
              accumulated += data.token;
              setMessages(prev =>
                prev.map(m => m.id === botId ? { ...m, text: accumulated, streaming: true } : m)
              );
            }
            if (data.done && data.session_id) {
              sessionId.current = data.session_id;
            }
          } catch (e) {
            console.error("Failed to parse SSE message:", dataStr, e);
          }
        }
      }

      const parsed = parseResponse(null, accumulated);
      setMessages(prev => prev.map(m => m.id === botId ? { ...m, ...parsed, streaming: false } : m));
    } catch (err) {
      const errMsg = getErrorMessage(err);
      setMessages(prev =>
        prev.map(m =>
          m.id === botId
            ? { ...m, text: errMsg === null ? (m.text || "_Response stopped._") : errMsg, streaming: false }
            : m
        )
      );
    } finally {
      setLoading(false);
      abortRef.current = null;
    }
  }, [hasStartedChat, parseResponse]);

  const sendMessage = useCallback(async () => {
    if (!input.trim() || loading) return;
    const query = input.trim();
    setInput("");
    await executeQuery(query);
  }, [input, loading, executeQuery]);

  const quickSendImmediate = useCallback(async (query) => {
    if (loading) return;
    await executeQuery(query);
  }, [loading, executeQuery]);

  // Inline edit: resend appends a fresh user+bot pair
  const handleResend = useCallback(async (text) => {
    if (loading) return;
    await executeQuery(text);
  }, [loading, executeQuery]);

  const stopGeneration = useCallback(() => { abortRef.current?.abort(); }, []);

  const resetSession = useCallback(() => {
    sessionId.current = crypto.randomUUID();
    setMessages([]);
    setHasStartedChat(false);
  }, []);

  const handleKeyDown = useCallback((e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); }
  }, [sendMessage]);

  return (
    <div className={`app-wrapper ${darkMode ? "dark-mode" : ""}`}>
      <div className="app-container">

        {/* ── HEADER ── */}
        <header className="chat-header" role="banner">
          <div className="header-left">
            <img src={require("./logo.png")} alt="KubeScout logo" className="app-logo" />
            <h2>KubeScout</h2>
            <span className="header-tagline">Cluster Intelligence</span>
          </div>

          <nav className="header-nav" aria-label="Main navigation">
            {[
              { view: "chat",    label: "Chat",       d: <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/> },
              { view: "metrics", label: "Monitoring", d: <polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/> },
              { view: "upload",  label: "Docs",       d: <><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></> },
            ].map(({ view, label, d }) => (
              <button
                key={view}
                className={`nav-btn ${activeView === view ? "active-btn" : ""}`}
                onClick={() => setActiveView(view)}
                aria-current={activeView === view ? "page" : undefined}
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">{d}</svg>
                <span className="nav-label">{label}</span>
              </button>
            ))}

            <div className="header-divider" aria-hidden="true" />

            <button className="icon-btn" onClick={resetSession} title="New session" aria-label="New session">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 .49-4.66"/>
              </svg>
            </button>
            <button className="icon-btn" onClick={() => setDarkMode(d => !d)} title="Toggle theme" aria-label="Toggle theme">
              {darkMode
                ? <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/></svg>
                : <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>
              }
            </button>
          </nav>
        </header>

        {/* ── VIEW SWITCH ── */}
        {activeView === "metrics" ? (
          <MetricsDashboard darkMode={darkMode} />
        ) : activeView === "upload" ? (
          <UploadDocs />
        ) : (
          <div className="chat-layout">

            {/* SCROLLABLE MESSAGES */}
            <main className="chat-window" aria-label="Chat messages" aria-live="polite">

              {/* Welcome sits in normal flow; disappears when chat starts */}
              {!hasStartedChat && (
                <WelcomePanel
                  onQuickSend={quickSendImmediate}
                  overview={overview}
                  overviewError={overviewError}
                />
              )}

              {messages.map((msg) => (
                <MessageBubble
                  key={msg.id}
                  msg={msg}
                  darkMode={darkMode}
                  onResend={handleResend}
                />
              ))}

              {loading && !messages.find((m) => m.streaming) && (
                <div className="message-wrapper bot" aria-label="Loading">
                  <div className="avatar-wrap" aria-hidden="true"><BotIcon /></div>
                  <div className="message-bubble bot-bubble">
                    <div className="typing"><span /><span /><span /></div>
                  </div>
                </div>
              )}

              <div ref={scrollRef} />
            </main>

            {/* INPUT — fixed to bottom of chat-layout, always visible */}
            <div className="input-area" role="form" aria-label="Send a message">
              <div className="input-shell">
                <div className="session-pill">
                  <svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
                  Session&nbsp;<code>{sessionId.current.slice(0, 8)}…</code>
                </div>
                <div className="input-wrapper">
  <textarea
    ref={inputRef}
    value={input}
    onChange={(e) => {
      setInput(e.target.value);

      // Auto resize
      e.target.style.height = "auto";
      e.target.style.height = e.target.scrollHeight + "px";
    }}
    placeholder="Ask Kubernetes anything…"
    onKeyDown={handleKeyDown}
    disabled={loading}
    rows={1}
    className="chat-textarea"
    aria-label="Message input"
  />

  {loading ? (
    <button className="stop-btn" onClick={stopGeneration} aria-label="Stop">
      <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor">
        <rect x="3" y="3" width="18" height="18" rx="2"/>
      </svg>
      Stop
    </button>
  ) : (
    <button
      className="send-btn"
      onClick={sendMessage}
      disabled={!input.trim()}
      aria-label="Send"
    >
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
        <line x1="22" y1="2" x2="11" y2="13"/>
        <polygon points="22 2 15 22 11 13 2 9 22 2"/>
      </svg>
    </button>
  )}
</div>
                <p className="input-hint">Enter to send · Shift+Enter for new line</p>
              </div>
            </div>

          </div>
        )}
      </div>
    </div>
  );
}

export default App;