# Discord Server Analytics

[![CI](https://github.com/Ruzen05/discord-server-analytics/actions/workflows/ci.yml/badge.svg)](https://github.com/Ruzen05/discord-server-analytics/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MySQL 8.4](https://img.shields.io/badge/MySQL-8.4-4479A1?logo=mysql&logoColor=white)](https://www.mysql.com/)
[![discord.py 2.5](https://img.shields.io/badge/discord.py-2.5%2B-5865F2?logo=discord&logoColor=white)](https://discordpy.readthedocs.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-57F287.svg)](LICENSE)

A production-ready, privacy-respecting Discord server analytics bot backed by **MySQL** (`aiomysql`), featuring headless **Matplotlib** PNG chart generation for Discord slash commands and an embedded dark-mode **`aiohttp`** web dashboard.

---

## Architecture

```mermaid
flowchart LR
    Discord["Discord Gateway\n(Messages, Members, Voice, /analytics)"]
    Bot["ServerAnalyticsBot\n(discord.py + AnalyticsCog)"]
    Store["AnalyticsStore Protocol"]
    MySQL[("MySQL 8.4\n(aiomysql Pool)")]
    SQLite[("SQLite\n(aiosqlite Dev/Test)")]
    Charts["Headless Matplotlib\n(Agg PNG Renderer)"]
    Web["Embedded Web Dashboard\n(aiohttp.web :8080)"]
    Browser["Browser / REST Client"]

    Discord <--> Bot
    Bot --> Store
    Store --> MySQL
    Store -. optional dev/test .-> SQLite
    Bot --> Charts
    Web --> Store
    Web --> Charts
    Web <--> Browser
```

## Privacy Guarantee

- **No raw message content is ever stored.** The `on_message` listener computes `word_count` and `attachment_count` in memory and immediately discards the message text.
- Persisted records contain only structural metadata (`guild_id`, `channel_id`, `channel_name`, `user_id`, `username`, counts, and UTC timestamps).
- See [`docs/MYSQL_SCHEMA.md`](docs/MYSQL_SCHEMA.md) for the exact MySQL 8 schema and indexing strategy.

---

## Features

- **MySQL-First Persistence (`aiomysql`)**: Connection pooling, `InnoDB` tables with `BIGINT UNSIGNED` snowflakes, `DATETIME(6)` UTC timestamps, composite indexes, and automatic SQL migration runner on startup (`src/server_analytics/migrations/001_initial_mysql.sql`).
- **SQLite Dev/CI Mode (`aiosqlite`)**: Drop-in `AnalyticsStore` backend (`DB_BACKEND=sqlite`) for local development or CI testing without a running MySQL server.
- **Headless Dark-Theme Charts (`Agg`)**: In-memory `io.BytesIO` PNG rendering with zero temporary files and clean figure disposal:
  - Daily Messages & Unique Authors (`messages`)
  - Top Active Channels (`channels`)
  - 7x24 UTC Hourly Activity Heatmap (`heatmap`)
  - Member Joins, Leaves & Net Flow (`members`)
- **Embedded Web Dashboard (`aiohttp.web`)**: Concurrent dark-mode HTML5 UI with guild switcher, `7d`/`14d`/`30d` timeframe selector, KPI cards, interactive Chart.js graphs, Matplotlib PNG chart viewer, and optional `DASHBOARD_AUTH_TOKEN` bearer/query protection.

---

## Slash Commands

| Command | Arguments | Description |
| --- | --- | --- |
| `/analytics summary` | `days` (`1–90`, default `30`) | Server KPI embed: total messages, unique authors, peak UTC hour, top channel, voice hours, and net member change. |
| `/analytics chart` | `chart_type` (`messages` \| `channels` \| `heatmap` \| `members`), `days` (`1–90`) | Renders and attaches a high-DPI dark-theme Matplotlib PNG chart. |
| `/analytics top-users` | `days` (`1–90`, default `30`) | Displays the top 10 server contributors by message count and word count. |
| `/analytics dashboard` | — | Ephemeral status card with the live web dashboard URL, database health, and access mode. |

---

## Web Dashboard & API Endpoints

| Method & Path | Auth | Description |
| --- | --- | --- |
| `GET /health` | Open | JSON health probe (`status`, `db_backend`, `db_healthy`). Returns `200` or `503`. |
| `GET /` | Optional Token | Responsive dark-mode HTML5 dashboard with interactive charts and PNG selector. |
| `GET /api/guilds` | Optional Token | List tracked guilds ordered by member count. |
| `GET /api/guilds/{guild_id}/overview?days=30` | Optional Token | Aggregated KPI summary, daily series, top channels, top users, 7x24 heatmap, and member flow. |
| `GET /api/guilds/{guild_id}/chart/{chart_type}.png?days=30` | Optional Token | Direct `image/png` chart (`messages`, `channels`, `heatmap`, `members`). |

When `DASHBOARD_AUTH_TOKEN` is configured, pass either `Authorization: Bearer <token>` or `?token=<token>` on `/` and `/api/*`.

---

## Quickstart (Docker Compose + MySQL 8.4)

1. **Copy and configure environment variables:**
   ```bash
   cp .env.example .env
   ```
   Set `DISCORD_TOKEN` (and strong passwords for `MYSQL_PASSWORD` / `MYSQL_ROOT_PASSWORD`).

2. **Start MySQL 8.4 and the analytics bot:**
   ```bash
   docker compose up -d --build
   ```

3. **Open the live dashboard:**
   Visit `http://localhost:8080` (or `http://localhost:8080/?token=YOUR_TOKEN` if `DASHBOARD_AUTH_TOKEN` is set).

---

## Local Development (with `uv`)

```bash
# Install runtime + dev dependencies
uv sync --python 3.12

# Run against MySQL (default) or override DB_BACKEND=sqlite for local testing
cp .env.example .env
uv run server-analytics
```

---

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `DISCORD_TOKEN` | *(required)* | Discord bot token from the Developer Portal. |
| `DB_BACKEND` | `mysql` | Storage backend: `mysql` (production) or `sqlite` (local/dev). |
| `MYSQL_HOST` | `127.0.0.1` | MySQL server hostname (`mysql` inside Docker Compose). |
| `MYSQL_PORT` | `3306` | MySQL server port. |
| `MYSQL_USER` | `analytics` | MySQL username. |
| `MYSQL_PASSWORD` | `analytics` | MySQL password. |
| `MYSQL_DATABASE` | `discord_analytics` | Target MySQL database name. |
| `SQLITE_PATH` | `data/analytics.db` | SQLite file path when `DB_BACKEND=sqlite`. |
| `WEB_HOST` | `0.0.0.0` | Bind host for the `aiohttp` dashboard server. |
| `WEB_PORT` | `8080` | Bind port for the `aiohttp` dashboard server. |
| `PUBLIC_DASHBOARD_URL` | `http://localhost:8080` | URL displayed by `/analytics dashboard`. |
| `DASHBOARD_AUTH_TOKEN` | *(empty)* | Optional secret token protecting `/` and `/api/*`. |
| `GUILD_ID` | *(empty)* | Optional guild ID for instant slash-command syncing during development. |
| `LOG_LEVEL` | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |

> **Discord Gateway Intents:** Enable **Server Members Intent** and **Message Content Intent** in the Discord Developer Portal so the bot can track member joins/leaves and compute in-memory word counts.

---

## Testing & Quality Checks

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
```

---

## License

MIT © 2026 [Ruzen05](LICENSE)
