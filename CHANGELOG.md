# Changelog

All notable changes to this project will be documented in this file.

## [1.0.0] - 2026-12-04

### Added
- Initial release of `discord-server-analytics` (`server_analytics` package).
- `MySQLAnalyticsStore` (`aiomysql`) with MySQL 8 DDL migration (`001_initial_mysql.sql`) and automatic startup migration runner.
- `SQLiteAnalyticsStore` (`aiosqlite`) implementing the `AnalyticsStore` protocol for local development and CI tests.
- Privacy-respecting event tracking for messages (metadata & counts only), member joins/leaves, voice session durations, and guild registry metadata.
- Headless dark-theme Matplotlib chart renderers (`messages`, `channels`, `heatmap`, `members`) outputting PNG bytes in `io.BytesIO`.
- Embedded `aiohttp.web` dashboard with dark-mode HTML5 UI, Chart.js graphs, PNG chart selector, REST API endpoints, `/health` probe, and optional `DASHBOARD_AUTH_TOKEN` authentication.
- `/analytics` slash command group (`summary`, `chart`, `top-users`, `dashboard`).
- `Dockerfile`, `docker-compose.yml` (MySQL 8.4 + bot), and GitHub Actions CI workflow.
