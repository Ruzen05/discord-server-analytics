"""Headless Matplotlib dark-theme chart renderers producing in-memory PNG bytes."""

from __future__ import annotations

import io
from typing import Literal

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
from matplotlib.colors import LinearSegmentedColormap

from server_analytics.models import (
    ChannelActivity,
    DailyMemberFlow,
    DailyMessagePoint,
    GuildOverview,
)

ChartType = Literal["messages", "channels", "heatmap", "members"]
CHART_TYPES: tuple[ChartType, ...] = ("messages", "channels", "heatmap", "members")

# Discord-inspired dark palette
BG_OUTER = "#1E1F22"
BG_PANEL = "#2B2D31"
GRID_COLOR = "#3F4147"
TEXT_PRIMARY = "#F2F3F5"
TEXT_MUTED = "#B5BAC1"
ACCENT_BLURPLE = "#5865F2"
ACCENT_CYAN = "#00A8FC"
ACCENT_GREEN = "#57F287"
ACCENT_RED = "#ED4245"
ACCENT_GOLD = "#FEE75C"

_DAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_HEATMAP_CMAP = LinearSegmentedColormap.from_list(
    "discord_heat",
    ["#232428", "#2B3A67", "#4752C4", "#5865F2", "#00A8FC", "#57F287"],
)


def _style_axes(ax: plt.Axes, title: str, subtitle: str) -> None:
    ax.set_facecolor(BG_PANEL)
    ax.tick_params(colors=TEXT_MUTED, labelsize=9)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(GRID_COLOR)
    ax.grid(color=GRID_COLOR, linestyle="--", linewidth=0.6, alpha=0.6)
    ax.set_axisbelow(True)
    ax.set_title(
        f"{title}\n{subtitle}",
        loc="left",
        color=TEXT_PRIMARY,
        fontsize=12,
        fontweight="bold",
        pad=12,
    )


def _render_empty_message(ax: plt.Axes, message: str) -> None:
    ax.text(
        0.5,
        0.5,
        message,
        transform=ax.transAxes,
        ha="center",
        va="center",
        color=TEXT_MUTED,
        fontsize=11,
        fontweight="medium",
    )
    ax.set_xticks([])
    ax.set_yticks([])


def _fig_to_bytes_io(fig: plt.Figure) -> io.BytesIO:
    buf = io.BytesIO()
    fig.savefig(
        buf,
        format="png",
        dpi=150,
        bbox_inches="tight",
        facecolor=fig.get_facecolor(),
        edgecolor="none",
    )
    buf.seek(0)
    return buf


def render_daily_messages_chart(
    series: list[DailyMessagePoint],
    guild_name: str,
    days: int,
) -> io.BytesIO:
    """Render a dual-series area/line chart of daily messages and active authors."""
    fig, ax = plt.subplots(figsize=(10, 4.8), facecolor=BG_OUTER)
    try:
        _style_axes(
            ax,
            f"Daily Message Activity — {guild_name}",
            f"Last {days} days (UTC)",
        )
        if not series or all(p.message_count == 0 and p.unique_authors == 0 for p in series):
            _render_empty_message(ax, "No message activity recorded in this window.")
            return _fig_to_bytes_io(fig)

        dates = [p.day for p in series]
        messages = [p.message_count for p in series]
        authors = [p.unique_authors for p in series]

        ax.plot(
            dates,
            messages,
            color=ACCENT_BLURPLE,
            linewidth=2.4,
            marker="o",
            markersize=4 if len(dates) <= 31 else 0,
            label="Messages",
            zorder=3,
        )
        ax.fill_between(dates, messages, color=ACCENT_BLURPLE, alpha=0.20, zorder=2)
        ax.set_ylabel("Messages", color=ACCENT_BLURPLE, fontsize=10, fontweight="bold")
        ax.yaxis.set_major_locator(mticker.MaxNLocator(integer=True))
        ax.set_ylim(bottom=0)

        ax2 = ax.twinx()
        ax2.spines["top"].set_visible(False)
        ax2.spines["left"].set_visible(False)
        ax2.spines["bottom"].set_visible(False)
        ax2.spines["right"].set_color(GRID_COLOR)
        ax2.tick_params(colors=ACCENT_CYAN, labelsize=9)
        ax2.plot(
            dates,
            authors,
            color=ACCENT_CYAN,
            linewidth=1.9,
            linestyle="--",
            label="Unique Authors",
            zorder=4,
        )
        ax2.set_ylabel("Unique Authors", color=ACCENT_CYAN, fontsize=10, fontweight="bold")
        ax2.yaxis.set_major_locator(mticker.MaxNLocator(integer=True))
        ax2.set_ylim(bottom=0)

        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=4, maxticks=10))
        fig.autofmt_xdate(rotation=25)

        lines1, labels1 = ax.get_legend_handles_labels()
        lines2, labels2 = ax2.get_legend_handles_labels()
        ax.legend(
            lines1 + lines2,
            labels1 + labels2,
            loc="upper left",
            frameon=True,
            facecolor=BG_OUTER,
            edgecolor=GRID_COLOR,
            labelcolor=TEXT_PRIMARY,
            fontsize=9,
        )
        return _fig_to_bytes_io(fig)
    finally:
        plt.close(fig)


