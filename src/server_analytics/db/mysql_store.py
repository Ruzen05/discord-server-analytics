"""MySQL 8 analytics store backed by an aiomysql connection pool."""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any

import aiomysql

from server_analytics.db.base import (
    clamp_days,
    compute_window,
    empty_heatmap,
    fill_daily_messages,
    fill_member_flow,
    parse_day,
    parse_dt,
    split_sql_statements,
    to_utc_naive,
)
from server_analytics.models import (
    ChannelActivity,
    DailyMemberFlow,
    DailyMessagePoint,
    GuildOverview,
    GuildRecord,
    GuildSummary,
    MemberEvent,
    MessageEvent,
    UserActivity,
    VoiceSession,
)

logger = logging.getLogger(__name__)

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


class MySQLAnalyticsStore:
    """Async MySQL 8 implementation of `AnalyticsStore` using `aiomysql`."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        database: str,
        minsize: int = 1,
        maxsize: int = 10,
        migrations_dir: Path | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._database = database
        self._minsize = minsize
        self._maxsize = maxsize
        self._migrations_dir = migrations_dir or DEFAULT_MIGRATIONS_DIR
        self._pool: aiomysql.Pool | None = None

    @property
    def pool(self) -> aiomysql.Pool:
        if self._pool is None:
            raise RuntimeError("MySQLAnalyticsStore has not been initialized.")
        return self._pool

    async def initialize(self) -> None:
        """Create the aiomysql pool and execute pending SQL migrations."""
        if self._pool is not None:
            return

        logger.info(
            "Connecting to MySQL %s:%s/%s (pool %d..%d)",
            self._host,
            self._port,
            self._database,
            self._minsize,
            self._maxsize,
        )
        self._pool = await aiomysql.create_pool(
            host=self._host,
            port=self._port,
            user=self._user,
            password=self._password,
            db=self._database,
            minsize=self._minsize,
            maxsize=self._maxsize,
            charset="utf8mb4",
            autocommit=True,
        )
        await self.run_migrations()

    async def close(self) -> None:
        """Close the aiomysql pool cleanly."""
        if self._pool is None:
            return
        pool = self._pool
        self._pool = None
        pool.close()
        await pool.wait_closed()
        logger.info("MySQL connection pool closed.")

    async def run_migrations(self) -> list[str]:
        """Apply any unapplied `.sql` migration scripts in lexicographical order."""
        migration_files = sorted(self._migrations_dir.glob("*.sql"))
        if not migration_files:
            return []

        applied_now: list[str] = []
        async with self.pool.acquire() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version VARCHAR(64) NOT NULL,
                    applied_at DATETIME(6) NOT NULL,
                    PRIMARY KEY (version)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
                """
            )
            await cur.execute("SELECT version FROM schema_migrations")
            existing = {row[0] for row in await cur.fetchall()}

            for path in migration_files:
                version = path.stem
                if version in existing:
                    continue
                sql_script = path.read_text(encoding="utf-8")
                for statement in split_sql_statements(sql_script):
                    await cur.execute(statement)
                await cur.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (%s, %s)",
                    (version, to_utc_naive(None)),
                )
                applied_now.append(version)
                logger.info("Applied MySQL migration: %s", version)

        return applied_now

    async def health_check(self) -> bool:
        """Verify MySQL connectivity with a lightweight `SELECT 1`."""
        try:
            async with self.pool.acquire() as conn, conn.cursor() as cur:
                await cur.execute("SELECT 1")
                row = await cur.fetchone()
                return bool(row and row[0] == 1)
        except Exception:
            logger.exception("MySQL health check failed.")
            return False

    async def upsert_guild(
        self,
        guild_id: int,
        guild_name: str,
        member_count: int,
        updated_at: datetime | None = None,
    ) -> None:
        sql = """
            INSERT INTO guild_registry (guild_id, guild_name, member_count, updated_at)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                guild_name = VALUES(guild_name),
                member_count = VALUES(member_count),
                updated_at = VALUES(updated_at)
        """
        params = (
            guild_id,
            guild_name[:128],
            max(0, member_count),
            to_utc_naive(updated_at),
        )
        await self._execute(sql, params)

    async def list_guilds(self) -> list[GuildRecord]:
        sql = """
            SELECT guild_id, guild_name, member_count, updated_at
            FROM guild_registry
            ORDER BY member_count DESC, guild_name ASC
        """
        rows = await self._fetchall(sql)
        return [
            GuildRecord(
                guild_id=int(row[0]),
                guild_name=str(row[1]),
                member_count=int(row[2]),
                updated_at=parse_dt(row[3]),
            )
            for row in rows
        ]

    async def get_guild(self, guild_id: int) -> GuildRecord | None:
        sql = """
            SELECT guild_id, guild_name, member_count, updated_at
            FROM guild_registry
            WHERE guild_id = %s
        """
        row = await self._fetchone(sql, (guild_id,))
        if row is None:
            return None
        return GuildRecord(
            guild_id=int(row[0]),
            guild_name=str(row[1]),
            member_count=int(row[2]),
            updated_at=parse_dt(row[3]),
        )

    async def record_message_event(self, event: MessageEvent) -> None:
        sql = """
            INSERT INTO message_events (
                guild_id, channel_id, channel_name, user_id, username,
                word_count, attachment_count, created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """
        params = (
            event.guild_id,
            event.channel_id,
            event.channel_name[:128],
            event.user_id,
            event.username[:64],
            max(0, event.word_count),
            max(0, event.attachment_count),
            to_utc_naive(event.created_at),
        )
        await self._execute(sql, params)

    async def record_member_event(self, event: MemberEvent) -> None:
        sql = """
            INSERT INTO member_events (guild_id, user_id, event_type, created_at)
            VALUES (%s, %s, %s, %s)
        """
        params = (
            event.guild_id,
            event.user_id,
            event.event_type,
            to_utc_naive(event.created_at),
        )
        await self._execute(sql, params)

    async def record_voice_session(self, session: VoiceSession) -> None:
        sql = """
            INSERT INTO voice_sessions (
                guild_id, channel_id, user_id, joined_at, left_at, duration_seconds
            )
            VALUES (%s, %s, %s, %s, %s, %s)
        """
        params = (
            session.guild_id,
            session.channel_id,
            session.user_id,
            to_utc_naive(session.joined_at),
            to_utc_naive(session.left_at),
            max(0, session.duration_seconds),
        )
        await self._execute(sql, params)

    async def get_daily_messages(
        self,
        guild_id: int,
        days: int = 30,
        *,
        now: datetime | None = None,
    ) -> list[DailyMessagePoint]:
        start_dt, start_date, end_date = compute_window(days, now)
        end_dt = to_utc_naive(now)
        sql = """
            SELECT
                DATE(created_at) AS day,
                COUNT(*) AS message_count,
                COUNT(DISTINCT user_id) AS unique_authors,
                COALESCE(SUM(word_count), 0) AS total_words
            FROM message_events
            WHERE guild_id = %s AND created_at >= %s AND created_at <= %s
            GROUP BY DATE(created_at)
            ORDER BY day ASC
        """
        rows = await self._fetchall(sql, (guild_id, start_dt, end_dt))
        by_date: dict[date, tuple[int, int, int]] = {
            parse_day(row[0]): (int(row[1]), int(row[2]), int(row[3])) for row in rows
        }
        return fill_daily_messages(by_date, start_date, end_date)

    async def get_top_channels(
        self,
        guild_id: int,
        days: int = 30,
        limit: int = 10,
        *,
        now: datetime | None = None,
    ) -> list[ChannelActivity]:
        start_dt, _, _ = compute_window(days, now)
        end_dt = to_utc_naive(now)
        sql = """
            SELECT
                channel_id,
                MAX(channel_name) AS channel_name,
                COUNT(*) AS message_count,
                COUNT(DISTINCT user_id) AS unique_authors,
                COALESCE(SUM(word_count), 0) AS total_words
            FROM message_events
            WHERE guild_id = %s AND created_at >= %s AND created_at <= %s
            GROUP BY channel_id
            ORDER BY message_count DESC, channel_id ASC
            LIMIT %s
        """
        rows = await self._fetchall(sql, (guild_id, start_dt, end_dt, max(1, limit)))
        return [
            ChannelActivity(
                channel_id=int(row[0]),
                channel_name=str(row[1]),
                message_count=int(row[2]),
                unique_authors=int(row[3]),
                total_words=int(row[4]),
            )
            for row in rows
        ]

    async def get_top_users(
        self,
        guild_id: int,
        days: int = 30,
        limit: int = 10,
        *,
        now: datetime | None = None,
    ) -> list[UserActivity]:
        start_dt, _, _ = compute_window(days, now)
        end_dt = to_utc_naive(now)
        sql = """
            SELECT
                user_id,
                MAX(username) AS username,
                COUNT(*) AS message_count,
                COALESCE(SUM(word_count), 0) AS total_words,
                COALESCE(SUM(attachment_count), 0) AS attachment_count
            FROM message_events
            WHERE guild_id = %s AND created_at >= %s AND created_at <= %s
            GROUP BY user_id
            ORDER BY message_count DESC, total_words DESC, user_id ASC
            LIMIT %s
        """
        rows = await self._fetchall(sql, (guild_id, start_dt, end_dt, max(1, limit)))
        return [
            UserActivity(
                user_id=int(row[0]),
                username=str(row[1]),
                message_count=int(row[2]),
                total_words=int(row[3]),
                attachment_count=int(row[4]),
            )
            for row in rows
        ]

    async def get_hourly_heatmap(
        self,
        guild_id: int,
        days: int = 30,
        *,
        now: datetime | None = None,
    ) -> list[list[int]]:
        start_dt, _, _ = compute_window(days, now)
        end_dt = to_utc_naive(now)
        sql = """
            SELECT
                WEEKDAY(created_at) AS dow,
                HOUR(created_at) AS hr,
                COUNT(*) AS message_count
            FROM message_events
            WHERE guild_id = %s AND created_at >= %s AND created_at <= %s
            GROUP BY WEEKDAY(created_at), HOUR(created_at)
        """
        rows = await self._fetchall(sql, (guild_id, start_dt, end_dt))
        matrix = empty_heatmap()
        for row in rows:
            dow = int(row[0])
            hr = int(row[1])
            if 0 <= dow < 7 and 0 <= hr < 24:
                matrix[dow][hr] = int(row[2])
        return matrix

    async def get_member_flow(
        self,
        guild_id: int,
        days: int = 30,
        *,
        now: datetime | None = None,
    ) -> list[DailyMemberFlow]:
        start_dt, start_date, end_date = compute_window(days, now)
        end_dt = to_utc_naive(now)
        sql = """
            SELECT
                DATE(created_at) AS day,
                SUM(CASE WHEN event_type = 'join' THEN 1 ELSE 0 END) AS joins,
                SUM(CASE WHEN event_type = 'leave' THEN 1 ELSE 0 END) AS leaves
            FROM member_events
            WHERE guild_id = %s AND created_at >= %s AND created_at <= %s
            GROUP BY DATE(created_at)
            ORDER BY day ASC
        """
        rows = await self._fetchall(sql, (guild_id, start_dt, end_dt))
        by_date: dict[date, tuple[int, int]] = {
            parse_day(row[0]): (int(row[1] or 0), int(row[2] or 0)) for row in rows
        }
        return fill_member_flow(by_date, start_date, end_date)

    async def get_guild_summary(
        self,
        guild_id: int,
        days: int = 30,
        *,
        now: datetime | None = None,
    ) -> GuildSummary:
        valid_days = clamp_days(days)
        start_dt, _, _ = compute_window(valid_days, now)
        end_dt = to_utc_naive(now)

        guild_coro = self.get_guild(guild_id)
        msg_stats_coro = self._fetchone(
            """
            SELECT
                COUNT(*) AS total_messages,
                COUNT(DISTINCT user_id) AS unique_authors,
                COALESCE(SUM(word_count), 0) AS total_words
            FROM message_events
            WHERE guild_id = %s AND created_at >= %s AND created_at <= %s
            """,
            (guild_id, start_dt, end_dt),
        )
        peak_hour_coro = self._fetchone(
            """
            SELECT HOUR(created_at) AS hr, COUNT(*) AS cnt
            FROM message_events
            WHERE guild_id = %s AND created_at >= %s AND created_at <= %s
            GROUP BY HOUR(created_at)
            ORDER BY cnt DESC, hr ASC
            LIMIT 1
            """,
            (guild_id, start_dt, end_dt),
        )
        top_channel_coro = self.get_top_channels(guild_id, valid_days, limit=1, now=now)
        voice_coro = self._fetchone(
            """
            SELECT COALESCE(SUM(duration_seconds), 0)
            FROM voice_sessions
            WHERE guild_id = %s AND joined_at >= %s AND joined_at <= %s
            """,
            (guild_id, start_dt, end_dt),
        )
        member_coro = self._fetchone(
            """
            SELECT
                COALESCE(SUM(CASE WHEN event_type = 'join' THEN 1 ELSE 0 END), 0) AS joins,
                COALESCE(SUM(CASE WHEN event_type = 'leave' THEN 1 ELSE 0 END), 0) AS leaves
            FROM member_events
            WHERE guild_id = %s AND created_at >= %s AND created_at <= %s
            """,
            (guild_id, start_dt, end_dt),
        )

        guild, msg_row, peak_row, top_channels, voice_row, member_row = await asyncio.gather(
            guild_coro,
            msg_stats_coro,
            peak_hour_coro,
            top_channel_coro,
            voice_coro,
            member_coro,
        )

        total_messages = int(msg_row[0]) if msg_row else 0
        unique_authors = int(msg_row[1]) if msg_row else 0
        total_words = int(msg_row[2]) if msg_row else 0
        peak_hour_utc = int(peak_row[0]) if peak_row else None
        top_channel = top_channels[0] if top_channels else None
        voice_seconds = int(voice_row[0]) if voice_row and voice_row[0] is not None else 0
        joins = int(member_row[0]) if member_row and member_row[0] is not None else 0
        leaves = int(member_row[1]) if member_row and member_row[1] is not None else 0

        return GuildSummary(
            guild_id=guild_id,
            guild_name=guild.guild_name if guild else f"Guild {guild_id}",
            days=valid_days,
            member_count=guild.member_count if guild else 0,
            total_messages=total_messages,
            unique_authors=unique_authors,
            total_words=total_words,
            peak_hour_utc=peak_hour_utc,
            top_channel_name=top_channel.channel_name if top_channel else None,
            top_channel_messages=top_channel.message_count if top_channel else 0,
            voice_seconds=voice_seconds,
            joins=joins,
            leaves=leaves,
        )

    async def get_guild_overview(
        self,
        guild_id: int,
        days: int = 30,
        *,
        channel_limit: int = 10,
        user_limit: int = 10,
        now: datetime | None = None,
    ) -> GuildOverview:
        valid_days = clamp_days(days)
        (
            summary,
            daily_messages,
            top_channels,
            top_users,
            hourly_heatmap,
            member_flow,
        ) = await asyncio.gather(
            self.get_guild_summary(guild_id, valid_days, now=now),
            self.get_daily_messages(guild_id, valid_days, now=now),
            self.get_top_channels(guild_id, valid_days, limit=channel_limit, now=now),
            self.get_top_users(guild_id, valid_days, limit=user_limit, now=now),
            self.get_hourly_heatmap(guild_id, valid_days, now=now),
            self.get_member_flow(guild_id, valid_days, now=now),
        )
        return GuildOverview(
            summary=summary,
            daily_messages=daily_messages,
            top_channels=top_channels,
            top_users=top_users,
            hourly_heatmap=hourly_heatmap,
            member_flow=member_flow,
        )

    async def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        async with self.pool.acquire() as conn, conn.cursor() as cur:
            await cur.execute(sql, params)

    async def _fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
        async with self.pool.acquire() as conn, conn.cursor() as cur:
            await cur.execute(sql, params)
            return await cur.fetchone()

    async def _fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        async with self.pool.acquire() as conn, conn.cursor() as cur:
            await cur.execute(sql, params)
            rows = await cur.fetchall()
            return list(rows)
