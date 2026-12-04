"""Tests for MySQLAnalyticsStore pool lifecycle, SQL migrations, and queries."""

from __future__ import annotations

from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from server_analytics.config import BotConfig
from server_analytics.db import create_store
from server_analytics.db.mysql_store import MySQLAnalyticsStore
from server_analytics.models import MemberEvent, MessageEvent, VoiceSession


class _FakeCursor:
    def __init__(self, fetchone_values=None, fetchall_values=None) -> None:
        self.executed: list[tuple[str, tuple]] = []
        self._fetchone_values = list(fetchone_values or [])
        self._fetchall_values = list(fetchall_values or [])

    async def execute(self, sql: str, params=()) -> None:
        self.executed.append((sql, tuple(params) if params else ()))

    async def fetchone(self):
        if self._fetchone_values:
            return self._fetchone_values.pop(0)
        return None

    async def fetchall(self):
        if self._fetchall_values:
            return self._fetchall_values.pop(0)
        return []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeAcquire:
    def __init__(self, conn) -> None:
        self._conn = conn

    async def __aenter__(self):
        return self._conn

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _make_mock_pool(cursor: _FakeCursor):
    conn = MagicMock()
    conn.cursor.return_value = cursor
    pool = MagicMock()
    pool.acquire.return_value = _FakeAcquire(conn)
    pool.close = MagicMock()
    pool.wait_closed = AsyncMock()
    return pool


def test_bot_config_defaults_to_mysql(monkeypatch) -> None:
    monkeypatch.setenv("DISCORD_TOKEN", "abc-token")
    monkeypatch.delenv("DB_BACKEND", raising=False)
    cfg = BotConfig.from_env(env_file=None, require_token=True)
    assert cfg.db_backend == "mysql"
    assert cfg.mysql_port == 3306
    assert cfg.web_port == 8080
    store = create_store(cfg)
    assert isinstance(store, MySQLAnalyticsStore)


async def test_mysql_initialize_runs_migrations_and_closes(tmp_path) -> None:
    mig_dir = tmp_path / "migrations"
    mig_dir.mkdir()
    (mig_dir / "001_init.sql").write_text(
        "-- comment\nCREATE TABLE t1 (id INT);\nCREATE TABLE t2 (id INT);\n",
        encoding="utf-8",
    )
    (mig_dir / "002_already.sql").write_text(
        "CREATE TABLE t3 (id INT);\n",
        encoding="utf-8",
    )

    cursor = _FakeCursor(fetchall_values=[[("002_already",)]])
    pool = _make_mock_pool(cursor)

    store = MySQLAnalyticsStore(
        host="db.local",
        port=3306,
        user="analytics",
        password="secret",
        database="discord_analytics",
        minsize=2,
        maxsize=8,
        migrations_dir=mig_dir,
    )

    with patch(
        "server_analytics.db.mysql_store.aiomysql.create_pool", new=AsyncMock(return_value=pool)
    ) as mock_create_pool:
        await store.initialize()

    mock_create_pool.assert_awaited_once_with(
        host="db.local",
        port=3306,
        user="analytics",
        password="secret",
        db="discord_analytics",
        minsize=2,
        maxsize=8,
        charset="utf8mb4",
        autocommit=True,
    )

    executed_sql = [sql for sql, _ in cursor.executed]
    assert any("CREATE TABLE IF NOT EXISTS schema_migrations" in s for s in executed_sql)
    assert any("CREATE TABLE t1 (id INT)" in s for s in executed_sql)
    assert any("CREATE TABLE t2 (id INT)" in s for s in executed_sql)
    assert not any("CREATE TABLE t3 (id INT)" in s for s in executed_sql)
    assert any(
        "INSERT INTO schema_migrations" in sql and params[0] == "001_init"
        for sql, params in cursor.executed
    )

    await store.close()
    pool.close.assert_called_once()
    pool.wait_closed.assert_awaited_once()