def render_top_channels_chart(
    channels: list[ChannelActivity],
    guild_name: str,
    days: int,
) -> io.BytesIO:
    """Render a horizontal bar chart of the most active text channels."""
    fig, ax = plt.subplots(figsize=(10, 4.8), facecolor=BG_OUTER)
    try:
        _style_axes(
            ax,
            f"Top Channels by Message Volume — {guild_name}",
            f"Last {days} days (UTC)",
        )
        if not channels:
            _render_empty_message(ax, "No channel activity recorded in this window.")
            return _fig_to_bytes_io(fig)

        ordered = list(reversed(channels[:10]))
        labels = [f"#{c.channel_name[:24]}" for c in ordered]
        counts = [c.message_count for c in ordered]
        y_pos = np.arange(len(labels))

        bars = ax.barh(
            y_pos,
            counts,
            height=0.62,
            color=ACCENT_BLURPLE,
            edgecolor="#7289DA",
            linewidth=0.8,
        )
        ax.set_yticks(y_pos)
        ax.set_yticklabels(labels, color=TEXT_PRIMARY, fontsize=9.5)
        ax.set_xlabel("Messages", color=TEXT_MUTED, fontsize=10)
        ax.xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
        max_count = max(counts) if counts else 1
        ax.set_xlim(0, max_count * 1.16 if max_count > 0 else 1)

        for bar, ch in zip(bars, ordered, strict=True):
            ax.text(
                bar.get_width() + max_count * 0.015,
                bar.get_y() + bar.get_height() / 2,
                f"{ch.message_count:,} ({ch.unique_authors} authors)",
                va="center",
                ha="left",
                color=TEXT_MUTED,
                fontsize=8.5,
            )

        return _fig_to_bytes_io(fig)
    finally:
        plt.close(fig)


def render_hourly_heatmap(
    heatmap_matrix: list[list[int]],
    guild_name: str,
    days: int,
) -> io.BytesIO:
    """Render an annotated 7-day x 24-hour (UTC) activity heatmap."""
    fig, ax = plt.subplots(figsize=(12, 4.8), facecolor=BG_OUTER)
    try:
        ax.set_facecolor(BG_PANEL)
        ax.set_title(
            f"Hourly Activity Heatmap (UTC) — {guild_name}\nLast {days} days",
            loc="left",
            color=TEXT_PRIMARY,
            fontsize=12,
            fontweight="bold",
            pad=12,
        )

        data = np.zeros((7, 24), dtype=int)
        for r_idx in range(min(7, len(heatmap_matrix))):
            row = heatmap_matrix[r_idx]
            for c_idx in range(min(24, len(row))):
                data[r_idx, c_idx] = max(0, int(row[c_idx]))

        max_val = int(data.max()) if data.size else 0
        im = ax.imshow(
            data,
            cmap=_HEATMAP_CMAP,
            aspect="auto",
            vmin=0,
            vmax=max(max_val, 1),
        )

        ax.set_xticks(np.arange(24))
        ax.set_xticklabels([f"{h:02d}" for h in range(24)], color=TEXT_MUTED, fontsize=8.5)
        ax.set_yticks(np.arange(7))
        ax.set_yticklabels(_DAY_LABELS, color=TEXT_PRIMARY, fontsize=9.5, fontweight="bold")
        ax.set_xlabel("Hour of Day (UTC)", color=TEXT_MUTED, fontsize=10)

        for spine in ax.spines.values():
            spine.set_color(GRID_COLOR)

        ax.set_xticks(np.arange(-0.5, 24, 1), minor=True)
        ax.set_yticks(np.arange(-0.5, 7, 1), minor=True)
        ax.grid(which="minor", color=BG_OUTER, linestyle="-", linewidth=1.2)
        ax.tick_params(which="minor", bottom=False, left=False)

        if max_val > 0:
            threshold = max_val * 0.62
            for row_i in range(7):
                for col_j in range(24):
                    val = int(data[row_i, col_j])
                    if val > 0:
                        txt_color = "#111214" if val >= threshold else TEXT_PRIMARY
                        ax.text(
                            col_j,
                            row_i,
                            str(val),
                            ha="center",
                            va="center",
                            color=txt_color,
                            fontsize=7.5,
                            fontweight="bold",
                        )

        cbar = fig.colorbar(im, ax=ax, fraction=0.025, pad=0.02)
        cbar.ax.tick_params(colors=TEXT_MUTED, labelsize=8.5)
        cbar.outline.set_edgecolor(GRID_COLOR)
        cbar.set_label("Messages", color=TEXT_MUTED, fontsize=9)

        return _fig_to_bytes_io(fig)
    finally:
        plt.close(fig)


