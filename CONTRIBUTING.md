# Contributing to discord-server-analytics

Thank you for your interest in contributing!

## Development Setup

1. Ensure Python 3.11+ and [`uv`](https://docs.astral.sh/uv/) are installed.
2. Sync dependencies:
   ```bash
   uv sync --python 3.12
   ```
3. Run code quality checks and tests before opening a pull request:
   ```bash
   uv run ruff check .
   uv run ruff format --check .
   uv run pytest -v
   ```

## Guidelines

- Keep analytics privacy-first: never persist raw message contents, attachments, or DM data.
- Maintain parity between `MySQLAnalyticsStore` and `SQLiteAnalyticsStore` for all `AnalyticsStore` protocol methods.
- Add unit or integration tests for new queries, chart renderers, slash commands, or dashboard endpoints.
- Follow `ruff` formatting and lint rules configured in `pyproject.toml`.
