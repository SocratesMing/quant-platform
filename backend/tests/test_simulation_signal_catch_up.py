"""仿真信号补发：错过定时推送后自动补发。"""

from __future__ import annotations

from datetime import datetime, time

from app.schemas.market import MarketKey
from app.services.simulation.signal_push import (
    SimulationSignalNotifier,
    format_signal_message,
)

MORNING = time(8, 55)
CLOSE = time(15, 5)


def test_missed_close_slot_is_detected_same_day() -> None:
    now = datetime(2026, 12, 8, 16, 0)
    slot = SimulationSignalNotifier._missed_slot({}, now, MORNING, CLOSE)
    assert slot == "close"


def test_missed_close_slot_skips_when_already_sent() -> None:
    now = datetime(2026, 12, 8, 16, 0)
    execution = {"signal_push_last_close": "2026-12-08"}
    assert SimulationSignalNotifier._missed_slot(execution, now, MORNING, CLOSE) is None


def test_missed_close_slot_ignores_before_close_and_late_night() -> None:
    before = datetime(2026, 12, 8, 14, 0)
    assert SimulationSignalNotifier._missed_slot({}, before, MORNING, CLOSE) is None
    late = datetime(2026, 12, 8, 23, 40)
    assert SimulationSignalNotifier._missed_slot({}, late, MORNING, CLOSE) is None


def test_missed_night_slot_is_detected_after_midnight() -> None:
    now = datetime(2026, 12, 9, 0, 30)
    night_at = time(23, 0)
    night_date = "2026-12-08"
    slot = SimulationSignalNotifier._missed_slot(
        {}, now, MORNING, CLOSE, night_at, night_date
    )
    assert slot == "night"


def test_missed_night_slot_skips_when_sent_or_next_morning() -> None:
    night_at = time(23, 0)
    night_date = "2026-12-08"
    sent = {"signal_push_last_night": night_date}
    assert (
        SimulationSignalNotifier._missed_slot(
            sent, datetime(2026, 12, 9, 0, 30), MORNING, CLOSE, night_at, night_date
        )
        is None
    )
    next_morning = datetime(2026, 12, 9, 10, 0)
    assert (
        SimulationSignalNotifier._missed_slot(
            {}, next_morning, MORNING, CLOSE, night_at, night_date
        )
        is None
    )


def test_catch_up_message_is_marked() -> None:
    message = format_signal_message(
        title="策略A",
        account_name="仿真账户",
        strategy_name="策略A",
        market=MarketKey.A_SHARE,
        slot="close",
        signal_date="2026-12-08",
        rows=[{"symbol": "600519", "name": "贵州茅台", "action": "hold", "target": 1, "price": 1500.0}],
        equity=100_000,
        initial_capital=100_000,
        catch_up=True,
    )
    assert "（补发）" in message
    assert "补发：错过定时推送" in message
