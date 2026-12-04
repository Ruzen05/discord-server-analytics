"""Embedded aiohttp web dashboard and JSON/PNG API server."""

from __future__ import annotations

import logging
import secrets
from typing import Any

from aiohttp import web

from server_analytics.config import BotConfig
from server_analytics.db.base import AnalyticsStore, clamp_days
from server_analytics.services.charts import CHART_TYPES, render_chart_by_type

logger = logging.getLogger(__name__)


class WebDashboard:
    """Concurrent aiohttp HTTP server serving the dark-mode analytics UI and API."""

    def __init__(self, store: AnalyticsStore, config: BotConfig) -> None:
        self._store = store
        self._config = config
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._app: web.Application = self.create_app()

    @property
    def app(self) -> web.Application:
        return self._app

    @property
    def is_running(self) -> bool:
        return self._runner is not None and self._site is not None

    def create_app(self) -> web.Application:
        """Build and configure the `aiohttp.web.Application`."""
        app = web.Application(middlewares=[self._auth_middleware])
        app.router.add_get("/health", self._handle_health)
        app.router.add_get("/", self._handle_index)
        app.router.add_get("/api/guilds", self._handle_list_guilds)
        app.router.add_get("/api/guilds/{guild_id}/overview", self._handle_guild_overview)
        app.router.add_get(
            "/api/guilds/{guild_id}/chart/{chart_type}.png",
            self._handle_guild_chart,
        )
        return app

    async def start(self) -> None:
        """Start the aiohttp AppRunner and bind the TCP site."""
        if self._runner is not None:
            return
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(
            self._runner,
            host=self._config.web_host,
            port=self._config.web_port,
        )
        await self._site.start()
        logger.info(
            "Web dashboard listening on http://%s:%d",
            self._config.web_host,
            self._config.web_port,
        )

    async def stop(self) -> None:
        """Stop the aiohttp server cleanly."""
        if self._runner is None:
            return
        runner = self._runner
        self._runner = None
        self._site = None
        await runner.cleanup()
        logger.info("Web dashboard stopped.")

    @web.middleware
    async def _auth_middleware(
        self,
        request: web.Request,
        handler: web.Handler,
    ) -> web.StreamResponse:
        expected = self._config.dashboard_auth_token
        if not expected or request.path == "/health":
            return await handler(request)

        auth_header = request.headers.get("Authorization", "")
        bearer_token = ""
        if auth_header.startswith("Bearer "):
            bearer_token = auth_header[7:].strip()
        query_token = request.query.get("token", "").strip()

        provided = bearer_token or query_token
        if not provided or not secrets.compare_digest(provided, expected):
            if request.path.startswith("/api/"):
                return web.json_response({"error": "Unauthorized"}, status=401)
            return web.Response(
                text="401 Unauthorized — supply ?token=... or Authorization: Bearer <token>",
                status=401,
                content_type="text/plain",
            )
        return await handler(request)

    async def _handle_health(self, _request: web.Request) -> web.Response:
        db_ok = await self._store.health_check()
        payload: dict[str, Any] = {
            "status": "ok" if db_ok else "degraded",
            "db_backend": self._config.db_backend,
            "db_healthy": db_ok,
        }
        return web.json_response(payload, status=200 if db_ok else 503)

    async def _handle_index(self, _request: web.Request) -> web.Response:
        return web.Response(text=_DASHBOARD_HTML, content_type="text/html")

    async def _handle_list_guilds(self, _request: web.Request) -> web.Response:
        guilds = await self._store.list_guilds()
        return web.json_response({"guilds": [g.to_dict() for g in guilds]})

    async def _handle_guild_overview(self, request: web.Request) -> web.Response:
        guild_id, days, error_resp = self._parse_guild_and_days(request)
        if error_resp is not None:
            return error_resp

        guild = await self._store.get_guild(guild_id)
        if guild is None:
            return web.json_response({"error": "Guild not found"}, status=404)

        overview = await self._store.get_guild_overview(guild_id, days=days)
        return web.json_response(overview.to_dict())

    async def _handle_guild_chart(self, request: web.Request) -> web.Response:
        guild_id, days, error_resp = self._parse_guild_and_days(request)
        if error_resp is not None:
            return error_resp

        chart_type = request.match_info.get("chart_type", "").strip().lower()
        if chart_type not in CHART_TYPES:
            return web.json_response(
                {"error": f"Invalid chart_type {chart_type!r}; expected one of {CHART_TYPES}."},
                status=400,
            )

        guild = await self._store.get_guild(guild_id)
        if guild is None:
            return web.json_response({"error": "Guild not found"}, status=404)

        overview = await self._store.get_guild_overview(guild_id, days=days)
        buf = render_chart_by_type(chart_type, overview)
        return web.Response(
            body=buf.getvalue(),
            content_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @staticmethod
    def _parse_guild_and_days(
        request: web.Request,
    ) -> tuple[int, int, web.Response | None]:
        raw_guild_id = request.match_info.get("guild_id", "")
        try:
            guild_id = int(raw_guild_id)
            if guild_id <= 0:
                raise ValueError
        except ValueError:
            return 0, 30, web.json_response({"error": "Invalid guild_id"}, status=400)

        raw_days = request.query.get("days", "30")
        try:
            days = clamp_days(int(raw_days))
        except ValueError as exc:
            return 0, 30, web.json_response({"error": str(exc)}, status=400)

        return guild_id, days, None


_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Discord Server Analytics</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"></script>
  <style>
    :root {
      --bg-root: #111214;
      --bg-card: #1e1f22;
      --bg-elevated: #2b2d31;
      --border: #383a40;
      --text: #f2f3f5;
      --muted: #b5bac1;
      --blurple: #5865f2;
      --cyan: #00a8fc;
      --green: #57f287;
      --red: #ed4245;
      --gold: #fee75c;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      background: var(--bg-root);
      color: var(--text);
      line-height: 1.5;
    }
    header {
      background: var(--bg-card);
      border-bottom: 1px solid var(--border);
      padding: 1rem 1.5rem;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 1rem;
    }
    .brand { display: flex; align-items: center; gap: 0.75rem; }
    .brand-dot {
      width: 12px; height: 12px; border-radius: 50%;
      background: var(--blurple);
      box-shadow: 0 0 12px var(--blurple);
    }
    h1 { font-size: 1.15rem; margin: 0; font-weight: 700; }
    .subtitle { font-size: 0.8rem; color: var(--muted); }
    .controls { display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: center; }
    select, button {
      background: var(--bg-elevated);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.5rem 0.85rem;
      font-size: 0.9rem;
      cursor: pointer;
    }
    button.active {
      background: var(--blurple);
      border-color: var(--blurple);
      font-weight: 600;
    }
    main { max-width: 1280px; margin: 0 auto; padding: 1.5rem; }
    .kpi-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(185px, 1fr));
      gap: 1rem;
      margin-bottom: 1.5rem;
    }
    .card {
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1.1rem 1.25rem;
    }
    .kpi-label {
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--muted);
    }
    .kpi-value {
      font-size: 1.65rem;
      font-weight: 700;
      margin-top: 0.35rem;
    }
    .kpi-sub { font-size: 0.8rem; color: var(--muted); margin-top: 0.2rem; }
    .charts-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
      gap: 1rem;
      margin-bottom: 1.5rem;
    }
    .card h2 {
      font-size: 1rem;
      margin: 0 0 0.9rem 0;
      font-weight: 600;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.5rem;
    }
    .chart-box { position: relative; height: 270px; }
    .png-card { margin-bottom: 1.5rem; }
    .png-toolbar { display: flex; flex-wrap: wrap; gap: 0.5rem; margin-bottom: 1rem; }
    .png-preview {
      width: 100%;
      max-height: 460px;
      object-fit: contain;
      border-radius: 8px;
      background: var(--bg-elevated);
      border: 1px solid var(--border);
    }
    .tables-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
      gap: 1rem;
    }
    table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
    th, td {
      text-align: left;
      padding: 0.6rem 0.5rem;
      border-bottom: 1px solid var(--border);
    }
    th { color: var(--muted); font-weight: 600; font-size: 0.8rem; text-transform: uppercase; }
    .num { text-align: right; font-variant-numeric: tabular-nums; }
    .empty-state {
      text-align: center;
      padding: 3rem 1rem;
      color: var(--muted);
    }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <div class="brand-dot"></div>
      <div>
        <h1>Discord Server Analytics</h1>
        <div class="subtitle">Privacy-respecting activity metrics • MySQL-backed</div>
      </div>
    </div>
    <div class="controls">
      <select id="guildSelect" aria-label="Select Discord Server"></select>
      <select id="daysSelect" aria-label="Select Timeframe">
        <option value="7">Last 7 days</option>
        <option value="14">Last 14 days</option>
        <option value="30" selected>Last 30 days</option>
      </select>
    </div>
  </header>

  <main>
    <div id="emptyBanner" class="card empty-state" style="display:none;">
      No guilds tracked yet. Invite the bot or send messages in a tracked server to populate analytics.
    </div>

    <section id="dashboardContent" style="display:none;">
      <div class="kpi-grid">
        <div class="card">
          <div class="kpi-label">Total Messages</div>
          <div class="kpi-value" id="kpiMessages">0</div>
          <div class="kpi-sub" id="kpiWords">0 words logged</div>
        </div>
        <div class="card">
          <div class="kpi-label">Unique Authors</div>
          <div class="kpi-value" id="kpiAuthors">0</div>
          <div class="kpi-sub" id="kpiMembers">0 total members</div>
        </div>
        <div class="card">
          <div class="kpi-label">Peak Hour (UTC)</div>
          <div class="kpi-value" id="kpiPeakHour">—</div>
          <div class="kpi-sub">Most active UTC hour</div>
        </div>
        <div class="card">
          <div class="kpi-label">Top Channel</div>
          <div class="kpi-value" id="kpiTopChannel">—</div>
          <div class="kpi-sub" id="kpiTopChannelCount">0 messages</div>
        </div>
        <div class="card">
          <div class="kpi-label">Voice Hours</div>
          <div class="kpi-value" id="kpiVoiceHours">0.0h</div>
          <div class="kpi-sub">Completed voice sessions</div>
        </div>
        <div class="card">
          <div class="kpi-label">Net Member Change</div>
          <div class="kpi-value" id="kpiNetMembers">0</div>
          <div class="kpi-sub" id="kpiJoinLeave">+0 / -0</div>
        </div>
      </div>

      <div class="charts-grid">
        <div class="card">
          <h2>Daily Messages &amp; Active Authors</h2>
          <div class="chart-box"><canvas id="messagesChart"></canvas></div>
        </div>
        <div class="card">
          <h2>Top Channels</h2>
          <div class="chart-box"><canvas id="channelsChart"></canvas></div>
        </div>
        <div class="card">
          <h2>Member Joins vs Leaves</h2>
          <div class="chart-box"><canvas id="membersChart"></canvas></div>
        </div>
      </div>

      <div class="card png-card">
        <h2>Rendered PNG Analytics Report (Matplotlib)</h2>
        <div class="png-toolbar" id="pngButtons">
          <button type="button" data-chart="heatmap" class="active">7x24 Hourly Heatmap</button>
          <button type="button" data-chart="messages">Daily Messages PNG</button>
          <button type="button" data-chart="channels">Top Channels PNG</button>
          <button type="button" data-chart="members">Member Flow PNG</button>
        </div>
        <img id="pngChartImg" class="png-preview" alt="Server Analytics Chart" />
      </div>

      <div class="tables-grid">
        <div class="card">
          <h2>Top Channels</h2>
          <table>
            <thead>
              <tr><th>Channel</th><th class="num">Messages</th><th class="num">Authors</th></tr>
            </thead>
            <tbody id="topChannelsBody"></tbody>
          </table>
        </div>
        <div class="card">
          <h2>Top Contributors</h2>
          <table>
            <thead>
              <tr><th>Member</th><th class="num">Messages</th><th class="num">Words</th></tr>
            </thead>
            <tbody id="topUsersBody"></tbody>
          </table>
        </div>
      </div>
    </section>
  </main>

  <script>
    const urlParams = new URLSearchParams(window.location.search);
    const authToken = urlParams.get("token") || "";
    const guildSelect = document.getElementById("guildSelect");
    const daysSelect = document.getElementById("daysSelect");
    const pngChartImg = document.getElementById("pngChartImg");
    let activePngType = "heatmap";
    let charts = { messages: null, channels: null, members: null };

    function withToken(url) {
      if (!authToken) return url;
      const sep = url.includes("?") ? "&" : "?";
      return `${url}${sep}token=${encodeURIComponent(authToken)}`;
    }

    async function apiGet(path) {
      const resp = await fetch(withToken(path));
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      return resp.json();
    }

    function updatePngPreview() {
      const guildId = guildSelect.value;
      const days = daysSelect.value;
      if (!guildId) return;
      pngChartImg.src = withToken(`/api/guilds/${guildId}/chart/${activePngType}.png?days=${days}&_=${Date.now()}`);
    }

    function renderTables(overview) {
      const chBody = document.getElementById("topChannelsBody");
      chBody.replaceChildren();
      for (const ch of overview.top_channels) {
        const tr = document.createElement("tr");
        const tdName = document.createElement("td");
        tdName.textContent = `#${ch.channel_name}`;
        const tdMsg = document.createElement("td");
        tdMsg.className = "num";
        tdMsg.textContent = ch.message_count.toLocaleString();
        const tdAuth = document.createElement("td");
        tdAuth.className = "num";
        tdAuth.textContent = ch.unique_authors.toLocaleString();
        tr.append(tdName, tdMsg, tdAuth);
        chBody.appendChild(tr);
      }

      const usrBody = document.getElementById("topUsersBody");
      usrBody.replaceChildren();
      for (const u of overview.top_users) {
        const tr = document.createElement("tr");
        const tdName = document.createElement("td");
        tdName.textContent = u.username;
        const tdMsg = document.createElement("td");
        tdMsg.className = "num";
        tdMsg.textContent = u.message_count.toLocaleString();
        const tdWords = document.createElement("td");
        tdWords.className = "num";
        tdWords.textContent = u.total_words.toLocaleString();
        tr.append(tdName, tdMsg, tdWords);
        usrBody.appendChild(tr);
      }
    }

    function renderInteractiveCharts(overview) {
      if (typeof Chart === "undefined") return;
      for (const key of Object.keys(charts)) {
        if (charts[key]) { charts[key].destroy(); charts[key] = null; }
      }

      const labels = overview.daily_messages.map(d => d.date.slice(5));
      charts.messages = new Chart(document.getElementById("messagesChart"), {
        type: "line",
        data: {
          labels,
          datasets: [
            {
              label: "Messages",
              data: overview.daily_messages.map(d => d.message_count),
              borderColor: "#5865f2",
              backgroundColor: "rgba(88,101,242,0.18)",
              fill: true,
              tension: 0.28,
            },
            {
              label: "Unique Authors",
              data: overview.daily_messages.map(d => d.unique_authors),
              borderColor: "#00a8fc",
              borderDash: [5, 4],
              tension: 0.28,
            }
          ]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { labels: { color: "#f2f3f5" } } },
          scales: {
            x: { ticks: { color: "#b5bac1" }, grid: { color: "#2b2d31" } },
            y: { beginAtZero: true, ticks: { color: "#b5bac1" }, grid: { color: "#2b2d31" } }
          }
        }
      });

      const topCh = overview.top_channels.slice(0, 8);
      charts.channels = new Chart(document.getElementById("channelsChart"), {
        type: "bar",
        data: {
          labels: topCh.map(c => `#${c.channel_name}`),
          datasets: [{
            label: "Messages",
            data: topCh.map(c => c.message_count),
            backgroundColor: "#5865f2",
            borderRadius: 6,
          }]
        },
        options: {
          indexAxis: "y",
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: {
            x: { beginAtZero: true, ticks: { color: "#b5bac1" }, grid: { color: "#2b2d31" } },
            y: { ticks: { color: "#f2f3f5" }, grid: { display: false } }
          }
        }
      });

      charts.members = new Chart(document.getElementById("membersChart"), {
        type: "bar",
        data: {
          labels: overview.member_flow.map(m => m.date.slice(5)),
          datasets: [
            { label: "Joins", data: overview.member_flow.map(m => m.joins), backgroundColor: "#57f287" },
            { label: "Leaves", data: overview.member_flow.map(m => -m.leaves), backgroundColor: "#ed4245" }
          ]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { labels: { color: "#f2f3f5" } } },
          scales: {
            x: { stacked: true, ticks: { color: "#b5bac1" }, grid: { color: "#2b2d31" } },
            y: { stacked: true, ticks: { color: "#b5bac1" }, grid: { color: "#2b2d31" } }
          }
        }
      });
    }

    async function loadOverview() {
      const guildId = guildSelect.value;
      if (!guildId) return;
      const days = daysSelect.value;
      const overview = await apiGet(`/api/guilds/${guildId}/overview?days=${days}`);
      const s = overview.summary;

      document.getElementById("kpiMessages").textContent = s.total_messages.toLocaleString();
      document.getElementById("kpiWords").textContent = `${s.total_words.toLocaleString()} words logged`;
      document.getElementById("kpiAuthors").textContent = s.unique_authors.toLocaleString();
      document.getElementById("kpiMembers").textContent = `${s.member_count.toLocaleString()} total members`;
      document.getElementById("kpiPeakHour").textContent =
        s.peak_hour_utc === null ? "—" : `${String(s.peak_hour_utc).padStart(2, "0")}:00`;
      document.getElementById("kpiTopChannel").textContent =
        s.top_channel_name ? `#${s.top_channel_name}` : "—";
      document.getElementById("kpiTopChannelCount").textContent =
        `${s.top_channel_messages.toLocaleString()} messages`;
      document.getElementById("kpiVoiceHours").textContent = `${s.voice_hours.toFixed(1)}h`;
      const netPrefix = s.net_members > 0 ? "+" : "";
      document.getElementById("kpiNetMembers").textContent = `${netPrefix}${s.net_members}`;
      document.getElementById("kpiJoinLeave").textContent = `+${s.joins} / -${s.leaves}`;

      renderInteractiveCharts(overview);
      renderTables(overview);
      updatePngPreview();
    }

    async function init() {
      const data = await apiGet("/api/guilds");
      const guilds = data.guilds || [];
      if (guilds.length === 0) {
        document.getElementById("emptyBanner").style.display = "block";
        document.getElementById("dashboardContent").style.display = "none";
        return;
      }
      document.getElementById("emptyBanner").style.display = "none";
      document.getElementById("dashboardContent").style.display = "block";

      guildSelect.replaceChildren();
      for (const g of guilds) {
        const opt = document.createElement("option");
        opt.value = g.guild_id;
        opt.textContent = `${g.guild_name} (${g.member_count} members)`;
        guildSelect.appendChild(opt);
      }
      await loadOverview();
    }

    guildSelect.addEventListener("change", loadOverview);
    daysSelect.addEventListener("change", loadOverview);
    document.getElementById("pngButtons").addEventListener("click", (ev) => {
      const btn = ev.target.closest("button[data-chart]");
      if (!btn) return;
      activePngType = btn.dataset.chart;
      for (const b of document.querySelectorAll("#pngButtons button")) {
        b.classList.toggle("active", b === btn);
      }
      updatePngPreview();
    });

    init().catch(err => console.error("Failed to initialize dashboard:", err));
  </script>
</body>
</html>
"""
