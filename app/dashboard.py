"""Lightweight HTML dashboard for orchestrator runs.

The UI intentionally mirrors the light, session-first shape of Devin's app:
recent sessions in a quiet sidebar, active work in the main pane, and details
loaded from the Devin API only when the user asks for them.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from jinja2 import Environment, select_autoescape

from . import db, insights
from .config import settings

router = APIRouter(tags=["dashboard"])


_TEMPLATE = Environment(autoescape=select_autoescape(default=True)).from_string("""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Devin Orchestrator</title>
  <style>
    :root {
      --bg: #f8f8f7;
      --panel: #ffffff;
      --sidebar: #f6f6f4;
      --border: #e6e6e6;
      --border-strong: #d7d7d7;
      --text: #242424;
      --muted: #7b7b7b;
      --faint: #aaaaaa;
      --accent: #3f74ff;
      --accent-2: #17a971;
      --accent-soft: #eef4ff;
      --ok: #248a3d;
      --ok-soft: #ebf7ee;
      --warn: #9a6a00;
      --warn-soft: #fff6d8;
      --err: #b42318;
      --err-soft: #fff0ee;
      --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      --shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      min-height: 100vh;
      color: var(--text);
      background:
        linear-gradient(180deg, #ffffff 0, #f7f8fb 340px, var(--bg) 100%);
      font-family: Inter, ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      letter-spacing: 0;
    }

    a { color: var(--accent); text-decoration: none; }
    a:hover { text-decoration: underline; }

    .shell {
      display: grid;
      grid-template-columns: 292px minmax(0, 1fr);
      min-height: 100vh;
    }

    .sidebar {
      display: flex;
      flex-direction: column;
      gap: 22px;
      border-right: 1px solid var(--border);
      background:
        linear-gradient(180deg, rgba(255,255,255,0.72), rgba(246,246,244,0.96)),
        var(--sidebar);
      padding: 20px 18px;
      min-width: 0;
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 10px;
      min-width: 0;
    }

    .brand-mark {
      display: grid;
      place-items: center;
      width: 30px;
      height: 30px;
      border-radius: 7px;
      background: #e9e9e9;
      color: #747474;
      font-weight: 560;
      flex: 0 0 auto;
    }

    .brand-title {
      min-width: 0;
      font-size: 15px;
      font-weight: 560;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .brand-subtitle {
      margin-top: 2px;
      color: var(--muted);
      font-size: 12px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .nav-item {
      display: flex;
      align-items: center;
      gap: 10px;
      width: 100%;
      padding: 9px 10px;
      border: 0;
      border-radius: 7px;
      background: transparent;
      color: var(--text);
      font: inherit;
      font-weight: 520;
      font-size: 15px;
      text-decoration: none;
      cursor: pointer;
    }

    .nav-item.active {
      background: var(--panel);
      box-shadow: var(--shadow);
    }

    .nav-item:hover {
      background: var(--panel);
      text-decoration: none;
    }

    .nav-icon {
      display: grid;
      place-items: center;
      width: 22px;
      height: 22px;
      border: 1.5px solid currentColor;
      border-radius: 6px;
      font-size: 12px;
      line-height: 1;
    }

    .section-label {
      display: flex;
      align-items: center;
      justify-content: space-between;
      color: var(--muted);
      font-size: 13px;
      font-weight: 520;
      margin-bottom: 10px;
    }

    .recent {
      display: flex;
      flex-direction: column;
      gap: 4px;
      min-width: 0;
    }

    .recent-link {
      display: grid;
      grid-template-columns: 9px minmax(0, 1fr);
      gap: 9px;
      align-items: start;
      padding: 9px 8px;
      border-radius: 7px;
      color: var(--text);
      min-width: 0;
      border: 1px solid transparent;
    }

    .recent-link:hover {
      background: var(--panel);
      border-color: var(--border);
      text-decoration: none;
    }

    .recent-link > span:last-child {
      display: block;
      min-width: 0;
    }

    .dot {
      width: 8px;
      height: 8px;
      margin-top: 6px;
      border-radius: 999px;
      background: var(--faint);
    }

    .dot.running, .dot.queued { background: var(--accent); }
    .dot.succeeded { background: var(--ok); }
    .dot.failed, .dot.expired { background: var(--err); }
    .dot.suspended { background: #d99000; }

    .recent-title {
      display: -webkit-box;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: normal;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      font-size: 13px;
      font-weight: 460;
      line-height: 1.28;
    }

    .recent-meta {
      display: block;
      color: var(--muted);
      font-size: 12px;
      margin-top: 4px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .sidebar-footer {
      margin-top: auto;
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      font-size: 12px;
      color: var(--muted);
    }

    .main {
      padding: 28px clamp(22px, 4vw, 56px) 48px;
      min-width: 0;
    }

    .topbar {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 20px;
      margin-bottom: 26px;
    }

    .eyebrow {
      color: var(--muted);
      font-size: 13px;
      margin-bottom: 6px;
    }

    h1 {
      margin: 0;
      font-size: 27px;
      line-height: 1.15;
      font-weight: 540;
    }

    .top-actions {
      display: flex;
      align-items: center;
      gap: 9px;
      flex-wrap: wrap;
      justify-content: flex-end;
    }

    .button {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-height: 34px;
      padding: 0 12px;
      border: 1px solid var(--border-strong);
      border-radius: 7px;
      background: var(--panel);
      color: var(--text);
      font-size: 13px;
      font-weight: 530;
      box-shadow: var(--shadow);
      cursor: pointer;
      transition: border-color .15s ease, box-shadow .15s ease, transform .15s ease;
    }

    .button:hover {
      text-decoration: none;
      border-color: #c9c9c9;
      box-shadow: 0 3px 10px rgba(0,0,0,0.06);
      transform: translateY(-1px);
    }
    .button.primary { background: var(--accent); color: #fff; border-color: var(--accent); }

    .summary-row {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      margin-bottom: 22px;
    }

    .metric {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 14px 15px;
      box-shadow: var(--shadow);
      position: relative;
      overflow: hidden;
    }

    .metric::before {
      content: "";
      position: absolute;
      inset: 0 auto 0 0;
      width: 3px;
      background: var(--accent);
      opacity: .62;
    }

    .metric-label {
      color: var(--muted);
      font-size: 12px;
      font-weight: 520;
    }

    .metric-value {
      margin-top: 5px;
      font-size: 24px;
      font-weight: 570;
      font-variant-numeric: tabular-nums;
    }

    .metric-note {
      color: var(--muted);
      margin-top: 3px;
      font-size: 12px;
      min-height: 16px;
    }

    .section-head {
      display: flex;
      align-items: end;
      justify-content: space-between;
      gap: 16px;
      margin: 28px 0 12px;
    }

    .section-title {
      margin: 0;
      font-size: 18px;
      line-height: 1.2;
      font-weight: 540;
    }

    .section-note {
      margin-top: 4px;
      color: var(--muted);
      font-size: 13px;
      line-height: 1.35;
    }

    .mock-badge {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      padding: 2px 9px;
      border-radius: 999px;
      background: #fff8e6;
      color: #8a5a00;
      border: 1px solid #f0dcab;
      font-size: 12px;
      font-weight: 560;
      white-space: nowrap;
    }

    .status-pill {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      min-height: 34px;
      padding: 0 11px;
      border: 1px solid var(--border);
      border-radius: 7px;
      background: rgba(255,255,255,0.72);
      color: var(--muted);
      font-size: 13px;
      font-weight: 520;
      box-shadow: var(--shadow);
      white-space: nowrap;
    }

    .status-dot {
      width: 7px;
      height: 7px;
      border-radius: 999px;
      background: var(--ok);
      box-shadow: 0 0 0 3px rgba(36,138,61,0.12);
    }

    .preview-grid {
      display: grid;
      grid-template-columns: repeat(6, minmax(0, 1fr));
      gap: 12px;
    }

    .preview-card {
      min-width: 0;
      background: rgba(255,255,255,0.92);
      border: 1px solid var(--border);
      border-radius: 8px;
      box-shadow: 0 1px 2px rgba(0,0,0,0.035), 0 12px 28px rgba(63,116,255,0.045);
      padding: 14px 15px;
      overflow: hidden;
    }

    .preview-card.wide { grid-column: span 3; }
    .preview-card.medium { grid-column: span 2; }

    .preview-card.full { grid-column: 1 / -1; }

    .preview-label {
      color: var(--muted);
      font-size: 12px;
      font-weight: 540;
      margin-bottom: 6px;
    }

    .preview-value {
      font-size: 25px;
      line-height: 1.05;
      font-weight: 570;
      font-variant-numeric: tabular-nums;
    }

    .preview-delta {
      margin-top: 5px;
      color: var(--ok);
      font-size: 12px;
    }

    .sparkline {
      width: 100%;
      height: 58px;
      margin-top: 12px;
      display: block;
    }

    .sparkline path.line {
      fill: none;
      stroke: var(--accent);
      stroke-width: 3;
      stroke-linecap: round;
      stroke-linejoin: round;
    }

    .mini-bars {
      display: flex;
      align-items: end;
      gap: 6px;
      height: 58px;
      margin-top: 12px;
    }

    .mini-bars span {
      flex: 1;
      min-width: 5px;
      border-radius: 4px 4px 0 0;
      background: linear-gradient(180deg, #a47cff, #6a4df4);
      opacity: .84;
    }

    .breakdown {
      display: grid;
      gap: 9px;
      margin-top: 12px;
    }

    .breakdown-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 44px;
      gap: 10px;
      align-items: center;
      font-size: 12px;
    }

    .breakdown-track {
      height: 7px;
      margin-top: 5px;
      border-radius: 999px;
      background: #eef1f7;
      overflow: hidden;
    }

    .breakdown-fill {
      display: block;
      height: 100%;
      border-radius: inherit;
      background: linear-gradient(90deg, #ff6b6b, #ff9b9b);
    }

    .donut-row {
      display: grid;
      grid-template-columns: 132px minmax(0, 1fr);
      gap: 18px;
      align-items: center;
      margin-top: 8px;
    }

    .donut {
      width: 124px;
      height: 124px;
      border-radius: 50%;
      background:
        radial-gradient(circle at center, #fff 0 44%, transparent 45%),
        conic-gradient(#23a55a 0 73%, #3f74ff 73% 86%, #8f63f4 86% 94%, #ffad3b 94% 100%);
      display: grid;
      place-items: center;
      box-shadow: inset 0 0 0 1px rgba(0,0,0,0.04);
    }

    .donut-center {
      text-align: center;
      font-size: 12px;
      color: var(--muted);
    }

    .donut-center strong {
      display: block;
      color: var(--text);
      font-size: 24px;
      font-weight: 570;
    }

    .legend {
      display: grid;
      gap: 9px;
      font-size: 12px;
    }

    .legend-item {
      display: grid;
      grid-template-columns: 10px minmax(0, 1fr) auto;
      gap: 8px;
      align-items: center;
    }

    .legend-dot {
      width: 9px;
      height: 9px;
      border-radius: 3px;
      background: var(--accent);
    }

    .trace-flow {
      display: grid;
      grid-template-columns: repeat(5, minmax(0, 1fr));
      gap: 10px;
      align-items: center;
      margin-top: 14px;
    }

    .trace-node {
      border: 1px solid #cfd9ff;
      border-radius: 8px;
      background: #f8faff;
      padding: 10px;
      min-height: 62px;
      text-align: center;
      font-size: 12px;
    }

    .trace-node strong {
      display: block;
      color: var(--text);
      font-weight: 560;
      margin-bottom: 3px;
    }

    .trace-node span { color: var(--muted); }

    .sessions {
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .session-card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      box-shadow: 0 1px 2px rgba(0,0,0,0.035), 0 10px 30px rgba(0,0,0,0.025);
      overflow: hidden;
      position: relative;
    }

    .session-card::before {
      content: "";
      display: block;
      height: 3px;
      background: linear-gradient(90deg, var(--accent), var(--accent-2));
    }

    .session-head {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto;
      gap: 18px;
      align-items: start;
      padding: 16px 18px;
      border-bottom: 1px solid var(--border);
    }

    .session-title {
      margin: 0 0 7px;
      font-size: 16px;
      line-height: 1.35;
      font-weight: 540;
    }

    .chips {
      display: flex;
      gap: 7px;
      flex-wrap: wrap;
      align-items: center;
    }

    .chip {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      padding: 2px 8px;
      border-radius: 999px;
      background: #f1f1f1;
      color: #555;
      font-size: 12px;
      font-weight: 520;
      white-space: nowrap;
    }

    .chip.running, .chip.queued { background: var(--accent-soft); color: #255bdc; }
    .chip.succeeded { background: var(--ok-soft); color: var(--ok); }
    .chip.failed, .chip.expired { background: var(--err-soft); color: var(--err); }
    .chip.suspended { background: var(--warn-soft); color: var(--warn); }

    .session-links {
      display: flex;
      gap: 8px;
      flex-wrap: wrap;
      justify-content: flex-end;
    }

    .session-body {
      padding: 15px 18px 18px;
    }

    .fields {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      margin-bottom: 16px;
    }

    .field {
      min-width: 0;
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 10px 11px;
      background: #fbfbfa;
    }

    .field-label {
      color: var(--muted);
      font-size: 11px;
      font-weight: 540;
      margin-bottom: 5px;
    }

    .field-value {
      min-height: 17px;
      overflow-wrap: anywhere;
      font-size: 13px;
      line-height: 1.3;
    }

    .mono {
      font-family: var(--mono);
      font-size: 12px;
    }

    .output {
      display: grid;
      gap: 10px;
      margin-top: 2px;
    }

    .output-box {
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 12px 13px;
      background: #fbfbfa;
    }

    .output-title {
      display: flex;
      align-items: center;
      gap: 8px;
      color: var(--muted);
      font-size: 12px;
      font-weight: 560;
      margin-bottom: 7px;
    }

    .output-text {
      font-size: 13px;
      line-height: 1.48;
      white-space: pre-wrap;
    }

    .related-list {
      margin: 0;
      padding-left: 18px;
      color: var(--text);
      font-size: 13px;
      line-height: 1.45;
    }

    details.trace {
      margin-top: 14px;
      border-top: 1px solid var(--border);
      padding-top: 13px;
    }

    details.trace > summary {
      cursor: pointer;
      color: var(--accent);
      font-size: 13px;
      font-weight: 540;
      list-style: none;
    }

    details.trace > summary::-webkit-details-marker { display: none; }

    .messages {
      display: grid;
      gap: 9px;
      margin-top: 12px;
      max-height: 360px;
      overflow: auto;
      padding-right: 4px;
    }

    .message {
      border: 1px solid var(--border);
      border-radius: 8px;
      background: #fbfbfa;
      padding: 10px 12px;
    }

    .message-meta {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      margin-bottom: 6px;
      color: var(--muted);
      font-size: 12px;
      font-weight: 540;
    }

    .message-body {
      font-size: 13px;
      line-height: 1.45;
      white-space: pre-wrap;
      overflow-wrap: anywhere;
    }

    .empty {
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--panel);
      padding: 36px;
      color: var(--muted);
      text-align: center;
      box-shadow: var(--shadow);
    }

    .muted { color: var(--muted); }

    [hidden] { display: none !important; }

    @media (max-width: 980px) {
      .shell { grid-template-columns: 1fr; }
      .sidebar { display: none; }
      .summary-row, .fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .preview-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .preview-card,
      .preview-card.wide,
      .preview-card.medium,
      .preview-card.full { grid-column: span 1; }
      .donut-row { grid-template-columns: 1fr; }
      .trace-flow { grid-template-columns: 1fr; }
      .session-head { grid-template-columns: 1fr; }
      .session-links { justify-content: flex-start; }
    }

    @media (max-width: 620px) {
      .main { padding: 20px 14px 36px; }
      .summary-row, .fields, .preview-grid { grid-template-columns: 1fr; }
      .preview-card,
      .preview-card.wide,
      .preview-card.medium,
      .preview-card.full { grid-column: 1; }
      .topbar { display: block; }
      .top-actions { justify-content: flex-start; margin-top: 14px; }
      .section-head { align-items: flex-start; flex-direction: column; }
    }
  </style>
</head>
<body>
  <div class="shell">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark">D</div>
        <div>
          <div class="brand-title">Devin Orchestrator</div>
          <div class="brand-subtitle">{{ repo }}</div>
        </div>
      </div>

      <nav>
        <button class="nav-item active" type="button" data-tab-target="live" data-scroll-target="#overview"><span class="nav-icon">□</span> Overview</button>
        <button class="nav-item" type="button" data-tab-target="live" data-scroll-target="#sessions"><span class="nav-icon">▣</span> Sessions</button>
        <button class="nav-item" type="button" data-tab-target="scale"><span class="nav-icon">↗</span> Scale preview</button>
      </nav>

      <section>
        <div class="section-label">
          <span>Recent</span>
          <span>{{ runs|length }}</span>
        </div>
        <div class="recent">
          {% if not runs %}
          <div class="muted" style="font-size:13px;padding:8px;">No sessions</div>
          {% endif %}
          {% for run in runs[:12] %}
          <a class="recent-link" href="#{{ run.id }}" title="{{ run.title }}">
            <span class="dot {{ run.status.value }}"></span>
            <span>
              <span class="recent-title">{{ run.title }}</span>
              <span class="recent-meta">{{ run.status.value }}{% if run.pr_urls %} · PR opened{% endif %}</span>
            </span>
          </a>
          {% endfor %}
        </div>
      </section>

      <div class="sidebar-footer">
        <a href="/api/runs">Runs API</a>
        <a href="/api/status">Status</a>
        <a href="/metrics">Metrics</a>
      </div>
    </aside>

    <main class="main">
      <div class="topbar">
        <div>
          <div class="eyebrow">{{ "Mock" if mock else "Live" }} · Devin v3 · org <span class="mono">{{ org or "not configured" }}</span></div>
          <h1>Observability Overview</h1>
          <div class="section-note">Real-time view of the Devin Orchestrator system.</div>
        </div>
        <div class="top-actions">
          <span class="status-pill"><span class="status-dot"></span> Auto-refresh 15s</span>
          <a class="button" href="/api/status">Status JSON</a>
          <button class="button primary" type="button" onclick="location.reload()">Refresh</button>
        </div>
      </div>

      <div data-tab-panel="live">
      <div class="section-head" id="overview">
        <div>
          <h2 class="section-title">Live system signals</h2>
          <div class="section-note">These numbers come from this local orchestrator and the Devin API cache.</div>
        </div>
      </div>

      <section class="summary-row" aria-label="Live run summary">
        <div class="metric">
          <div class="metric-label">Total sessions</div>
          <div class="metric-value">{{ stats.total_runs }}</div>
          <div class="metric-note">{{ in_flight }} active</div>
        </div>
        <div class="metric">
          <div class="metric-label">PRs from Devin</div>
          <div class="metric-value">{{ stats.prs_opened }}</div>
          <div class="metric-note">from stored run data</div>
        </div>
        <div class="metric">
          <div class="metric-label">ACUs consumed</div>
          <div class="metric-value">{{ stats.total_acus }}</div>
          <div class="metric-note">from session polling</div>
        </div>
        <div class="metric">
          <div class="metric-label">Devin insights</div>
          <div class="metric-value">{% if devin_total_acus is not none %}{{ devin_total_acus }}{% else %}—{% endif %}</div>
          <div class="metric-note">{{ "not available" if insights_stale else "from Devin API" }}</div>
        </div>
      </section>

      <div class="section-head" id="sessions">
        <div>
          <h2 class="section-title">Live sessions</h2>
          <div class="section-note">Actual Devin runs, GitHub links, structured outputs, and session messages.</div>
        </div>
      </div>

      <section class="sessions" aria-label="Live Devin sessions">
        {% if not runs %}
        <div class="empty">No sessions yet.</div>
        {% endif %}

        {% for run in runs %}
        <article class="session-card" id="{{ run.id }}">
          <header class="session-head">
            <div>
              <h2 class="session-title">{{ run.title }}</h2>
              <div class="chips">
                <span class="chip {{ run.status.value }}">{{ run.status.value }}</span>
                {% if run.status_detail %}<span class="chip">{{ run.status_detail }}</span>{% endif %}
                <span class="chip">{{ run.finding_type.value }}</span>
                {% if run.is_batch_parent %}<span class="chip">batch · {{ run.child_session_ids|length }}</span>{% endif %}
              </div>
            </div>
            <div class="session-links">
              {% if run.devin_session_url %}<a class="button" href="{{ run.devin_session_url }}" target="_blank" rel="noreferrer">Open Devin</a>{% endif %}
              {% if run.github_issue_number %}<a class="button" href="https://github.com/{{ repo }}/issues/{{ run.github_issue_number }}" target="_blank" rel="noreferrer">Issue #{{ run.github_issue_number }}</a>{% endif %}
              {% for url in run.pr_urls %}<a class="button primary" href="{{ url }}" target="_blank" rel="noreferrer">PR #{{ url.split('/')[-1] }}</a>{% endfor %}
            </div>
          </header>

          <div class="session-body">
            <div class="fields">
              <div class="field">
                <div class="field-label">Run ID</div>
                <div class="field-value mono">{{ run.id }}</div>
              </div>
              <div class="field">
                <div class="field-label">Devin session ID</div>
                <div class="field-value mono">{{ run.devin_session_id or "—" }}</div>
              </div>
              <div class="field">
                <div class="field-label">ACUs consumed</div>
                <div class="field-value mono">{% if run.acu_used is not none %}{{ run.acu_used }}{% else %}—{% endif %}</div>
              </div>
              <div class="field">
                <div class="field-label">Updated</div>
                <div class="field-value mono">{{ run.updated_at }}</div>
              </div>
              <div class="field">
                <div class="field-label">Playbook ID</div>
                <div class="field-value mono">{{ run.playbook_id or "—" }}</div>
              </div>
              <div class="field">
                <div class="field-label">Devin user ID</div>
                <div class="field-value mono">{{ run.devin_user_id or "—" }}</div>
              </div>
              <div class="field">
                <div class="field-label">Triggering actor</div>
                <div class="field-value">{{ run.triggering_actor or "—" }}</div>
              </div>
              <div class="field">
                <div class="field-label">Last error</div>
                <div class="field-value">{{ run.last_error or "—" }}</div>
              </div>
            </div>

            {% if run.structured_output %}
            {% set out = run.structured_output %}
            <div class="output">
              <div class="output-box">
                <div class="output-title">Devin structured output</div>
                <div class="chips">
                  {% if out.get('status') %}<span class="chip">{{ out.get('status') }}</span>{% endif %}
                  {% if out.get('risk_level') %}<span class="chip">{{ out.get('risk_level') }} risk</span>{% endif %}
                  {% if out.get('verification') and out.get('verification').get('tests_passed') is not none %}
                    <span class="chip">tests_passed={{ out.get('verification').get('tests_passed') }}</span>
                  {% endif %}
                  {% if out.get('verification') and out.get('verification').get('monitor_recovered') is not none %}
                    <span class="chip">monitor_recovered={{ out.get('verification').get('monitor_recovered') }}</span>
                  {% endif %}
                </div>
              </div>
              {% if out.get('root_cause') %}
              <div class="output-box">
                <div class="output-title">Root cause</div>
                <div class="output-text">{{ out.get('root_cause') }}</div>
              </div>
              {% endif %}
              {% if out.get('recommended_fix') %}
              <div class="output-box">
                <div class="output-title">Recommended fix</div>
                <div class="output-text">{{ out.get('recommended_fix') }}</div>
              </div>
              {% endif %}
              {% if out.get('summary') %}
              <div class="output-box">
                <div class="output-title">Summary</div>
                <div class="output-text">{{ out.get('summary') }}</div>
              </div>
              {% endif %}
              {% if out.get('related_findings') %}
              <div class="output-box">
                <div class="output-title">Related findings</div>
                <ul class="related-list">
                  {% for item in out.get('related_findings') %}
                  <li>{{ item }}</li>
                  {% endfor %}
                </ul>
              </div>
              {% endif %}
            </div>
            {% endif %}

            {% if run.devin_session_id %}
            <details class="trace">
              <summary>Show Devin session messages</summary>
              <div id="msgs-{{ run.id }}" class="messages" data-session="{{ run.devin_session_id }}">
                <div class="message"><div class="message-body muted">Loading…</div></div>
              </div>
            </details>
            {% endif %}
          </div>
        </article>
        {% endfor %}
      </section>
      </div>

      <div data-tab-panel="scale" hidden>
      <div class="section-head" id="customer-scale-preview">
        <div>
          <h2 class="section-title">Customer-scale preview</h2>
          <div class="section-note">Illustrative data showing how the dashboard reads after a week of customer traffic.</div>
        </div>
        <span class="mock-badge">Mock data</span>
      </div>

      <!-- Demo-only illustrative section; live session data remains in the sections above and below. -->
      <section class="preview-grid" aria-label="Mock customer-scale observability preview">
        <article class="preview-card">
          <div class="preview-label">Active sessions</div>
          <div class="preview-value">7</div>
          <div class="preview-delta">+2 vs last 7 days</div>
          <svg class="sparkline" viewBox="0 0 160 58" aria-hidden="true">
            <path class="line" d="M3 42 L18 46 L31 34 L45 40 L58 36 L73 39 L87 25 L101 31 L116 18 L130 34 L145 29 L157 16"></path>
          </svg>
        </article>
        <article class="preview-card">
          <div class="preview-label">PRs opened</div>
          <div class="preview-value" style="color:#1f9d55;">38</div>
          <div class="preview-delta">+12 vs last 7 days</div>
          <svg class="sparkline" viewBox="0 0 160 58" aria-hidden="true">
            <path class="line" style="stroke:#1f9d55" d="M3 43 L17 48 L31 46 L45 35 L59 37 L73 29 L87 28 L101 23 L115 35 L129 30 L143 40 L157 27"></path>
          </svg>
        </article>
        <article class="preview-card">
          <div class="preview-label">ACUs consumed</div>
          <div class="preview-value" style="color:#6a4df4;">1,240</div>
          <div class="preview-delta">+18% vs last 7 days</div>
          <div class="mini-bars" aria-hidden="true">
            <span style="height:22%"></span><span style="height:34%"></span><span style="height:48%"></span><span style="height:40%"></span><span style="height:34%"></span><span style="height:28%"></span><span style="height:36%"></span><span style="height:52%"></span><span style="height:70%"></span><span style="height:48%"></span><span style="height:76%"></span><span style="height:58%"></span><span style="height:51%"></span><span style="height:65%"></span><span style="height:88%"></span><span style="height:92%"></span>
          </div>
        </article>
        <article class="preview-card">
          <div class="preview-label">Success rate</div>
          <div class="preview-value" style="color:#1f9d55;">94%</div>
          <div class="preview-delta">+6pp vs last 7 days</div>
          <svg class="sparkline" viewBox="0 0 160 58" aria-hidden="true">
            <path class="line" style="stroke:#1f9d55" d="M3 39 L17 32 L31 36 L45 26 L59 34 L73 24 L87 35 L101 34 L115 18 L129 23 L143 19 L157 13"></path>
          </svg>
        </article>
        <article class="preview-card">
          <div class="preview-label">Time to PR p95</div>
          <div class="preview-value" style="color:#3478f6;">42m</div>
          <div class="preview-delta">-8m vs last 7 days</div>
          <svg class="sparkline" viewBox="0 0 160 58" aria-hidden="true">
            <path class="line" style="stroke:#3478f6" d="M3 24 L17 24 L31 13 L45 28 L59 27 L73 37 L87 31 L101 40 L115 40 L129 34 L143 42 L157 35"></path>
          </svg>
        </article>
        <article class="preview-card">
          <div class="preview-label">Failure reasons</div>
          <div class="breakdown">
            <div class="breakdown-row"><div>Tests failed<div class="breakdown-track"><span class="breakdown-fill" style="width:32%"></span></div></div><strong>32%</strong></div>
            <div class="breakdown-row"><div>Lint / type errors<div class="breakdown-track"><span class="breakdown-fill" style="width:25%"></span></div></div><strong>25%</strong></div>
            <div class="breakdown-row"><div>Build failed<div class="breakdown-track"><span class="breakdown-fill" style="width:18%"></span></div></div><strong>18%</strong></div>
            <div class="breakdown-row"><div>Timeout<div class="breakdown-track"><span class="breakdown-fill" style="width:15%"></span></div></div><strong>15%</strong></div>
            <div class="breakdown-row"><div>Other<div class="breakdown-track"><span class="breakdown-fill" style="width:10%"></span></div></div><strong>10%</strong></div>
          </div>
        </article>

        <article class="preview-card wide">
          <div class="preview-label">Throughput over time</div>
          <svg class="sparkline" viewBox="0 0 360 130" style="height:140px;margin-top:8px;" aria-hidden="true">
            <path d="M24 108 H342 M24 82 H342 M24 56 H342 M24 30 H342" stroke="#edf0f5" stroke-width="1"></path>
            <path class="line" d="M26 82 L76 94 L126 72 L176 40 L226 58 L276 65 L326 38" style="stroke:#3478f6"></path>
            <path class="line" d="M26 96 L76 100 L126 92 L176 68 L226 82 L276 84 L326 66" style="stroke:#1f9d55"></path>
          </svg>
          <div class="chips">
            <span class="chip running">PRs opened</span>
            <span class="chip succeeded">Sessions started</span>
          </div>
        </article>
        <article class="preview-card medium">
          <div class="preview-label">Sessions by status</div>
          <div class="donut-row">
            <div class="donut"><div class="donut-center"><strong>52</strong>Total</div></div>
            <div class="legend">
              <div class="legend-item"><span class="legend-dot" style="background:#23a55a"></span><span>Completed</span><strong>38</strong></div>
              <div class="legend-item"><span class="legend-dot" style="background:#3f74ff"></span><span>Running</span><strong>7</strong></div>
              <div class="legend-item"><span class="legend-dot" style="background:#8f63f4"></span><span>Waiting</span><strong>4</strong></div>
              <div class="legend-item"><span class="legend-dot" style="background:#ffad3b"></span><span>Failed</span><strong>3</strong></div>
            </div>
          </div>
        </article>
        <article class="preview-card medium">
          <div class="preview-label">Findings by type</div>
          <div class="donut-row">
            <div class="donut" style="background:radial-gradient(circle at center,#fff 0 44%,transparent 45%),conic-gradient(#3478f6 0 33%,#23a55a 33% 58%,#8f63f4 58% 77%,#ffad3b 77% 91%,#c5ccda 91% 100%);"><div class="donut-center"><strong>128</strong>Total</div></div>
            <div class="legend">
              <div class="legend-item"><span class="legend-dot" style="background:#3478f6"></span><span>Dependency</span><strong>42</strong></div>
              <div class="legend-item"><span class="legend-dot" style="background:#23a55a"></span><span>Code quality</span><strong>32</strong></div>
              <div class="legend-item"><span class="legend-dot" style="background:#8f63f4"></span><span>Security</span><strong>24</strong></div>
              <div class="legend-item"><span class="legend-dot" style="background:#ffad3b"></span><span>Bug</span><strong>18</strong></div>
            </div>
          </div>
        </article>
        <article class="preview-card full">
          <div class="preview-label">Trace overview</div>
          <div class="section-note">Total trace time 11.63s · session sess_01JX7P8K2QZK3N6JQ7T6Y9VZ1R</div>
          <div class="trace-flow">
            <div class="trace-node"><strong>Webhook</strong><span>125 ms</span></div>
            <div class="trace-node"><strong>Orchestrator</strong><span>320 ms</span></div>
            <div class="trace-node"><strong>Devin API</strong><span>8.42 s</span></div>
            <div class="trace-node"><strong>Git provider</strong><span>620 ms</span></div>
            <div class="trace-node"><strong>CI checks</strong><span>2.14 s</span></div>
          </div>
        </article>
      </section>
      </div>
    </main>
  </div>

  <script>
    const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#039;'
    }[char]));

    function normalizeMessages(payload) {
      const root = payload && Object.prototype.hasOwnProperty.call(payload, 'messages')
        ? payload.messages
        : payload;
      if (Array.isArray(root)) return root;
      if (root && Array.isArray(root.items)) return root.items;
      return [];
    }

    function messageTimestamp(value) {
      if (!value) return '';
      if (typeof value === 'number') {
        const ms = value > 1000000000000 ? value : value * 1000;
        return new Date(ms).toLocaleString();
      }
      const date = new Date(value);
      return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
    }

    function messageSource(message) {
      return message.source || message.role || message.sender || 'message';
    }

    function messageBody(message) {
      if (message.message !== undefined) return message.message;
      if (message.content !== undefined) return message.content;
      if (message.text !== undefined) return message.text;
      return JSON.stringify(message, null, 2);
    }

    function renderMessages(messages) {
      if (!messages.length) {
        return '<div class="message"><div class="message-body muted">No messages returned by Devin.</div></div>';
      }
      return messages.map(message => {
        const source = escapeHtml(messageSource(message));
        const time = escapeHtml(messageTimestamp(message.created_at || message.timestamp || message.updated_at));
        const body = escapeHtml(messageBody(message));
        return `
          <div class="message">
            <div class="message-meta"><span>${source}</span><span>${time}</span></div>
            <div class="message-body">${body}</div>
          </div>
        `;
      }).join('');
    }

    function showTab(tabName, scrollTarget) {
      document.querySelectorAll('[data-tab-panel]').forEach(panel => {
        panel.hidden = panel.dataset.tabPanel !== tabName;
      });
      document.querySelectorAll('[data-tab-target]').forEach(item => {
        const active = item.dataset.tabTarget === tabName
          && (!scrollTarget || item.dataset.scrollTarget === scrollTarget);
        item.classList.toggle('active', active);
      });
      if (scrollTarget) {
        requestAnimationFrame(() => {
          document.querySelector(scrollTarget)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
      } else {
        window.scrollTo({ top: 0, behavior: 'smooth' });
      }
    }

    document.querySelectorAll('[data-tab-target]').forEach(item => {
      item.addEventListener('click', () => {
        showTab(item.dataset.tabTarget, item.dataset.scrollTarget);
      });
    });

    document.querySelectorAll('.recent-link').forEach(link => {
      link.addEventListener('click', event => {
        event.preventDefault();
        showTab('live', link.getAttribute('href'));
      });
    });

    document.querySelectorAll('details.trace').forEach(details => {
      details.addEventListener('toggle', async () => {
        if (!details.open) return;
        const box = details.querySelector('.messages');
        if (!box || box.dataset.loaded === '1') return;
        const sid = box.dataset.session;
        try {
          const response = await fetch(`/api/sessions/${encodeURIComponent(sid)}/messages`);
          const payload = await response.json();
          if (!response.ok || payload.error) {
            throw new Error(payload.error || `HTTP ${response.status}`);
          }
          box.innerHTML = renderMessages(normalizeMessages(payload));
          box.dataset.loaded = '1';
        } catch (error) {
          box.innerHTML = `<div class="message"><div class="message-body muted">Unable to load messages: ${escapeHtml(error.message || error)}</div></div>`;
        }
      });
    });

    window.setInterval(() => {
      const scalePanel = document.querySelector('[data-tab-panel="scale"]');
      if (scalePanel && !scalePanel.hidden) return;
      if (!document.querySelector('details[open]')) {
        window.location.reload();
      }
    }, 15000);
  </script>
</body>
</html>""")


@router.get("/", response_class=HTMLResponse)
@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard() -> HTMLResponse:
    runs = db.list_runs(limit=50)
    stats = db.stats()
    in_flight = (
        stats["by_status"].get("queued", 0)
        + stats["by_status"].get("running", 0)
        + stats["by_status"].get("suspended", 0)
    )
    insights_cache = insights.latest()
    consumption = insights_cache.get("consumption") or {}
    devin_total_acus = (
        consumption.get("total_acus") if isinstance(consumption, dict) else None
    )
    fetched_at = insights_cache.get("fetched_at")

    import time as _time

    insights_stale = not fetched_at or (_time.time() - fetched_at) > 300

    return HTMLResponse(
        _TEMPLATE.render(
            runs=runs,
            stats=stats,
            in_flight=in_flight,
            repo=settings.github_repo,
            org=settings.devin_org_id,
            mock=settings.devin_mock,
            devin_total_acus=devin_total_acus,
            insights_stale=insights_stale,
        )
    )
