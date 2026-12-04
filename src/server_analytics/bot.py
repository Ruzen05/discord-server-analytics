"""Main Discord bot class managing database lifecycle, cogs, and web dashboard."""

from __future__ import annotations

import logging

import discord
from discord.ext import commands

from server_analytics.cogs.analytics import AnalyticsCog
from server_analytics.config import BotConfig
from server_analytics.db import AnalyticsStore, create_store
from server_analytics.services.web_dashboard import WebDashboard

logger = logging.getLogger(__name__)


def build_intents() -> discord.Intents:
    """Create the Discord gateway intents required for server analytics."""
    intents = discord.Intents.default()
    intents.guilds = True
    intents.members = True
    intents.messages = True
    intents.message_content = True
    intents.voice_states = True
    return intents


class ServerAnalyticsBot(commands.Bot):
    """Discord bot coordinating event persistence, slash commands, and web dashboard."""

    def __init__(
        self,
        config: BotConfig,
        *,
        store: AnalyticsStore | None = None,
        dashboard: WebDashboard | None = None,
    ) -> None:
        super().__init__(command_prefix="!", intents=build_intents())
        self.config = config
        self.store: AnalyticsStore = store or create_store(config)
        self.dashboard: WebDashboard = dashboard or WebDashboard(self.store, config)

    async def setup_hook(self) -> None:
        """Initialize DB pool/migrations, load cogs, start web server, and sync commands."""
        await self.store.initialize()
        await self.add_cog(AnalyticsCog(self, self.store, self.config, self.dashboard))
        await self.dashboard.start()

        if self.config.guild_id is not None:
            guild = discord.Object(id=self.config.guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            logger.info(
                "Synced %d slash command(s) to guild %d.", len(synced), self.config.guild_id
            )
        else:
            synced = await self.tree.sync()
            logger.info("Synced %d global slash command(s).", len(synced))

    async def close(self) -> None:
        """Flush active voice sessions and shut down web dashboard and database pool."""
        cog = self.get_cog("AnalyticsCog")
        if isinstance(cog, AnalyticsCog):
            try:
                await cog.flush_active_voice_sessions()
            except Exception:
                logger.exception("Error flushing active voice sessions on shutdown.")

        try:
            await self.dashboard.stop()
        except Exception:
            logger.exception("Error stopping web dashboard.")

        try:
            await super().close()
        finally:
            await self.store.close()
