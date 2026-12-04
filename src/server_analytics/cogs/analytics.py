"""Discord event listeners and `/analytics` slash command group."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from server_analytics.config import BotConfig
from server_analytics.db.base import AnalyticsStore
from server_analytics.models import MemberEvent, MessageEvent, VoiceSession
from server_analytics.services.charts import render_chart_by_type

if TYPE_CHECKING:
    from server_analytics.services.web_dashboard import WebDashboard

logger = logging.getLogger(__name__)

BLURPLE = discord.Color.from_rgb(88, 101, 242)

_CHART_CHOICES = [
    app_commands.Choice(name="Daily Messages & Authors", value="messages"),
    app_commands.Choice(name="Top Channels", value="channels"),
    app_commands.Choice(name="Hourly Activity Heatmap (7x24 UTC)", value="heatmap"),
    app_commands.Choice(name="Member Joins & Leaves", value="members"),
]


class AnalyticsCog(commands.Cog):
    """Collects privacy-respecting server events and exposes `/analytics` commands."""

    analytics_group = app_commands.Group(
        name="analytics",
        description="Inspect server activity metrics, charts, and web dashboard.",
        guild_only=True,
    )

    def __init__(
        self,
        bot: commands.Bot,
        store: AnalyticsStore,
        config: BotConfig,
        dashboard: WebDashboard | None = None,
    ) -> None:
        self.bot = bot
        self.store = store
        self.config = config
        self.dashboard = dashboard
        # Maps (guild_id, user_id) -> (channel_id, joined_at_utc)
        self._active_voice: dict[tuple[int, int], tuple[int, datetime]] = {}

    async def cog_unload(self) -> None:
        await self.flush_active_voice_sessions()

    async def flush_active_voice_sessions(self, *, now: datetime | None = None) -> int:
        """Persist any in-progress voice sessions on graceful shutdown."""
        if not self._active_voice:
            return 0
        ended_at = now or datetime.now(UTC)
        sessions = list(self._active_voice.items())
        self._active_voice.clear()
        flushed = 0
        for (guild_id, user_id), (channel_id, joined_at) in sessions:
            duration = max(0, int((ended_at - joined_at).total_seconds()))
            await self.store.record_voice_session(
                VoiceSession(
                    guild_id=guild_id,
                    channel_id=channel_id,
                    user_id=user_id,
                    joined_at=joined_at,
                    left_at=ended_at,
                    duration_seconds=duration,
                )
            )
            flushed += 1
        return flushed

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        for guild in self.bot.guilds:
            await self.store.upsert_guild(
                guild.id,
                guild.name,
                guild.member_count or len(guild.members),
            )
        logger.info("Synced %d guild(s) on ready.", len(self.bot.guilds))

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self.store.upsert_guild(
            guild.id,
            guild.name,
            guild.member_count or len(guild.members),
        )
        logger.info("Registered joined guild %s (%d)", guild.name, guild.id)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        content = message.content or ""
        word_count = len(content.split())
        channel_name = getattr(message.channel, "name", None) or f"channel-{message.channel.id}"
        username = getattr(message.author, "display_name", None) or message.author.name

        created_at = message.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)

        await self.store.record_message_event(
            MessageEvent(
                guild_id=message.guild.id,
                channel_id=message.channel.id,
                channel_name=channel_name,
                user_id=message.author.id,
                username=username,
                word_count=word_count,
                attachment_count=len(message.attachments),
                created_at=created_at,
            )
        )

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        now = datetime.now(UTC)
        await self.store.record_member_event(
            MemberEvent(
                guild_id=member.guild.id,
                user_id=member.id,
                event_type="join",
                created_at=now,
            )
        )
        await self.store.upsert_guild(
            member.guild.id,
            member.guild.name,
            member.guild.member_count or len(member.guild.members),
            updated_at=now,
        )

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if member.bot:
            return
        now = datetime.now(UTC)
        await self.store.record_member_event(
            MemberEvent(
                guild_id=member.guild.id,
                user_id=member.id,
                event_type="leave",
                created_at=now,
            )
        )
        await self.store.upsert_guild(
            member.guild.id,
            member.guild.name,
            member.guild.member_count or len(member.guild.members),
            updated_at=now,
        )

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return

        now = datetime.now(UTC)
        key = (member.guild.id, member.id)
        before_ch = before.channel
        after_ch = after.channel

        if before_ch is not None and (after_ch is None or after_ch.id != before_ch.id):
            started = self._active_voice.pop(key, None)
            if started is not None:
                ch_id, joined_at = started
                duration = max(0, int((now - joined_at).total_seconds()))
                await self.store.record_voice_session(
                    VoiceSession(
                        guild_id=member.guild.id,
                        channel_id=ch_id,
                        user_id=member.id,
                        joined_at=joined_at,
                        left_at=now,
                        duration_seconds=duration,
                    )
                )

        if after_ch is not None and (before_ch is None or after_ch.id != before_ch.id):
            self._active_voice[key] = (after_ch.id, now)

    @analytics_group.command(name="summary", description="Show server KPI summary.")
    @app_commands.describe(days="Lookback window in days (1-90, default 30).")
    async def summary(
        self,
        interaction: discord.Interaction,
        days: app_commands.Range[int, 1, 90] = 30,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "This command can only be used inside a server.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        guild_name = (
            interaction.guild.name if interaction.guild else f"Guild {interaction.guild_id}"
        )
        member_count = (
            (interaction.guild.member_count or len(interaction.guild.members))
            if interaction.guild
            else 0
        )
        await self.store.upsert_guild(interaction.guild_id, guild_name, member_count)

        data = await self.store.get_guild_summary(interaction.guild_id, days=days)
        peak_str = f"{data.peak_hour_utc:02d}:00 UTC" if data.peak_hour_utc is not None else "N/A"
        top_ch_str = (
            f"#{data.top_channel_name} ({data.top_channel_messages:,})"
            if data.top_channel_name
            else "N/A"
        )
        net_sign = "+" if data.net_members > 0 else ""

        embed = discord.Embed(
            title=f"Server Analytics Summary — {data.guild_name}",
            description=f"Privacy-first activity metrics for the last **{data.days} days** (UTC).",
            color=BLURPLE,
            timestamp=datetime.now(UTC),
        )
        embed.add_field(name="Total Messages", value=f"{data.total_messages:,}", inline=True)
        embed.add_field(name="Unique Authors", value=f"{data.unique_authors:,}", inline=True)
        embed.add_field(name="Peak UTC Hour", value=peak_str, inline=True)
        embed.add_field(name="Top Channel", value=top_ch_str, inline=True)
        embed.add_field(name="Voice Hours", value=f"{data.voice_hours:.1f}h", inline=True)
        embed.add_field(
            name="Net Member Change",
            value=f"{net_sign}{data.net_members} (+{data.joins} / -{data.leaves})",
            inline=True,
        )
        embed.set_footer(
            text=f"Words logged: {data.total_words:,} • Members: {data.member_count:,}"
        )

        await interaction.followup.send(embed=embed)

    @analytics_group.command(name="chart", description="Render an analytics PNG chart.")
    @app_commands.describe(
        chart_type="Chart to generate.",
        days="Lookback window in days (1-90, default 30).",
    )
    @app_commands.choices(chart_type=_CHART_CHOICES)
    async def chart(
        self,
        interaction: discord.Interaction,
        chart_type: str,
        days: app_commands.Range[int, 1, 90] = 30,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "This command can only be used inside a server.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        if interaction.guild is not None:
            await self.store.upsert_guild(
                interaction.guild.id,
                interaction.guild.name,
                interaction.guild.member_count or len(interaction.guild.members),
            )

        overview = await self.store.get_guild_overview(interaction.guild_id, days=days)
        png_buffer = render_chart_by_type(chart_type, overview)
        filename = f"{chart_type}_{days}d.png"
        file = discord.File(fp=png_buffer, filename=filename)

        embed = discord.Embed(
            title=f"{overview.summary.guild_name} — {chart_type.title()} Chart",
            description=f"Last **{days} days** (UTC)",
            color=BLURPLE,
            timestamp=datetime.now(UTC),
        )
        embed.set_image(url=f"attachment://{filename}")
        await interaction.followup.send(embed=embed, file=file)

    @analytics_group.command(name="top-users", description="Show most active members.")
    @app_commands.describe(days="Lookback window in days (1-90, default 30).")
    async def top_users(
        self,
        interaction: discord.Interaction,
        days: app_commands.Range[int, 1, 90] = 30,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "This command can only be used inside a server.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        users = await self.store.get_top_users(interaction.guild_id, days=days, limit=10)
        guild_name = (
            interaction.guild.name if interaction.guild else f"Guild {interaction.guild_id}"
        )

        embed = discord.Embed(
            title=f"Top Contributors — {guild_name}",
            description=f"Most active members over the last **{days} days** (UTC).",
            color=BLURPLE,
            timestamp=datetime.now(UTC),
        )
        if not users:
            embed.description = f"No message activity recorded in the last {days} days."
        else:
            lines = [
                f"**{idx}. {user.username}** — `{user.message_count:,}` msgs "
                f"(`{user.total_words:,}` words)"
                for idx, user in enumerate(users, start=1)
            ]
            embed.add_field(name="Leaderboard", value="\n".join(lines), inline=False)

        await interaction.followup.send(embed=embed)

    @analytics_group.command(name="dashboard", description="Get the live web dashboard link.")
    async def dashboard_cmd(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        db_ok = await self.store.health_check()
        web_status = (
            "Running" if (self.dashboard is not None and self.dashboard.is_running) else "Stopped"
        )
        auth_note = (
            "Bearer / query token required"
            if self.config.dashboard_auth_token
            else "Open (no auth token set)"
        )

        embed = discord.Embed(
            title="Analytics Web Dashboard",
            description=f"Dashboard URL: {self.config.public_dashboard_url}",
            color=BLURPLE,
        )
        embed.add_field(name="Web Server", value=web_status, inline=True)
        embed.add_field(
            name="Database",
            value=f"{self.config.db_backend.upper()} ({'Healthy' if db_ok else 'Unavailable'})",
            inline=True,
        )
        embed.add_field(name="Access Control", value=auth_note, inline=True)
        await interaction.followup.send(embed=embed, ephemeral=True)
