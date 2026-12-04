"""SQLite analytics store for local development and CI test execution."""

from __future__ import annotations

import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any

import aiosqlite

from server_analytics.db.base import (
    clamp_days,
    compute_window,
    empty_heatmap,
    fill_daily_messages,
    fill_member_flow,
    parse_day,
    parse_dt,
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

_SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_registry (
    guild_id INTEGER PRIMARY KEY,
    guild_name TEXT NOT NULL,
    member_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS message_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    channel_name TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    word_count INTEGER NOT NULL DEFAULT 0,
    attachment_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_guild_created
    ON message_events (guild_id, created_at);
CREATE INDEX IF NOT EXISTS idx_msg_guild_channel_created
    ON message_events (guild_id, channel_id, created_at);
CREATE INDEX IF NOT EXISTS idx_msg_guild_user_created
    ON message_events (guild_id, user_id, created_at);

CREATE TABLE IF NOT EXISTS member_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('join', 'leave')),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_member_guild_created
    ON member_events (guild_id, created_at);

CREATE TABLE IF NOT EXISTS voice_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    joined_at TEXT NOT NULL,
    left_at TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_voice_guild_joined
    ON voice_sessions (guild_id, joined_at);
"""


def _fmt_dt(dt: datetime | None) -> str:
    """Format UTC-naive datetime as fixed-width ISO string for lexicographical comparison."""
    return to_utc_naive(dt).strftime("%Y-%m-%d %H:%M:%S.%f")


class SQLiteAnalyticsStore:
    """Async SQLite implementation of `AnalyticsStore` using `aiosqlite`."""

    def __init__(self, db_path: str | Path = "data/analytics.db") -> None:
        self._db_path = str(db_path)
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("SQLiteAnalyticsStore has not been initialized.")
        return self._conn

    async def initialize(self) -> None:
        if self._conn is not None:
            return
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._db_path)
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.executescript(_SQLITE_SCHEMA)
        await self._conn.commit()
        logger.info("Initialized SQLite analytics store at %s", self._db_path)

    async def close(self) -> None:
        if self._conn is None:
            return
        conn = self._conn
        self._conn = None
        await conn.close()
        logger.info("SQLite analytics store closed.")

    async def health_check(self) -> bool:
        try:
            async with self.conn.execute("SELECT 1") as cur:
                row = await cur.fetchone()
                return bool(row and row[0] == 1)
        except Exception:
            logger.exception("SQLite health check failed.")
            return False

    async def upsert_guild(
        self,
        guild_id: int,
        guild_name: str,
        member_count: int,
        updated_at: datetime | None = None,
    ) -> None:
        await self.conn.execute(
            """
            INSERT INTO guild_registry (guild_id, guild_name, member_count, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                guild_name = excluded.guild_name,
                member_count = excluded.member_count,
                updated_at = excluded.updated_at
            """,
            (guild_id, guild_name[:128], max(0, member_count), _fmt_dt(updated_at)),
        )
        await self.conn.commit()

    async def list_guilds(self) -> list[GuildRecord]:
        rows = await self._fetchall(
            """
            SELECT guild_id, guild_name, member_count, updated_at
            FROM guild_registry
            ORDER BY member_count DESC, guild_name ASC
            """
        )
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
        row = await self._fetchone(
            """
            SELECT guild_id, guild_name, member_count, updated_at
            FROM guild_registry
            WHERE guild_id = ?
            """,
            (guild_id,),
        )
        if row is None:
            return None
        return GuildRecord(
            guild_id=int(row[0]),
            guild_name=str(row[1]),
            member_count=int(row[2]),
            updated_at=parse_dt(row[3]),
        )

    async def record_message_event(self, event: MessageEvent) -> None:
        await self.conn.execute(
            """
            INSERT INTO message_events (
                guild_id, channel_id, channel_name, user_id, username,
                word_count, attachment_count, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.guild_id,
                event.channel_id,
                event.channel_name[:128],
                event.user_id,
                event.username[:64],
                max(0, event.word_count),
                max(0, event.attachment_count),
                _fmt_dt(event.created_at),
            ),
        )
        await self.conn.commit()

    async def record_member_event(self, event: MemberEvent) -> None:
        await self.conn.execute(
            """
            INSERT INTO member_events (guild_id, user_id, event_type, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (event.guild_id, event.user_id, event.event_type, _fmt_dt(event.created_at)),
        )
        await self.conn.commit()

    async def record_voice_session(self, session: VoiceSession) -> None:
        await self.conn.execute(
            """
            INSERT INTO voice_sessions (
                guild_id, channel_id, user_id, joined_at, left_at, duration_seconds
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                session.guild_id,
                session.channel_id,
                session.user_id,
                _fmt_dt(session.joined_at),
                _fmt_dt(session.left_at),
                max(0, session.duration_seconds),
            ),
        )
        await self.conn.commit()

    async def get_daily_messages(
        self,
        guild_id: int,
        days: int = 30,
        *,
        now: datetime | None = None,
    ) -> list[DailyMessagePoint]:
        start_dt, start_date, end_date = compute_window(days, now)
        end_str = _fmt_dt(now)
        start_str = _fmt_dt(start_dt)
        rows = await self._fetchall(
            """
            SELECT
                substr(created_at, 1, 10) AS day,
                COUNT(*) AS message_count,
                COUNT(DISTINCT user_id) AS unique_authors,
                COALESCE(SUM(word_count), 0) AS total_words
            FROM message_events
            WHERE guild_id = ? AND created_at >= ? AND created_at <= ?
            GROUP BY substr(created_at, 1, 10)
            ORDER BY day ASC
            """,
            (guild_id, start_str, end_str),
        )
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
        rows = await self._fetchall(
            """
            SELECT
                channel_id,
                MAX(channel_name) AS channel_name,
                COUNT(*) AS message_count,
                COUNT(DISTINCT user_id) AS unique_authors,
                COALESCE(SUM(word_count), 0) AS total_words
            FROM message_events
            WHERE guild_id = ? AND created_at >= ? AND created_at <= ?
            GROUP BY channel_id
            ORDER BY message_count DESC, channel_id ASC
            LIMIT ?
            """,
            (guild_id, _fmt_dt(start_dt), _fmt_dt(now), max(1, limit)),
        )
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
        rows = await self._fetchall(
            """
            SELECT
                user_id,
                MAX(username) AS username,
                COUNT(*) AS message_count,
                COALESCE(SUM(word_count), 0) AS total_words,
                COALESCE(SUM(attachment_count), 0) AS attachment_count
            FROM message_events
            WHERE guild_id = ? AND created_at >= ? AND created_at <= ?
            GROUP BY user_id
            ORDER BY message_count DESC, total_words DESC, user_id ASC
            LIMIT ?
            """,
            (guild_id, _fmt_dt(start_dt), _fmt_dt(now), max(1, limit)),
        )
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
        rows = await self._fetchall(
            """
            SELECT
                (CAST(strftime('%w', created_at) AS INTEGER) + 6) % 7 AS dow,
                CAST(strftime('%H', created_at) AS INTEGER) AS hr,
                COUNT(*) AS message_count
            FROM message_events
            WHERE guild_id = ? AND created_at >= ? AND created_at <= ?
            GROUP BY dow, hr
            """,
            (guild_id, _fmt_dt(start_dt), _fmt_dt(now)),
        )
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
        rows = await self._fetchall(
            """
            SELECT
                substr(created_at, 1, 10) AS day,
                SUM(CASE WHEN event_type = 'join' THEN 1 ELSE 0 END) AS joins,
                SUM(CASE WHEN event_type = 'leave' THEN 1 ELSE 0 END) AS leaves
            FROM member_events
            WHERE guild_id = ? AND created_at >= ? AND created_at <= ?
            GROUP BY substr(created_at, 1, 10)
            ORDER BY day ASC
            """,
            (guild_id, _fmt_dt(start_dt), _fmt_dt(now)),
        )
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
        start_str = _fmt_dt(start_dt)
        end_str = _fmt_dt(now)

        guild = await self.get_guild(guild_id)
        msg_row = await self._fetchone(
            """
            SELECT
                COUNT(*),
                COUNT(DISTINCT user_id),
                COALESCE(SUM(word_count), 0)
            FROM message_events
            WHERE guild_id = ? AND created_at >= ? AND created_at <= ?
            """,
            (guild_id, start_str, end_str),
        )
        peak_row = await self._fetchone(
            """
            SELECT CAST(strftime('%H', created_at) AS INTEGER) AS hr, COUNT(*) AS cnt
            FROM message_events
            WHERE guild_id = ? AND created_at >= ? AND created_at <= ?
            GROUP BY hr
            ORDER BY cnt DESC, hr ASC
            LIMIT 1
            """,
            (guild_id, start_str, end_str),
        )
        top_channels = await self.get_top_channels(guild_id, valid_days, limit=1, now=now)
        voice_row = await self._fetchone(
            """
            SELECT COALESCE(SUM(duration_seconds), 0)
            FROM voice_sessions
            WHERE guild_id = ? AND joined_at >= ? AND joined_at <= ?
            """,
            (guild_id, start_str, end_str),
        )
        member_row = await self._fetchone(
            """
            SELECT
                COALESCE(SUM(CASE WHEN event_type = 'join' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN event_type = 'leave' THEN 1 ELSE 0 END), 0)
            FROM member_events
            WHERE guild_id = ? AND created_at >= ? AND created_at <= ?
            """,
            (guild_id, start_str, end_str),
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
        summary = await self.get_guild_summary(guild_id, valid_days, now=now)
        daily_messages = await self.get_daily_messages(guild_id, valid_days, now=now)
        top_channels = await self.get_top_channels(
            guild_id, valid_days, limit=channel_limit, now=now
        )
        top_users = await self.get_top_users(guild_id, valid_days, limit=user_limit, now=now)
        hourly_heatmap = await self.get_hourly_heatmap(guild_id, valid_days, now=now)
        member_flow = await self.get_member_flow(guild_id, valid_days, now=now)
        return GuildOverview(
            summary=summary,
            daily_messages=daily_messages,
            top_channels=top_channels,
            top_users=top_users,
            hourly_heatmap=hourly_heatmap,
            member_flow=member_flow,
        )

    async def _fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
        async with self.conn.execute(sql, params) as cur:
            row = await cur.fetchone()
            return tuple(row) if row is not None else None

    async def _fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        async with self.conn.execute(sql, params) as cur:
            rows = await cur.fetchall()
            return [tuple(r) for r in rows]
