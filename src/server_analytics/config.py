"""Typed runtime configuration loaded from environment variables and .env files."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

DbBackend = Literal["mysql", "sqlite"]


@dataclass(frozen=True, slots=True)
class BotConfig:
    """Validated runtime configuration for the Discord analytics bot."""

    discord_token: str
    db_backend: DbBackend = "mysql"
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = "analytics"
    mysql_password: str = "analytics"
    mysql_database: str = "discord_analytics"
    mysql_pool_minsize: int = 1
    mysql_pool_maxsize: int = 10
    sqlite_path: str = "data/analytics.db"
    web_host: str = "0.0.0.0"
    web_port: int = 8080
    public_dashboard_url: str = "http://localhost:8080"
    dashboard_auth_token: str | None = None
    guild_id: int | None = None
    log_level: str = "INFO"

    @classmethod
    def from_env(
        cls,
        env_file: str | Path | None = None,
        *,
        require_token: bool = True,
    ) -> BotConfig:
        """Load configuration from `.env` (if present) and process environment variables."""
        if env_file is not None:
            load_dotenv(dotenv_path=env_file, override=False)
        else:
            load_dotenv(override=False)

        discord_token = os.getenv("DISCORD_TOKEN", "").strip()
        if require_token and not discord_token:
            raise ValueError("DISCORD_TOKEN environment variable is required.")

        raw_backend = os.getenv("DB_BACKEND", "mysql").strip().lower()
        if raw_backend not in ("mysql", "sqlite"):
            raise ValueError(
                f"Unsupported DB_BACKEND {raw_backend!r}; expected 'mysql' or 'sqlite'."
            )
        db_backend: DbBackend = raw_backend  # type: ignore[assignment]

        mysql_port = _parse_int(
            os.getenv("MYSQL_PORT", "3306"), "MYSQL_PORT", minimum=1, maximum=65535
        )
        mysql_pool_minsize = _parse_int(
            os.getenv("MYSQL_POOL_MINSIZE", "1"), "MYSQL_POOL_MINSIZE", minimum=1, maximum=100
        )
        mysql_pool_maxsize = _parse_int(
            os.getenv("MYSQL_POOL_MAXSIZE", "10"),
            "MYSQL_POOL_MAXSIZE",
            minimum=mysql_pool_minsize,
            maximum=200,
        )
        web_port = _parse_int(os.getenv("WEB_PORT", "8080"), "WEB_PORT", minimum=1, maximum=65535)

        raw_guild_id = os.getenv("GUILD_ID", "").strip()
        guild_id = _parse_int(raw_guild_id, "GUILD_ID", minimum=1) if raw_guild_id else None

        raw_auth_token = os.getenv("DASHBOARD_AUTH_TOKEN", "").strip()
        dashboard_auth_token = raw_auth_token or None

        public_url = os.getenv("PUBLIC_DASHBOARD_URL", "").strip()
        if not public_url:
            public_url = f"http://localhost:{web_port}"

        return cls(
            discord_token=discord_token,
            db_backend=db_backend,
            mysql_host=os.getenv("MYSQL_HOST", "127.0.0.1").strip() or "127.0.0.1",
            mysql_port=mysql_port,
            mysql_user=os.getenv("MYSQL_USER", "analytics").strip() or "analytics",
            mysql_password=os.getenv("MYSQL_PASSWORD", "analytics"),
            mysql_database=os.getenv("MYSQL_DATABASE", "discord_analytics").strip()
            or "discord_analytics",
            mysql_pool_minsize=mysql_pool_minsize,
            mysql_pool_maxsize=mysql_pool_maxsize,
            sqlite_path=os.getenv("SQLITE_PATH", "data/analytics.db").strip()
            or "data/analytics.db",
            web_host=os.getenv("WEB_HOST", "0.0.0.0").strip() or "0.0.0.0",
            web_port=web_port,
            public_dashboard_url=public_url.rstrip("/"),
            dashboard_auth_token=dashboard_auth_token,
            guild_id=guild_id,
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
        )


def _parse_int(
    raw: str,
    name: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}.") from exc
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}, got {value}.")
    return value
