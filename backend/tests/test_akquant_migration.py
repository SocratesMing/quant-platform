from __future__ import annotations

import json
from pathlib import Path

import akquant as aq
import pandas as pd
import pytest

from app.services.strategy.analysis import analyze_strategy
from app.services.strategy.runtime import strategy_runtime
from app.services.strategy.templates import TEMPLATES, _load_akquant_source

BACKEND = Path(__file__).resolve().parents[1]
STRATEGY_ROOT = BACKEND / "data" / "strategies"


def test_every_template_is_an_akquant_strategy() -> None:
    for key in TEMPLATES:
        namespace = strategy_runtime.load(str(TEMPLATES[key]["code"]))
        assert namespace.strategy_cls is not None, key
        assert issubclass(namespace.strategy_cls, aq.Strategy), key
        assert namespace.param_specs, key


def test_every_workspace_strategy_is_an_akquant_strategy() -> None:
    """校验本地策略工作区中的代码；工作区不在版本库内，因此为空时跳过。"""
    paths = sorted(STRATEGY_ROOT.glob("*/strategy.py"))
    if not paths:
        pytest.skip("backend/data/strategies 为空，跳过本机策略工作区检查")
    for path in paths:
        namespace = strategy_runtime.load(path.read_text(encoding="utf-8"))
        assert namespace.strategy_cls is not None, path
        assert issubclass(namespace.strategy_cls, aq.Strategy), path
        assert namespace.param_specs, path


def test_akquant_imports_are_allowed_but_unsafe_imports_are_not() -> None:
    accepted = """
from akquant import Strategy
import pandas as pd

class AkQuantStrategy(Strategy):
    @classmethod
    def evaluate_signals(cls, df, params):
        return pd.Series(0, index=df.index)
"""
    namespace = strategy_runtime.load(accepted)
    assert namespace.strategy_cls is not None

    rejected = """
import os

class AkQuantStrategy(Strategy):
    @classmethod
    def evaluate_signals(cls, df, params):
        return []
"""
    try:
        strategy_runtime.load(rejected)
    except Exception as exc:  # noqa: BLE001 - 需要确认具体沙箱错误
        assert "不允许导入" in str(exc)
    else:
        raise AssertionError("unsafe import should be rejected")


def test_analyzer_recognizes_inline_akquant_params() -> None:
    code = """
from akquant import FloatParam, Strategy

class AkQuantStrategy(Strategy):
    threshold = FloatParam(0.2, ge=0.0, le=1.0, title="阈值")

    @classmethod
    def evaluate_signals(cls, df, params):
        return [0] * len(df)
"""
    result = analyze_strategy(code)
    assert result.ok is True
    assert result.definitions
    assert [item.name for item in result.param_specs] == ["threshold"]
    assert result.param_specs[0].label == "阈值"


def test_native_akquant_strategy_smoke() -> None:
    code = _load_akquant_source("dual_ma")
    namespace = strategy_runtime.load(code)
    frame = pd.DataFrame(
        {
            "date": pd.bdate_range("2024-01-02", periods=80, tz="Asia/Shanghai"),
            "open": [10.0 + i * 0.05 for i in range(80)],
            "high": [10.2 + i * 0.05 for i in range(80)],
            "low": [9.8 + i * 0.05 for i in range(80)],
            "close": [10.1 + i * 0.05 for i in range(80)],
            "volume": [100_000.0] * 80,
            "symbol": ["600519"] * 80,
            "time": pd.bdate_range("2024-01-02", periods=80).strftime("%Y-%m-%dT15:00"),
        }
    )
    result = aq.run_backtest(
        data=frame,
        strategy=namespace.strategy_cls,
        symbols="600519",
        freq="1d",
        initial_cash=100_000,
        lot_size=100,
        broker_profile="cn_stock_t1_low_fee",
        show_progress=False,
    )
    assert result.metrics_df.loc["end_market_value", "value"] > 0


def test_frozen_template_verification_passes(tmp_path: Path) -> None:
    """CI 只校验可复现的内置模板；本机工作区用脚本做全量校验。

    ``verify()`` 默认会写回 ``tests/fixtures/akquant_migration_verify.json``，
    测试里显式指定临时报告路径，避免运行测试修改被跟踪的 fixture。
    """
    import scripts.verify_akquant_migration as verification

    report_path = tmp_path / "akquant_migration_verify.json"
    report = verification.verify(
        include_workspace=False,
        report_path=report_path,
        raise_on_failure=False,
    )
    assert report["expected_cases"] >= len(verification._template_cases())
    assert report["passed"] == report["expected_cases"]
    assert report["failed"] == 0
    assert report["missing"] == []
    assert report["extra"] == []
    assert json.loads(report_path.read_text(encoding="utf-8"))["scope"] == "templates"
