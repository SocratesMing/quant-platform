from __future__ import annotations

import pandas as pd
import pytest

from app.services.backtest.loader import bars_to_frame
from app.services.market.service import market_service
from app.services.strategy.runtime import StrategyError, strategy_runtime
from app.services.strategy.templates import TEMPLATES


async def _frame(limit: int = 300) -> pd.DataFrame:
    response = await market_service.kline("a_share", "600519", "1d", limit=limit)
    return bars_to_frame(response)


def _portfolio_frames(frame: pd.DataFrame) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    scale = pd.Series(range(len(frame)), index=frame.index, dtype="float64") / len(frame)
    market = frame.copy()
    market["close"] = market["close"] * (1 + scale)
    market["open"] = market["open"] * (1 + scale)
    market["high"] = market[["open", "close"]].max(axis=1) * 1.005
    market["low"] = market[["open", "close"]].min(axis=1) * 0.995
    market["volume"] = market["volume"] * (1 + scale * 2)
    frames = {
        "600519": market.copy(),
        "000001": market.copy(),
    }
    frames["000001"]["close"] = frames["000001"]["close"] * (1 + scale * 0.4)
    return frames, market


@pytest.mark.parametrize("template_key", list(TEMPLATES))
async def test_every_template_produces_signals(template_key: str) -> None:
    code = str(TEMPLATES[template_key]["code"])
    frame = await _frame()
    namespace = strategy_runtime.load(code)
    assert namespace.strategy_cls is not None
    if not callable(namespace.globals.get("generate_signals")):
        frames, market = _portfolio_frames(frame)
        weights, namespace = strategy_runtime.generate_portfolio_weights(code, frames, market, {})
        assert list(weights.columns) == ["600519", "000001"]
        assert (weights.sum(axis=1) <= 1.0 + 1e-9).all()
        assert namespace.param_specs, "模板应声明 PARAMS"
        return
    signals, namespace = strategy_runtime.generate_signals(code, frame, {})
    assert len(signals) == len(frame)
    assert set(signals.unique()).issubset({-1.0, 0.0, 1.0})
    assert namespace.param_specs, "模板应声明 PARAMS"


TRADEABLE_TEMPLATES = [key for key, value in TEMPLATES.items() if not value.get("research")]


@pytest.mark.parametrize("template_key", TRADEABLE_TEMPLATES)
async def test_every_template_can_take_a_position(template_key: str) -> None:
    """回归测试：可交易模板必须真的能产生开仓信号，而不是恒为空仓。

    带 ``research=True`` 的模板只作研究参考，依赖外盘/横截面等平台单标的
    引擎拿不到的信息，因此不参与该契约。
    """
    code = str(TEMPLATES[template_key]["code"])
    frame = await _frame()
    namespace = strategy_runtime.load(code)
    if not callable(namespace.globals.get("generate_signals")):
        frames, market = _portfolio_frames(frame)
        weights, _ = strategy_runtime.generate_portfolio_weights(code, frames, market, {})
        assert weights.to_numpy().sum() > 0, f"{template_key} 模板从未配置仓位"
        return
    signals, _ = strategy_runtime.generate_signals(code, frame, {})
    assert signals.abs().sum() > 0, f"{template_key} 模板从未开仓"
    assert signals.diff().abs().sum() > 0, f"{template_key} 模板没有任何仓位变化"


async def test_breakout_uses_previous_channel() -> None:
    """通道必须基于前 N 根 K 线，否则收盘价永远无法突破含自身的最高价。"""
    code = str(TEMPLATES["breakout"]["code"])
    frame = await _frame()
    signals, _ = strategy_runtime.generate_signals(code, frame, {"entry_window": 20, "exit_window": 10})
    entries = int((signals.diff().fillna(0) > 0).sum())
    assert entries >= 1


async def test_missing_generate_signals_raises() -> None:
    with pytest.raises(StrategyError):
        strategy_runtime.load("value = 1")


async def test_syntax_error_is_reported() -> None:
    with pytest.raises(StrategyError) as excinfo:
        strategy_runtime.load("def generate_signals(df, params)\n    return df")
    assert "语法错误" in str(excinfo.value)


async def test_debug_extracts_signal_points() -> None:
    code = str(TEMPLATES["dual_ma"]["code"])
    frame = await _frame(150)
    outcome = strategy_runtime.debug(code, frame, {"fast": 5, "slow": 20}, preview_bars=60)
    assert outcome["ok"] is True
    assert len(outcome["tail_equity"]) == 60
    assert outcome["metrics"]["bars"] == 150
    assert outcome["metrics"]["signal_changes"] > 0
