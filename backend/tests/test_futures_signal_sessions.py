from datetime import time

import pytest

from app.services.simulation.futures_sessions import futures_signal_times


@pytest.mark.parametrize(
    ("symbol", "day_signal", "night_signal"),
    [
        ("M0", time(14, 50), time(22, 50)),
        ("M2601", time(14, 50), time(22, 50)),
        ("LH0", time(14, 50), None),
        ("CU0", time(14, 50), time(0, 50)),
        ("AU0", time(14, 50), time(2, 20)),
        ("T0", time(15, 5), None),
        ("IF0", time(14, 50), None),
    ],
)
def test_futures_signal_times_follow_product_sessions(
    symbol: str,
    day_signal: time,
    night_signal: time | None,
) -> None:
    schedule = futures_signal_times(symbol)

    assert schedule.day == day_signal
    assert schedule.night == night_signal


def test_unknown_product_does_not_invent_a_night_session() -> None:
    schedule = futures_signal_times("UNKNOWN2601")

    assert schedule.day == time(14, 50)
    assert schedule.night is None