async def test_mysql_parameterized_inserts_and_health_check() -> None:
    cursor = _FakeCursor(fetchone_values=[(1,)])
    pool = _make_mock_pool(cursor)

    store = MySQLAnalyticsStore(
        host="127.0.0.1",
        port=3306,
        user="analytics",
        password="pw",
        database="discord_analytics",
    )
    store._pool = pool

    assert await store.health_check() is True

    now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    await store.upsert_guild(999, "My Guild", 42, updated_at=now)
    await store.record_message_event(MessageEvent(999, 10, "general", 55, "Alice", 7, 1, now))
    await store.record_member_event(MemberEvent(999, 55, "join", now))
    await store.record_voice_session(VoiceSession(999, 77, 55, now, now, 120))

    queries = [sql for sql, _ in cursor.executed]
    assert any("INSERT INTO guild_registry" in q and "%s" in q for q in queries)
    assert any("INSERT INTO message_events" in q and "%s" in q for q in queries)
    assert any("INSERT INTO member_events" in q and "%s" in q for q in queries)
    assert any("INSERT INTO voice_sessions" in q and "%s" in q for q in queries)


async def test_mysql_overview_rollup_queries() -> None:
    now = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)
    guild_updated = datetime(2026, 6, 15, 13, 0, 0)

    class _RoutedCursor:
        def __init__(self) -> None:
            self.queries: list[tuple[str, tuple]] = []
            self._last_sql = ""

        async def execute(self, sql: str, params=()) -> None:
            self._last_sql = sql
            self.queries.append((sql, tuple(params) if params else ()))

        async def fetchone(self):
            sql = self._last_sql
            if "FROM guild_registry" in sql:
                return (999, "MySQL Guild", 250, guild_updated)
            if "COUNT(*) AS total_messages" in sql:
                return (15, 4, 180)
            if "HOUR(created_at) AS hr" in sql:
                return (14, 6)
            if "FROM voice_sessions" in sql:
                return (7200,)
            if "FROM member_events" in sql:
                return (5, 2)
            return None

        async def fetchall(self):
            sql = self._last_sql
            if "GROUP BY channel_id" in sql:
                return [(10, "general", 10, 3, 120), (20, "dev", 5, 2, 60)]
            if "FROM message_events" in sql and "GROUP BY DATE(created_at)" in sql:
                return [(date(2026, 6, 14), 5, 2, 60), (date(2026, 6, 15), 10, 4, 120)]
            if "GROUP BY user_id" in sql:
                return [(101, "Alice", 9, 110, 2), (102, "Bob", 6, 70, 0)]
            if "WEEKDAY(created_at)" in sql:
                return [(0, 14, 6), (6, 9, 4)]
            if "FROM member_events" in sql and "GROUP BY DATE(created_at)" in sql:
                return [(date(2026, 6, 14), 3, 1), (date(2026, 6, 15), 2, 1)]
            return []

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    cursor = _RoutedCursor()
    pool = _make_mock_pool(cursor)

    store = MySQLAnalyticsStore(
        host="127.0.0.1",
        port=3306,
        user="analytics",
        password="pw",
        database="discord_analytics",
    )
    store._pool = pool

    overview = await store.get_guild_overview(999, days=7, now=now)
    assert overview.summary.guild_name == "MySQL Guild"
    assert overview.summary.total_messages == 15
    assert overview.summary.unique_authors == 4
    assert overview.summary.peak_hour_utc == 14
    assert overview.summary.top_channel_name == "general"
    assert overview.summary.voice_hours == 2.0
    assert overview.summary.net_members == 3
    assert len(overview.daily_messages) == 7
    assert overview.daily_messages[-1].message_count == 10
    assert overview.hourly_heatmap[0][14] == 6
    assert overview.hourly_heatmap[6][9] == 4
    assert len(overview.member_flow) == 7
    assert overview.top_users[0].username == "Alice"
    assert len(cursor.queries) == 11
