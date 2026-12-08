"""平仓信号明细：名称、逐标的损益与持有时间。"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.services.simulation.engine import SimulationEngine
from app.services.simulation.signal_details import build_detail, holding_span, summarize_details


def test_holding_span_formats_days_hours_and_minutes() -> None:
    base = datetime(2026, 11, 1, 10, 0)
    assert holding_span(base, base + timedelta(days=18, hours=2)) == (18, "18 天")
    assert holding_span(base, base + timedelta(hours=3, minutes=5)) == (0, "3 小时")
    assert holding_span(base, base + timedelta(minutes=25)) == (0, "25 分钟")
    assert holding_span(None) == (None, "")


def test_build_detail_long_position_pnl_and_holding() -> None:
    opened = datetime(2026, 11, 1, 9, 30)
    detail = build_detail(
        symbol="300054",
        name="鼎龙股份",
        quantity=1000,
        avg_price=60.0,
        price=66.0,
        opened_at=opened,
        action="close",
        as_of=opened + timedelta(days=12),
        source="estimate",
    )
    assert detail["name"] == "鼎龙股份"
    assert detail["pnl"] == 6000.0
    assert detail["pnl_pct"] == 0.1
    assert detail["holding_days"] == 12
    assert detail["holding_text"] == "12 天"
    assert detail["source"] == "estimate"


def test_build_detail_short_position_and_futures_multiplier() -> None:
    detail = build_detail(
        symbol="IF2512",
        name="沪深300股指期货",
        quantity=-2,
        avg_price=4000.0,
        price=3900.0,
        multiplier=300.0,
        opened_at=datetime(2026, 11, 1),
        as_of=datetime(2026, 11, 3),
    )
    assert detail["pnl"] == 60000.0
    assert detail["pnl_pct"] == 0.025


def test_build_detail_without_cost_has_no_pnl() -> None:
    detail = build_detail(symbol="300285", quantity=0, avg_price=0, price=42.0)
    assert detail["pnl"] is None
    assert detail["holding_text"] == ""


def test_summarize_details_aggregates_pnl_and_holding() -> None:
    details = {
        "300054": build_detail(
            symbol="300054", quantity=1000, avg_price=60, price=66,
            opened_at=datetime(2026, 11, 1), as_of=datetime(2026, 11, 11), action="close",
        ),
        "300285": build_detail(
            symbol="300285", quantity=1000, avg_price=40, price=38,
            opened_at=datetime(2026, 11, 3), as_of=datetime(2026, 11, 8), action="close",
        ),
    }
    summary = summarize_details(details)
    assert summary["count"] == 2
    assert summary["pnl"] == 4000.0
    assert summary["avg_holding_days"] == 7.5
    assert "天" in summary["holding_text"]


def test_plan_actions_close_when_targets_empty() -> None:
    """周五清仓计划 targets={} 时，持仓标的必须识别为平仓而不是空仓。"""
    actions = SimulationEngine._plan_actions(
        {"603386": 0.2, "002436": 0.2, "300454": 0.2},
        {},
    )
    assert actions == {
        "603386": "close",
        "002436": "close",
        "300454": "close",
    }


def test_plan_actions_ignores_zero_universe_and_mixes_actions() -> None:
    actions = SimulationEngine._plan_actions(
        {"603386": 0.2, "002436": 0.2},
        {"603386": 0.0, "002436": 0.0, "600519": 0.25, "000001": 0.0},
    )
    assert actions == {"603386": "close", "002436": "close", "600519": "open_long"}
