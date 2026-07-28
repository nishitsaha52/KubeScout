// ClusterOverview.js (ULTRA COMPACT VERSION)

import { useState, useEffect, useRef } from "react";
import "./ClusterOverview.css";

/* ─────────────────────────────────────────────
   Dummy fallback
───────────────────────────────────────────── */
const DUMMY_OVERVIEW_DATA = {
  healthy: true,
  nodes: { ready: 3, total: 3 },
  pods: { running: 42, total: 45, pending: 1, failed: 2, warning: 5 },
  cpu: "45%",
  memory: "60%"
};

/* ─────────────────────────────────────────────
   Hook
───────────────────────────────────────────── */
export function useClusterOverview(pollingInterval = 30000) {
  const [overview, setOverview] = useState(null);
  const [error, setError] = useState(false);
  const [lastUpdated, setLastUpdated] = useState(null);
  const prevRef = useRef(null);

  useEffect(() => {
    let cancelled = false;

    const fetchOverview = () => {
      fetch("/k8s-ai-api/cluster/overview")
        .then((r) => {
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          return r.json();
        })
        .then((data) => {
          if (!cancelled) {
            prevRef.current = overview;
            setOverview(data);
            setLastUpdated(Date.now());
            setError(false);
          }
        })
        .catch(() => {
          if (!cancelled) {
            console.error("Cluster overview fetch failed, using fallback data.");
            prevRef.current = overview;
            setOverview(DUMMY_OVERVIEW_DATA);
            setLastUpdated(Date.now());
            setError(true);
          }
        });
    };

    fetchOverview();
    const intervalId = setInterval(fetchOverview, pollingInterval);

    return () => {
      cancelled = true;
      clearInterval(intervalId);
    };
  }, [pollingInterval]);

  return { overview, error, prevOverview: prevRef.current, lastUpdated };
}

/* ─────────────────────────────────────────────
   Helpers
───────────────────────────────────────────── */
function getLoadState(cpu, memory) {
  const c = parseInt(cpu);
  const m = parseInt(memory);
  if (c > 80 || m > 80) return "high";
  if (c > 60 || m > 60) return "moderate";
  return "normal";
}

function timeAgo(ts) {
  if (!ts) return "";
  const sec = Math.floor((Date.now() - ts) / 1000);
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m`;
  return `${Math.floor(sec / 3600)}h`;
}

/* ─────────────────────────────────────────────
   Small UI Blocks
───────────────────────────────────────────── */
function Cell({ label, value, type }) {
  return (
    <div className={`cell ${type || ""}`}>
      <div className="cell-value">{value}</div>
      <div className="cell-label">{label}</div>
    </div>
  );
}

/* ─────────────────────────────────────────────
   Main Component
───────────────────────────────────────────── */
export function ClusterOverviewBar({ overview, error, lastUpdated }) {
  if (!overview) {
    return (
      <div className="overview-card loading">
        <div>Fetching cluster state…</div>
      </div>
    );
  }

  const { pods, nodes, cpu, memory } = overview;

  const loadState = getLoadState(cpu, memory);

  let healthState = "green";
  if (error) healthState = "red";
  else if (pods.failed > 0) healthState = "red";
  else if (pods.pending > 0 || pods.warning > 0) healthState = "yellow";

  return (
    <div className={`overview-card ultra ${healthState}`}>

      {/* ─── HEADER ─── */}
      <div className="overview-header ultra">
        <span className={`status-dot ${healthState}`} />
        <span className="status-text">
          {error
            ? "Cluster Offline"
            : healthState === "green"
            ? "Healthy"
            : "Issues"}
        </span>
      </div>

      {/* ─── GRID (ULTRA COMPACT) ─── */}
      <div className="overview-grid">

        {/* Core */}
        <Cell label="Nodes" value={`${nodes.ready}/${nodes.total}`} />
        <Cell label="Pods" value={`${pods.running}/${pods.total}`} />

        {/* Issues (PROMOTED) */}
        {pods.pending > 0 && (
          <Cell label="Pending" value={pods.pending} type="warn" />
        )}
        {pods.failed > 0 && (
          <Cell label="Failed" value={pods.failed} type="error" />
        )}
        {pods.warning > 0 && (
          <Cell label="Restarts" value={pods.warning} type="warn" />
        )}

        {/* Resources */}
        <Cell label="CPU" value={cpu} />
        <Cell label="Memory" value={memory} />

        {/* Updated */}
        <Cell label="Updated" value={timeAgo(lastUpdated)} />

      </div>

      {/* ─── FOOTER ─── */}
      <div className="overview-footer ultra">
        {loadState === "high"
          ? "🔥 High Load"
          : loadState === "moderate"
          ? "⚠ Moderate Load"
          : "Normal Load"}
      </div>

    </div>
  );
}