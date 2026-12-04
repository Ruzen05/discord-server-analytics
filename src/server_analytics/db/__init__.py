"""Database store factory and exports."""

from __future__ import annotations

from server_analytics.config import BotConfig
from server_analytics.db.base import AnalyticsStore
from server_analytics.db.mysql_store import MySQLAnalyticsStore
from server_analytics.db.sqlite_store import SQLiteAnalyticsStore


def create_store(config: BotConfig) -> AnalyticsStore:
    """Instantiate the configured `AnalyticsStore` backend."""
    if config.db_backend == "mysql":
        return MySQLAnalyticsStore(
            host=config.mysql_host,
            port=config.mysql_port,
            user=config.mysql_user,
            password=config.mysql_password,
            database=config.mysql_database,
            minsize=config.mysql_pool_minsize,
            maxsize=config.mysql_pool_maxsize,
        )
    if config.db_backend == "sqlite":
        return SQLiteAnalyticsStore(config.sqlite_path)
    raise ValueError(f"Unsupported DB backend: {config.db_backend!r}")


__all__ = [
    "AnalyticsStore",
    "MySQLAnalyticsStore",
    "SQLiteAnalyticsStore",
    "create_store",
]
