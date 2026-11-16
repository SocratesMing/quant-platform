from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QUANT_DATA_MODE", "sim")
os.environ.setdefault("QUANT_BACKTEST_REQUIRE_REAL_DATA", "false")
os.environ.setdefault("QUANT_DATABASE_URL", "sqlite+aiosqlite:///./data/test_quant.db")
# 策略工作目录也指到临时目录：否则跑一次用例就会在 backend/data/strategies 里
# 留下一堆 E2E 策略目录。
os.environ.setdefault(
    "QUANT_STRATEGY_DIR", str(Path(tempfile.gettempdir()) / "quant-test-strategies")
)

import pytest  # noqa: E402

from app.schemas.market import MarketKey, Period  # noqa: E402


@pytest.fixture
def market() -> MarketKey:
    return MarketKey.A_SHARE


@pytest.fixture
def period() -> Period:
    return Period.D1
