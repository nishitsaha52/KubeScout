import React, { useEffect, useState, useRef, useCallback } from "react";
import axios from "axios";
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  PieChart,
  Pie,
  Cell,
  ResponsiveContainer,
  CartesianGrid,
  Legend,
} from "recharts";
import "./MetricsDashboard.css";

// Moved outside component — not re-created on every render
const DUMMY_DATA = {
  questions_per_day: {
    "2026-03-20": 20,
    "2026-03-21": 35,
    "2026-03-22": 50,
  },
  intent_distribution: {
    diagnostic: 20,
    informational: 15,
    knowledge: 15,
  },
  avg_tokens: 320,
  avg_latency_ms: 420,
  total_requests: 50,
  error_count: 3,
};

const COLORS = ["#3b82f6", "#22c55e", "#f59e0b"];
const REFRESH_INTERVAL = 10000;

function MetricsDashboard({ darkMode }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(false);
  const isPollingActive = useRef(true);
  const intervalRef = useRef(null);

  const fetchMetrics = useCallback(async () => {
    try {
      const res = await axios.get("/k8s-ai-api/metrics/summary");
      setData(res.data);
      setError(false);
    } catch (err) {
      console.error("Metrics fetch failed:", err);
      setError(true);
      setData(DUMMY_DATA);
    }
  }, []);

  useEffect(() => {
    fetchMetrics();

    const startPolling = () => {
      intervalRef.current = setInterval(() => {
        if (isPollingActive.current) fetchMetrics();
      }, REFRESH_INTERVAL);
    };

    startPolling();

    // Pause polling when browser tab is hidden (event dispatched from App.jsx)
    const handleVisibility = (e) => {
      isPollingActive.current = e.detail;
    };

    document.addEventListener("kubescout:visibility", handleVisibility);

    return () => {
      clearInterval(intervalRef.current);
      document.removeEventListener("kubescout:visibility", handleVisibility);
    };
  }, [fetchMetrics]);

  if (!data) {
    return (
      <div className="metrics-container">
        <p className="metrics-loading">⏳ Loading metrics...</p>
      </div>
    );
  }

  const lineData = Object.entries(data.questions_per_day)
    .sort(([a], [b]) => new Date(a) - new Date(b))
    .map(([date, count]) => ({ date, count }));

  const pieData = Object.entries(data.intent_distribution).map(
    ([name, value]) => ({ name, value })
  );

  const successRate = data.total_requests > 0
    ? (((data.total_requests - data.error_count) / data.total_requests) * 100).toFixed(1)
    : "0.0";

  // Axis colour adapts to dark/light mode (passed as prop from App)
  const axisColor = darkMode ? "#94a3b8" : "#64748b";
  const tooltipStyle = {
    backgroundColor: darkMode ? "#1e293b" : "#ffffff",
    border: `1px solid ${darkMode ? "#334155" : "#e2e8f0"}`,
    color: darkMode ? "#f1f5f9" : "#1e293b",
  };

  return (
    <div className="metrics-container">

      {/* Error banner */}
      {error && (
        <div className="error-banner">
          ⚠️ Failed to fetch live metrics. Showing fallback data.
        </div>
      )}

      {/* Stat cards */}
      <div className="metrics-grid">
        <div className="metric-card">
          <h4>Total Requests</h4>
          <p>{data.total_requests}</p>
        </div>
        <div className="metric-card">
          <h4>Avg Tokens</h4>
          <p>{data.avg_tokens}</p>
        </div>
        <div className="metric-card">
          <h4>Avg Latency</h4>
          <p>{data.avg_latency_ms} ms</p>
        </div>
        <div className="metric-card">
          <h4>Errors</h4>
          <p className={data.error_count > 0 ? "metric-error" : ""}>{data.error_count}</p>
        </div>
        <div className="metric-card">
          <h4>Success Rate</h4>
          <p>{successRate}%</p>
        </div>
      </div>

      {/* Charts */}
      <div className="charts">

        {/* Line chart */}
        <div className="chart-card">
          <h3>📈 Questions Per Day</h3>
          {lineData.length === 0 ? (
            <p className="chart-empty">No data available yet.</p>
          ) : (
            <ResponsiveContainer width="100%" height={250}>
              <LineChart data={lineData}>
                <CartesianGrid strokeDasharray="3 3" stroke={darkMode ? "#334155" : "#e2e8f0"} />
                <XAxis dataKey="date" stroke={axisColor} tick={{ fontSize: 12 }} />
                <YAxis stroke={axisColor} tick={{ fontSize: 12 }} />
                <Tooltip contentStyle={tooltipStyle} />
                <Line
                  type="monotone"
                  dataKey="count"
                  stroke="#3b82f6"
                  strokeWidth={2}
                  dot={{ r: 3 }}
                  activeDot={{ r: 5 }}
                />
              </LineChart>
            </ResponsiveContainer>
          )}
        </div>

        {/* Pie chart */}
        <div className="chart-card">
          <h3>📊 Intent Distribution</h3>
          {pieData.length === 0 ? (
            <p className="chart-empty">No intent data available yet.</p>
          ) : (
            <ResponsiveContainer width="100%" height={250}>
              <PieChart>
                <Pie
                  data={pieData}
                  dataKey="value"
                  nameKey="name"
                  outerRadius={80}
                  label={({ name, percent }) =>
                    `${name} ${(percent * 100).toFixed(0)}%`
                  }
                >
                  {pieData.map((entry, index) => (
                    <Cell key={`cell-${index}`} fill={COLORS[index % COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip contentStyle={tooltipStyle} />
                <Legend />
              </PieChart>
            </ResponsiveContainer>
          )}
        </div>

      </div>
    </div>
  );
}

export default MetricsDashboard;