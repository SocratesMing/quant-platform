"""Domestic futures session-aware signal times.

Signals are emitted ten minutes before the relevant day or night session close.
The product root is derived from both continuous symbols (``M0``) and dated
contracts (``M2601``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import time

SIGNAL_LEAD_MINUTES = 10

# CFFEX treasury futures close at 15:15 and do not have a night session.
_TREASURY_PRODUCTS = frozenset({"T", "TF", "TS", "TL"})

# SHFE/INE products whose night session ends at 02:30.
_NIGHT_0230 = frozenset(
    {
        "AG",
        "AU",
        "BC",
        "BU",
        "FU",
        "LU",
        "NR",
        "RU",
        "SC",
    }
)

# SHFE non-ferrous products whose night session ends at 01:00.
_NIGHT_0100 = frozenset(
    {
        "AL",
        "AO",
        "CU",
        "NI",
        "PB",
        "SN",
        "SS",
        "ZN",
    }
)

# Commodity products whose night session ends at 23:00.
_NIGHT_2300 = frozenset(
    {
        # DCE
        "A",
        "B",
        "C",
        "CS",
        "EB",
        "EG",
        "I",
        "J",
        "JM",
        "L",
        "M",
        "P",
        "PG",
        "PP",
        "V",
        "Y",
        # CZCE
        "CF",
        "CY",
        "FG",
        "MA",
        "OI",
        "PF",
        "PK",
        "PR",
        "PX",
        "RM",
        "SA",
        "SF",
        "SH",
        "SM",
        "SR",
        "TA",
        "UR",
        # SHFE
        "BR",
        "HC",
        "RB",
        "SP",
        "WR",
    }
)


@dataclass(frozen=True, slots=True)
class FuturesSignalTimes:
    """Local exchange-time signal triggers for one futures product."""

    day: time
    night: time | None


def _ten_minutes_before(close_at: time) -> time:
    minutes = close_at.hour * 60 + close_at.minute - SIGNAL_LEAD_MINUTES
    if minutes < 0:
        raise ValueError("signal lead cannot cross midnight")
    return time(minutes // 60, minutes % 60)


def futures_product(symbol: str) -> str:
    """Return the alphabetic product root from a continuous or dated contract."""
    text = str(symbol or "").strip().upper().split(".", 1)[0]
    match = re.match(r"[A-Z]+", text)
    return match.group(0) if match else ""


def futures_signal_times(symbol: str) -> FuturesSignalTimes:
    """Resolve day and optional night signal times for a domestic contract."""
    product = futures_product(symbol)
    day_close = time(15, 15) if product in _TREASURY_PRODUCTS else time(15, 0)
    if product in _NIGHT_0230:
        night_close: time | None = time(2, 30)
    elif product in _NIGHT_0100:
        night_close = time(1, 0)
    elif product in _NIGHT_2300:
        night_close = time(23, 0)
    else:
        # Products without a known night session are skipped rather than guessed.
        night_close = None
    return FuturesSignalTimes(
        day=_ten_minutes_before(day_close),
        night=_ten_minutes_before(night_close) if night_close is not None else None,
    )
