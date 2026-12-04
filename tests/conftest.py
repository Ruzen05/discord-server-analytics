"""Shared pytest fixtures for discord-server-analytics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from server_analytics.config import BotConfig
from server_analytics.db.sqlite_store import SQLiteAnalyticsStore
from server_analytics.models import MemberEvent, MessageEvent, VoiceSession

FIXED_NOW = datetime(2026, 6, 15, 14, 30, 0, tzinfo=UTC)
TEST_GUILD_ID = 111222333444555666


@pytest.fixture
def sample_config(tmp_path) -> BotConfig:
    return BotConfig(
        discord_token="test-discord-token",
        db_backend="sqlite",
        sqlite_path=str(tmp_path / "analytics.db"),
        web_host="127.0.0.1",
        web_port=8080,
        public_dashboard_url="http://localhost:8080",
        dashboard_auth_token=None,
        guild_id=TEST_GUILD_ID,
        log_level="INFO",
    )


@pytest.fixture
async def sqlite_store() -> SQLiteAnalyticsStore:
    store = SQLiteAnalyticsStore(":memory:")
    await store.initialize()
    try:
        yield store
    finally:
        await store.close()


@pytest.fixture
async def seeded_store(sqlite_store: SQLiteAnalyticsStore) -> SQLiteAnalyticsStore:
    """Populate an in-memory SQLite store with deterministic multi-day guild data."""
    await sqlite_store.upsert_guild(
        TEST_GUILD_ID,
        "Test Community",
        member_count=120,
        updated_at=FIXED_NOW,
    )

    # Monday 2026-06-15 14:00 UTC (weekday=0, hour=14)
    day_0 = FIXED_NOW - timedelta(hours=0, minutes=15)
    # Sunday 2026-06-14 09:00 UTC (weekday=6, hour=9)
    day_1 = datetime(2026, 6, 14, 9, 10, 0, tzinfo=UTC)
    # Friday 2026-06-12 20:00 UTC (weekday=4, hour=20)
    day_3 = datetime(2026, 6, 12, 20, 5, 0, tzinfo=UTC)

    events = [
        MessageEvent(TEST_GUILD_ID, 10, "general", 1001, "Alice", 12, 0, day_0),
        MessageEvent(TEST_GUILD_ID, 10, "general", 1002, "Bob", 6, 1, day_0),
        MessageEvent(TEST_GUILD_ID, 10, "general", 1001, "Alice", 8, 0, day_1),
        MessageEvent(TEST_GUILD_ID, 20, "python-help", 1003, "Charlie", 25, 2, day_1),
        MessageEvent(TEST_GUILD_ID, 10, "general", 1001, "Alice", 15, 0, day_3),
        MessageEvent(TEST_GUILD_ID, 30, "showcase", 1002, "Bob", 10, 1, day_3),
    ]
    for ev in events:
        await sqlite_store.record_message_event(ev)

    await sqlite_store.record_member_event(MemberEvent(TEST_GUILD_ID, 2001, "join", day_3))
    await sqlite_store.record_member_event(MemberEvent(TEST_GUILD_ID, 2002, "join", day_1))
    await sqlite_store.record_member_event(MemberEvent(TEST_GUILD_ID, 2003, "leave", day_0))

    await sqlite_store.record_voice_session(
        VoiceSession(
            guild_id=TEST_GUILD_ID,
            channel_id=900,
            user_id=1001,
            joined_at=day_1,
            left_at=day_1 + timedelta(minutes=90),
            duration_seconds=5400,
        )
    )
    await sqlite_store.record_voice_session(
        VoiceSession(
            guild_id=TEST_GUILD_ID,
            channel_id=900,
            user_id=1002,
            joined_at=day_0 - timedelta(minutes=30),
            left_at=day_0,
            duration_seconds=1800,
        )
    )

    return sqlite_store
