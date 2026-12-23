from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def chart_html() -> str:
    """真实抓取并保存的豆瓣电影排行榜页面（2026-12-23）。"""
    fixture = Path(__file__).parent / "fixtures" / "douban_chart.html"
    return fixture.read_text(encoding="utf-8")