def render_member_flow_chart(
    series: list[DailyMemberFlow],
    guild_name: str,
    days: int,
) -> io.BytesIO:
    """Render a grouped bar chart of daily joins/leaves with a net trend line."""
    fig, ax = plt.subplots(figsize=(10, 4.8), facecolor=BG_OUTER)
    try:
        _style_axes(
            ax,
            f"Member Growth & Churn — {guild_name}",
            f"Last {days} days (UTC)",
        )
        if not series or all(p.joins == 0 and p.leaves == 0 for p in series):
            _render_empty_message(ax, "No member join or leave events recorded in this window.")
            return _fig_to_bytes_io(fig)

        x = np.arange(len(series))
        joins = [p.joins for p in series]
        leaves = [-p.leaves for p in series]
        net = [p.net for p in series]
        width = 0.58

        ax.bar(x, joins, width=width, color=ACCENT_GREEN, alpha=0.88, label="Joins")
        ax.bar(x, leaves, width=width, color=ACCENT_RED, alpha=0.88, label="Leaves")
        ax.plot(
            x,
            net,
            color=ACCENT_GOLD,
            linewidth=2.0,
            marker="o",
            markersize=3.5 if len(series) <= 31 else 0,
            label="Net Change",
            zorder=4,
        )
        ax.axhline(0, color=TEXT_MUTED, linewidth=0.9, alpha=0.7)
        ax.yaxis.set_major_locator(mticker.MaxNLocator(integer=True))
        ax.set_ylabel("Members", color=TEXT_MUTED, fontsize=10)

        step = max(1, len(series) // 10)
        tick_positions = x[::step]
        tick_labels = [series[i].day.strftime("%b %d") for i in tick_positions]
        ax.set_xticks(tick_positions)
        ax.set_xticklabels(tick_labels, rotation=25, ha="right", color=TEXT_MUTED, fontsize=8.5)

        ax.legend(
            loc="upper left",
            frameon=True,
            facecolor=BG_OUTER,
            edgecolor=GRID_COLOR,
            labelcolor=TEXT_PRIMARY,
            fontsize=9,
        )
        return _fig_to_bytes_io(fig)
    finally:
        plt.close(fig)


def render_chart_by_type(chart_type: str, overview: GuildOverview) -> io.BytesIO:
    """Dispatch chart rendering by canonical chart type name."""
    summary = overview.summary
    if chart_type == "messages":
        return render_daily_messages_chart(
            overview.daily_messages, summary.guild_name, summary.days
        )
    if chart_type == "channels":
        return render_top_channels_chart(overview.top_channels, summary.guild_name, summary.days)
    if chart_type == "heatmap":
        return render_hourly_heatmap(overview.hourly_heatmap, summary.guild_name, summary.days)
    if chart_type == "members":
        return render_member_flow_chart(overview.member_flow, summary.guild_name, summary.days)
    raise ValueError(f"Unsupported chart type {chart_type!r}; expected one of {CHART_TYPES}.")
