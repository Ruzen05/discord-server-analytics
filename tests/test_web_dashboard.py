"""Integration tests for the embedded aiohttp WebDashboard."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from server_analytics.config import BotConfig
from server_analytics.db.sqlite_store import SQLiteAnalyticsStore
from server_analytics.models import MemberEvent, MessageEvent, VoiceSession
from server_analytics.services.web_dashboard import WebDashboard
from tests.conftest import TEST_GUILD_ID

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
async def live_store(sqlite_store: SQLiteAnalyticsStore) -> SQLiteAnalyticsStore:
    now = datetime.now(UTC)
    await sqlite_store.upsert_guild(TEST_GUILD_ID, "Test Community", 120, updated_at=now)
    for idx in range(6):
        await sqlite_store.record_message_event(
            MessageEvent(
                guild_id=TEST_GUILD_ID,
                channel_id=10 + (idx % 2),
                channel_name="general" if idx % 2 == 0 else "python-help",
                user_id=1001 + (idx % 3),
                username=["Alice", "Bob", "Charlie"][idx % 3],
                word_count=10,
                attachment_count=idx % 2,
                created_at=now - timedelta(hours=idx * 6),
            )
        )
    await sqlite_store.record_member_event(
        MemberEvent(TEST_GUILD_ID, 2001, "join", now - timedelta(days=1))
    )
    await sqlite_store.record_voice_session(
        VoiceSession(
            TEST_GUILD_ID, 900, 1001, now - timedelta(hours=2), now - timedelta(hours=1), 3600
        )
    )
    return sqlite_store


async def test_web_dashboard_routes_and_png_charts(
    aiohttp_client,
    live_store: SQLiteAnalyticsStore,
    sample_config: BotConfig,
) -> None:
    dashboard = WebDashboard(live_store, sample_config)
    client = await aiohttp_client(dashboard.app)

    resp = await client.get("/health")
    assert resp.status == 200
    health = await resp.json()
    assert health == {"status": "ok", "db_backend": "sqlite", "db_healthy": True}

    resp = await client.get("/")
    assert resp.status == 200
    html = await resp.text()
    assert "Discord Server Analytics" in html

    resp = await client.get("/api/guilds")
    assert resp.status == 200
    guilds_data = await resp.json()
    assert len(guilds_data["guilds"]) == 1
    assert guilds_data["guilds"][0]["guild_id"] == str(TEST_GUILD_ID)

    resp = await client.get(f"/api/guilds/{TEST_GUILD_ID}/overview?days=30")
    assert resp.status == 200
    overview = await resp.json()
    assert overview["summary"]["guild_name"] == "Test Community"
    assert overview["summary"]["total_messages"] == 6
    assert len(overview["daily_messages"]) == 30
    assert len(overview["hourly_heatmap"]) == 7

    for chart_type in ("messages", "channels", "heatmap", "members"):
        resp = await client.get(f"/api/guilds/{TEST_GUILD_ID}/chart/{chart_type}.png?days=30")
        assert resp.status == 200
        assert resp.content_type == "image/png"
        body = await resp.read()
        assert body.startswith(PNG_MAGIC)


async def test_web_dashboard_error_responses(
    aiohttp_client,
    seeded_store: SQLiteAnalyticsStore,
    sample_config: BotConfig,
) -> None:
    dashboard = WebDashboard(seeded_store, sample_config)
    client = await aiohttp_client(dashboard.app)

    assert (await client.get("/api/guilds/not-a-number/overview")).status == 400
    assert (await client.get(f"/api/guilds/{TEST_GUILD_ID}/overview?days=999")).status == 400
    assert (await client.get("/api/guilds/999999999/overview")).status == 404
    assert (await client.get(f"/api/guilds/{TEST_GUILD_ID}/chart/unknown.png")).status == 400


async def test_web_dashboard_auth_token_protection(
    aiohttp_client,
    seeded_store: SQLiteAnalyticsStore,
    sample_config: BotConfig,
) -> None:
    authed_config = replace(sample_config, dashboard_auth_token="super-secret-token")
    dashboard = WebDashboard(seeded_store, authed_config)
    client = await aiohttp_client(dashboard.app)

    # /health stays open for container orchestration probes
    assert (await client.get("/health")).status == 200

    # UI and API require token
    assert (await client.get("/")).status == 401
    assert (await client.get("/api/guilds")).status == 401
    assert (await client.get(f"/api/guilds/{TEST_GUILD_ID}/overview")).status == 401

    # Bearer header works
    resp = await client.get(
        "/api/guilds",
        headers={"Authorization": "Bearer super-secret-token"},
    )
    assert resp.status == 200

    # Query param ?token= works
    resp = await client.get("/?token=super-secret-token")
    assert resp.status == 200

    resp = await client.get(
        f"/api/guilds/{TEST_GUILD_ID}/chart/messages.png?token=super-secret-token"
    )
    assert resp.status == 200
    assert (await resp.read()).startswith(PNG_MAGIC)
