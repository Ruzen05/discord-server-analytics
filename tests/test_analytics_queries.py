"""End-to-end aggregation query tests using SQLiteAnalyticsStore."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from server_analytics.db.sqlite_store import SQLiteAnalyticsStore
from server_analytics.models import MessageEvent
from tests.conftest import FIXED_NOW, TEST_GUILD_ID


async def test_guild_registry_and_health(seeded_store: SQLiteAnalyticsStore) -> None:
    assert await seeded_store.health_check() is True

    guilds = await seeded_store.list_guilds()
    assert len(guilds) == 1
    assert guilds[0].guild_id == TEST_GUILD_ID
    assert guilds[0].guild_name == "Test Community"
    assert guilds[0].member_count == 120

    # Upsert updates existing guild metadata
    await seeded_store.upsert_guild(TEST_GUILD_ID, "Renamed Guild", 125, updated_at=FIXED_NOW)
    updated = await seeded_store.get_guild(TEST_GUILD_ID)
    assert updated is not None
    assert updated.guild_name == "Renamed Guild"
    assert updated.member_count == 125


async def test_daily_messages_fills_zero_gaps(seeded_store: SQLiteAnalyticsStore) -> None:
    series = await seeded_store.get_daily_messages(TEST_GUILD_ID, days=7, now=FIXED_NOW)
    assert len(series) == 7
    assert series[0].day.isoformat() == "2026-06-09"
    assert series[-1].day.isoformat() == "2026-06-15"

    by_day = {pt.day.isoformat(): pt for pt in series}
    assert by_day["2026-06-15"].message_count == 2
    assert by_day["2026-06-15"].unique_authors == 2
    assert by_day["2026-06-14"].message_count == 2
    assert by_day["2026-06-13"].message_count == 0
    assert by_day["2026-06-12"].message_count == 2


async def test_top_channels_and_top_users(seeded_store: SQLiteAnalyticsStore) -> None:
    channels = await seeded_store.get_top_channels(TEST_GUILD_ID, days=7, now=FIXED_NOW)
    assert [c.channel_name for c in channels] == ["general", "python-help", "showcase"]
    assert channels[0].message_count == 4
    assert channels[0].unique_authors == 2

    users = await seeded_store.get_top_users(TEST_GUILD_ID, days=7, now=FIXED_NOW)
    assert users[0].username == "Alice"
    assert users[0].message_count == 3
    assert users[0].total_words == 35
    assert users[1].username == "Bob"
    assert users[1].message_count == 2
    assert users[1].attachment_count == 2
    assert users[2].username == "Charlie"
    assert users[2].message_count == 1


async def test_hourly_heatmap_weekday_and_hour(seeded_store: SQLiteAnalyticsStore) -> None:
    matrix = await seeded_store.get_hourly_heatmap(TEST_GUILD_ID, days=7, now=FIXED_NOW)
    assert len(matrix) == 7
    assert all(len(row) == 24 for row in matrix)
    # Monday (0) 14:00 UTC -> 2 messages
    assert matrix[0][14] == 2
    # Sunday (6) 09:00 UTC -> 2 messages
    assert matrix[6][9] == 2
    # Friday (4) 20:00 UTC -> 2 messages
    assert matrix[4][20] == 2


async def test_member_flow_and_summary_metrics(seeded_store: SQLiteAnalyticsStore) -> None:
    flow = await seeded_store.get_member_flow(TEST_GUILD_ID, days=7, now=FIXED_NOW)
    assert len(flow) == 7
    by_day = {pt.day.isoformat(): pt for pt in flow}
    assert by_day["2026-06-12"].joins == 1
    assert by_day["2026-06-14"].joins == 1
    assert by_day["2026-06-15"].leaves == 1
    assert by_day["2026-06-15"].net == -1

    summary = await seeded_store.get_guild_summary(TEST_GUILD_ID, days=7, now=FIXED_NOW)
    assert summary.total_messages == 6
    assert summary.unique_authors == 3
    assert summary.total_words == 76
    assert summary.top_channel_name == "general"
    assert summary.top_channel_messages == 4
    assert summary.voice_seconds == 7200
    assert summary.voice_hours == 2.0
    assert summary.joins == 2
    assert summary.leaves == 1
    assert summary.net_members == 1
    assert summary.peak_hour_utc in (9, 14, 20)


async def test_window_excludes_old_events_and_validates_days(
    sqlite_store: SQLiteAnalyticsStore,
) -> None:
    old_ts = FIXED_NOW - timedelta(days=20)
    recent_ts = FIXED_NOW - timedelta(hours=2)
    await sqlite_store.upsert_guild(TEST_GUILD_ID, "Window Guild", 10, updated_at=FIXED_NOW)
    await sqlite_store.record_message_event(
        MessageEvent(TEST_GUILD_ID, 1, "general", 5, "OldUser", 5, 0, old_ts)
    )
    await sqlite_store.record_message_event(
        MessageEvent(TEST_GUILD_ID, 1, "general", 6, "NewUser", 10, 0, recent_ts)
    )

    summary = await sqlite_store.get_guild_summary(TEST_GUILD_ID, days=7, now=FIXED_NOW)
    assert summary.total_messages == 1
    assert summary.unique_authors == 1

    with pytest.raises(ValueError):
        await sqlite_store.get_guild_summary(TEST_GUILD_ID, days=0, now=FIXED_NOW)

    with pytest.raises(ValueError):
        await sqlite_store.get_guild_summary(TEST_GUILD_ID, days=400, now=datetime.now(UTC))
