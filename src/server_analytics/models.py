"""Typed domain models for analytics events and aggregated query results."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Literal

MemberEventType = Literal["join", "leave"]


@dataclass(frozen=True, slots=True)
class GuildRecord:
    """Metadata for a tracked Discord guild."""

    guild_id: int
    guild_name: str
    member_count: int
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "guild_id": str(self.guild_id),
            "guild_name": self.guild_name,
            "member_count": self.member_count,
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class MessageEvent:
    """Privacy-preserving metadata for a single Discord message."""

    guild_id: int
    channel_id: int
    channel_name: str
    user_id: int
    username: str
    word_count: int
    attachment_count: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class MemberEvent:
    """Member join or leave event."""

    guild_id: int
    user_id: int
    event_type: MemberEventType
    created_at: datetime


@dataclass(frozen=True, slots=True)
class VoiceSession:
    """Completed voice channel session."""

    guild_id: int
    channel_id: int
    user_id: int
    joined_at: datetime
    left_at: datetime
    duration_seconds: int


@dataclass(frozen=True, slots=True)
class DailyMessagePoint:
    """Daily aggregated message count and unique author count."""

    day: date
    message_count: int
    unique_authors: int
    total_words: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.day.isoformat(),
            "message_count": self.message_count,
            "unique_authors": self.unique_authors,
            "total_words": self.total_words,
        }


@dataclass(frozen=True, slots=True)
class ChannelActivity:
    """Aggregated activity for a single channel."""

    channel_id: int
    channel_name: str
    message_count: int
    unique_authors: int
    total_words: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel_id": str(self.channel_id),
            "channel_name": self.channel_name,
            "message_count": self.message_count,
            "unique_authors": self.unique_authors,
            "total_words": self.total_words,
        }


@dataclass(frozen=True, slots=True)
class UserActivity:
    """Aggregated activity for a single guild member."""

    user_id: int
    username: str
    message_count: int
    total_words: int
    attachment_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": str(self.user_id),
            "username": self.username,
            "message_count": self.message_count,
            "total_words": self.total_words,
            "attachment_count": self.attachment_count,
        }


@dataclass(frozen=True, slots=True)
class DailyMemberFlow:
    """Daily member joins, leaves, and net change."""

    day: date
    joins: int
    leaves: int

    @property
    def net(self) -> int:
        return self.joins - self.leaves

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.day.isoformat(),
            "joins": self.joins,
            "leaves": self.leaves,
            "net": self.net,
        }


@dataclass(frozen=True, slots=True)
class GuildSummary:
    """High-level KPI summary for a guild over a lookback window."""

    guild_id: int
    guild_name: str
    days: int
    member_count: int
    total_messages: int
    unique_authors: int
    total_words: int
    peak_hour_utc: int | None
    top_channel_name: str | None
    top_channel_messages: int
    voice_seconds: int
    joins: int
    leaves: int

    @property
    def voice_hours(self) -> float:
        return round(self.voice_seconds / 3600.0, 2)

    @property
    def net_members(self) -> int:
        return self.joins - self.leaves

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["guild_id"] = str(self.guild_id)
        data["voice_hours"] = self.voice_hours
        data["net_members"] = self.net_members
        return data


@dataclass(frozen=True, slots=True)
class GuildOverview:
    """Complete analytics payload consumed by the web dashboard and API."""

    summary: GuildSummary
    daily_messages: list[DailyMessagePoint]
    top_channels: list[ChannelActivity]
    top_users: list[UserActivity]
    hourly_heatmap: list[list[int]]  # 7 rows (Mon=0..Sun=6) x 24 cols (UTC hour 0..23)
    member_flow: list[DailyMemberFlow]

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary.to_dict(),
            "daily_messages": [point.to_dict() for point in self.daily_messages],
            "top_channels": [channel.to_dict() for channel in self.top_channels],
            "top_users": [user.to_dict() for user in self.top_users],
            "hourly_heatmap": self.hourly_heatmap,
            "member_flow": [flow.to_dict() for flow in self.member_flow],
        }
