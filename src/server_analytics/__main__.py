"""CLI entrypoint (`server-analytics`) for running the Discord analytics bot."""

from __future__ import annotations

import asyncio
import logging
import sys

from server_analytics.bot import ServerAnalyticsBot
from server_analytics.config import BotConfig


def configure_logging(level: str) -> None:
    """Configure structured root logging."""
    numeric = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


async def _run_bot(config: BotConfig) -> None:
    bot = ServerAnalyticsBot(config)
    async with bot:
        await bot.start(config.discord_token)


def main() -> int:
    """Load configuration and run the Discord analytics bot until interrupted."""
    try:
        config = BotConfig.from_env(require_token=True)
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    configure_logging(config.log_level)
    try:
        asyncio.run(_run_bot(config))
    except KeyboardInterrupt:
        logging.getLogger(__name__).info("Shutdown requested via KeyboardInterrupt.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
