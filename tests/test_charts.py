"""Tests for headless Matplotlib dark-theme PNG chart renderers."""

from __future__ import annotations

import matplotlib.pyplot as plt

from server_analytics.db.base import empty_heatmap
from server_analytics.db.sqlite_store import SQLiteAnalyticsStore
from server_analytics.services.charts import (
    CHART_TYPES,
    render_chart_by_type,
    render_daily_messages_chart,
    render_hourly_heatmap,
    render_member_flow_chart,
    render_top_channels_chart,
)
from tests.conftest import FIXED_NOW, TEST_GUILD_ID

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


async def test_all_charts_populated_produce_valid_png_and_no_figure_leaks(
    seeded_store: SQLiteAnalyticsStore,
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    overview = await seeded_store.get_guild_overview(TEST_GUILD_ID, days=7, now=FIXED_NOW)

    for chart_type in CHART_TYPES:
        buf = render_chart_by_type(chart_type, overview)
        data = buf.getvalue()
        assert data.startswith(PNG_MAGIC), f"{chart_type} did not return valid PNG bytes"
        assert len(data) > 5_000

    assert plt.get_fignums() == []
    assert list(tmp_path.iterdir()) == []


def test_all_charts_empty_datasets_render_cleanly() -> None:
    msg_png = render_daily_messages_chart([], "Empty Guild", 30).getvalue()
    ch_png = render_top_channels_chart([], "Empty Guild", 30).getvalue()
    heat_png = render_hourly_heatmap(empty_heatmap(), "Empty Guild", 30).getvalue()
    mem_png = render_member_flow_chart([], "Empty Guild", 30).getvalue()

    for payload in (msg_png, ch_png, heat_png, mem_png):
        assert payload.startswith(PNG_MAGIC)
        assert len(payload) > 2_000

    assert plt.get_fignums() == []
