from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QUANT_DATA_MODE", "sim")
os.environ.setdefault("QUANT_BACKTEST_REQUIRE_REAL_DATA", "false")
os.environ.setdefault("QUANT_DATABASE_URL", "sqlite+aiosqlite:///./data/test_quant.db")
# 策略工作目录与敏感配置也指到临时目录：避免污染真实工作区，且不受本机 settings.json 密钥影响。
_TEST_TMP_ROOT = Path(tempfile.gettempdir()) / "quant-test-runtime"
os.environ.setdefault("QUANT_STRATEGY_DIR", str(_TEST_TMP_ROOT / "strategies"))
os.environ.setdefault("QUANT_SETTINGS_FILE", str(_TEST_TMP_ROOT / "settings.json"))
os.environ.setdefault("QUANT_SECRET_KEY_FILE", str(_TEST_TMP_ROOT / ".settings.key"))

import pytest  # noqa: E402

from app.schemas.market import MarketKey, Period  # noqa: E402


@pytest.fixture
def market() -> MarketKey:
    return MarketKey.A_SHARE


@pytest.fixture
def period() -> Period:
    return Period.D1
