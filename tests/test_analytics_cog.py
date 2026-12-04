"""Tests for AnalyticsCog event listeners, slash commands, and bot lifecycle."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from server_analytics.bot import ServerAnalyticsBot
from server_analytics.cogs.analytics import AnalyticsCog
from server_analytics.config import BotConfig
from server_analytics.db.sqlite_store import SQLiteAnalyticsStore
from server_analytics.services.web_dashboard import WebDashboard
from tests.conftest import TEST_GUILD_ID


def _make_interaction(guild_id: int = TEST_GUILD_ID, guild_name: str = "Mock Guild") -> MagicMock:
    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild_id = guild_id
    interaction.guild = SimpleNamespace(id=guild_id, name=guild_name, member_count=42, members=[])
    interaction.response = MagicMock()
    interaction.response.defer = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()
    return interaction


async def test_cog_listeners_privacy_and_voice_sessions(
    sqlite_store: SQLiteAnalyticsStore,
    sample_config: BotConfig,
) -> None:
    bot = MagicMock()
    cog = AnalyticsCog(bot, sqlite_store, sample_config)

    guild = SimpleNamespace(id=TEST_GUILD_ID, name="Privacy Guild", member_count=50, members=[])
    channel = SimpleNamespace(id=101, name="general")

    # Bot message should be ignored
    bot_msg = SimpleNamespace(
        author=SimpleNamespace(id=1, name="Bot", display_name="Bot", bot=True),
        guild=guild,
        channel=channel,
        content="ignored bot text",
        attachments=[],
        created_at=datetime(2026, 6, 15, 10, 0, tzinfo=UTC),
    )
    await cog.on_message(bot_msg)

    # Human message records metadata only (word_count=4, attachment_count=2)
    human_msg = SimpleNamespace(
        author=SimpleNamespace(id=202, name="alice", display_name="Alice", bot=False),
        guild=guild,
        channel=channel,
        content="hello secret message world",
        attachments=["a.png", "b.txt"],
        created_at=datetime(2026, 6, 15, 10, 0, tzinfo=UTC),
    )
    await cog.on_message(human_msg)

    users = await sqlite_store.get_top_users(
        TEST_GUILD_ID, days=7, now=datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    )
    assert len(users) == 1
    assert users[0].user_id == 202
    assert users[0].message_count == 1
    assert users[0].total_words == 4
    assert users[0].attachment_count == 2

    # Member join & remove
    member = SimpleNamespace(id=303, bot=False, guild=guild)
    await cog.on_member_join(member)
    await cog.on_member_remove(member)

    flow = await sqlite_store.get_member_flow(TEST_GUILD_ID, days=1)
    assert flow[-1].joins == 1
    assert flow[-1].leaves == 1

    # Voice session join -> leave
    vc1 = SimpleNamespace(id=501)
    await cog.on_voice_state_update(
        member,
        SimpleNamespace(channel=None),
        SimpleNamespace(channel=vc1),
    )
    assert (TEST_GUILD_ID, 303) in cog._active_voice
    # Backdate join timestamp to test positive duration
    cog._active_voice[(TEST_GUILD_ID, 303)] = (501, datetime.now(UTC) - timedelta(seconds=120))
    await cog.on_voice_state_update(
        member,
        SimpleNamespace(channel=vc1),
        SimpleNamespace(channel=None),
    )
    assert (TEST_GUILD_ID, 303) not in cog._active_voice
    summary = await sqlite_store.get_guild_summary(TEST_GUILD_ID, days=7)
    assert summary.voice_seconds >= 120


async def test_cog_slash_commands_summary_chart_top_users_dashboard(
    seeded_store: SQLiteAnalyticsStore,
    sample_config: BotConfig,
) -> None:
    bot = MagicMock()
    dashboard = WebDashboard(seeded_store, sample_config)
    cog = AnalyticsCog(bot, seeded_store, sample_config, dashboard)

    # /analytics summary
    interaction = _make_interaction()
    await cog.summary.callback(cog, interaction, days=30)
    interaction.response.defer.assert_awaited_once_with(thinking=True)
    embed = interaction.followup.send.call_args.kwargs["embed"]
    assert "Server Analytics Summary" in embed.title
    assert any(f.name == "Total Messages" for f in embed.fields)

    # /analytics chart heatmap
    chart_interaction = _make_interaction()
    await cog.chart.callback(cog, chart_interaction, chart_type="heatmap", days=30)
    chart_kwargs = chart_interaction.followup.send.call_args.kwargs
    assert isinstance(chart_kwargs["file"], discord.File)
    assert chart_kwargs["file"].filename == "heatmap_30d.png"
    assert chart_kwargs["embed"].image.url == "attachment://heatmap_30d.png"

    # /analytics top-users
    users_interaction = _make_interaction()
    await cog.top_users.callback(cog, users_interaction, days=30)
    users_embed = users_interaction.followup.send.call_args.kwargs["embed"]
    assert "Top Contributors" in users_embed.title

    # /analytics dashboard
    dash_interaction = _make_interaction()
    await cog.dashboard_cmd.callback(cog, dash_interaction)
    dash_kwargs = dash_interaction.followup.send.call_args.kwargs
    assert dash_kwargs["ephemeral"] is True
    assert sample_config.public_dashboard_url in dash_kwargs["embed"].description


async def test_bot_setup_hook_and_clean_close(
    sqlite_store: SQLiteAnalyticsStore,
    sample_config: BotConfig,
) -> None:
    from dataclasses import replace

    # Use port 0 so OS assigns an ephemeral port during test
    cfg = replace(sample_config, web_port=0)
    bot = ServerAnalyticsBot(cfg, store=sqlite_store)
    bot.tree.copy_global_to = MagicMock()
    bot.tree.sync = AsyncMock(return_value=[])

    await bot.setup_hook()
    assert bot.dashboard.is_running is True
    assert bot.get_cog("AnalyticsCog") is not None
    bot.tree.sync.assert_awaited_once()

    await bot.close()
    assert bot.dashboard.is_running is False
