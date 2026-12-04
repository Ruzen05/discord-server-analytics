"""AnalyticsStore protocol and shared date/aggregation utilities."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Protocol, runtime_checkable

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


@runtime_checkable
class AnalyticsStore(Protocol):
    """Persistence and aggregation contract implemented by MySQL and SQLite stores."""

    async def initialize(self) -> None:
        """Open connection pool/handles and apply pending schema migrations."""
        ...

    async def close(self) -> None:
        """Gracefully close database connections."""
        ...

    async def health_check(self) -> bool:
        """Return True when the backing database is reachable."""
        ...

    async def upsert_guild(
        self,
        guild_id: int,
        guild_name: str,
        member_count: int,
        updated_at: datetime | None = None,
    ) -> None:
        """Insert or update guild metadata."""
        ...

    async def list_guilds(self) -> list[GuildRecord]:
        """Return all tracked guilds ordered by member count descending."""
        ...

    async def get_guild(self, guild_id: int) -> GuildRecord | None:
        """Fetch a single guild record by ID, or None if not tracked."""
        ...

    async def record_message_event(self, event: MessageEvent) -> None:
        """Persist a privacy-preserving message metadata event."""
        ...

    async def record_member_event(self, event: MemberEvent) -> None:
        """Persist a member join or leave event."""
        ...

    async def record_voice_session(self, session: VoiceSession) -> None:
        """Persist a completed voice channel session."""
        ...

    async def get_daily_messages(
        self,
        guild_id: int,
        days: int = 30,
        *,
        now: datetime | None = None,
    ) -> list[DailyMessagePoint]:
        """Return contiguous daily message counts and unique authors for the window."""
        ...

    async def get_top_channels(
        self,
        guild_id: int,
        days: int = 30,
        limit: int = 10,
        *,
        now: datetime | None = None,
    ) -> list[ChannelActivity]:
        """Return top active channels ordered by message count descending."""
        ...

    async def get_top_users(
        self,
        guild_id: int,
        days: int = 30,
        limit: int = 10,
        *,
        now: datetime | None = None,
    ) -> list[UserActivity]:
        """Return top active users ordered by message count descending."""
        ...

    async def get_hourly_heatmap(
        self,
        guild_id: int,
        days: int = 30,
        *,
        now: datetime | None = None,
    ) -> list[list[int]]:
        """Return a 7x24 matrix (Mon=0..Sun=6 x UTC hour 0..23) of message counts."""
        ...

    async def get_member_flow(
        self,
        guild_id: int,
        days: int = 30,
        *,
        now: datetime | None = None,
    ) -> list[DailyMemberFlow]:
        """Return contiguous daily member join/leave counts for the window."""
        ...

    async def get_guild_summary(
        self,
        guild_id: int,
        days: int = 30,
        *,
        now: datetime | None = None,
    ) -> GuildSummary:
        """Return KPI summary metrics for a guild over the lookback window."""
        ...

    async def get_guild_overview(
        self,
        guild_id: int,
        days: int = 30,
        *,
        channel_limit: int = 10,
        user_limit: int = 10,
        now: datetime | None = None,
    ) -> GuildOverview:
        """Return combined summary, series, top lists, and heatmap for the dashboard."""
        ...


def clamp_days(days: int) -> int:
    """Validate and bound lookback window to [1, 365]."""
    if days < 1 or days > 365:
        raise ValueError(f"days must be between 1 and 365, got {days}.")
    return days


def to_utc_naive(dt: datetime | None) -> datetime:
    """Normalize a datetime to UTC-naive (matching MySQL DATETIME(6) storage)."""
    if dt is None:
        return datetime.now(UTC).replace(tzinfo=None)
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def to_utc_aware(dt: datetime) -> datetime:
    """Ensure a datetime carries UTC tzinfo for serialization."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def compute_window(days: int, now: datetime | None = None) -> tuple[datetime, date, date]:
    """Return `(start_dt_inclusive, start_date, end_date)` in UTC for a lookback window."""
    valid_days = clamp_days(days)
    end_dt = to_utc_naive(now)
    end_date = end_dt.date()
    start_date = end_date - timedelta(days=valid_days - 1)
    start_dt = datetime.combine(start_date, datetime.min.time())
    return start_dt, start_date, end_date


def fill_daily_messages(
    rows_by_date: dict[date, tuple[int, int, int]],
    start_date: date,
    end_date: date,
) -> list[DailyMessagePoint]:
    """Expand sparse `(msg_count, unique_authors, total_words)` map into contiguous daily points."""
    series: list[DailyMessagePoint] = []
    cursor = start_date
    while cursor <= end_date:
        msg_count, unique_authors, total_words = rows_by_date.get(cursor, (0, 0, 0))
        series.append(
            DailyMessagePoint(
                day=cursor,
                message_count=int(msg_count),
                unique_authors=int(unique_authors),
                total_words=int(total_words),
            )
        )
        cursor += timedelta(days=1)
    return series


def fill_member_flow(
    rows_by_date: dict[date, tuple[int, int]],
    start_date: date,
    end_date: date,
) -> list[DailyMemberFlow]:
    """Expand sparse `(joins, leaves)` map into contiguous daily flow points."""
    series: list[DailyMemberFlow] = []
    cursor = start_date
    while cursor <= end_date:
        joins, leaves = rows_by_date.get(cursor, (0, 0))
        series.append(DailyMemberFlow(day=cursor, joins=int(joins), leaves=int(leaves)))
        cursor += timedelta(days=1)
    return series


def empty_heatmap() -> list[list[int]]:
    """Return a zeroed 7 (Mon..Sun) x 24 (00..23 UTC) matrix."""
    return [[0 for _ in range(24)] for _ in range(7)]


def parse_day(value: date | datetime | str) -> date:
    """Coerce SQL driver date representations into a Python `date`."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def parse_dt(value: datetime | str) -> datetime:
    """Coerce SQL driver datetime representations into a UTC-aware `datetime`."""
    if isinstance(value, datetime):
        return to_utc_aware(value)
    return to_utc_aware(datetime.fromisoformat(str(value)))


def split_sql_statements(sql_script: str) -> list[str]:
    """Split a `.sql` migration file into executable statements, stripping `--` comments."""
    cleaned_lines = [line for line in sql_script.splitlines() if not line.lstrip().startswith("--")]
    cleaned = "\n".join(cleaned_lines)
    return [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]
