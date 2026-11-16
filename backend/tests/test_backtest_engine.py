from __future__ import annotations

import pandas as pd

from app.schemas.market import MarketKey, Period
from app.services.backtest.engine import BacktestConfig, FastVectorEngine, get_engine
from app.services.backtest.loader import bars_to_frame
from app.services.market.service import market_service
from app.services.strategy.runtime import strategy_runtime
from app.services.strategy.templates import TEMPLATES


async def _run(code: str, params: dict[str, float], *, allow_short: bool = False):
    response = await market_service.kline(MarketKey.A_SHARE, "600519", Period.D1, limit=300)
    frame = bars_to_frame(response)
    signals, _ = strategy_runtime.generate_signals(code, frame, params)
    config = BacktestConfig(
        market=MarketKey.A_SHARE,
        symbol="600519",
        period=Period.D1,
        initial_capital=1_000_000,
        allow_short=allow_short,
        params=params,
    )
    return FastVectorEngine().run(frame, signals, config), frame


async def test_backtest_produces_equity_curve() -> None:
    result, frame = await _run(str(TEMPLATES["dual_ma"]["code"]), {"fast": 5, "slow": 20})
    assert result.status == "success"
    assert len(result.equity_curve) == len(frame)
    assert result.metrics.final_equity > 0
    assert -1 < result.metrics.max_drawdown <= 0
    assert result.metrics.trade_count >= 0
    assert result.duration_ms >= 0


async def test_costs_reduce_returns() -> None:
    code = str(TEMPLATES["dual_ma"]["code"])
    response = await market_service.kline(MarketKey.A_SHARE, "600519", Period.D1, limit=300)
    frame = bars_to_frame(response)
    signals, _ = strategy_runtime.generate_signals(code, frame, {"fast": 3, "slow": 8})

    cheap = FastVectorEngine().run(
        frame,
        signals,
        BacktestConfig(market=MarketKey.A_SHARE, symbol="600519", period=Period.D1,
                       commission_rate=0.0, min_commission=0.0, slippage_bps=0.0, stamp_duty=0.0),
    )
    pricey = FastVectorEngine().run(
        frame,
        signals,
        BacktestConfig(market=MarketKey.A_SHARE, symbol="600519", period=Period.D1,
                       commission_rate=0.01, min_commission=5.0, slippage_bps=20.0, stamp_duty=0.001),
    )
    assert pricey.metrics.final_equity < cheap.metrics.final_equity
    assert pricey.metrics.total_commission > cheap.metrics.total_commission


async def test_engine_fallback_when_nautilus_missing() -> None:
    engine, logs = get_engine("nautilus")
    assert engine.name in {"nautilus", "domestic"}
    if engine.name == "domestic":
        assert logs


async def test_engine_fallback_is_written_to_server_log() -> None:
    """Nautilus 未安装时：回退到 fast，并且在服务端日志里留一条 warning（只提示一次）。"""
    from app.core.logging import logger
    from app.services.backtest import engine as engine_module

    engine_module._FALLBACK_LOGGED.clear()
    messages: list[str] = []
    sink_id = logger.add(lambda message: messages.append(message.record["message"]), level="WARNING")
    try:
        resolved, logs = get_engine("nautilus")
        get_engine("nautilus")  # 第二次只写 debug，避免每个请求刷屏
    finally:
        logger.remove(sink_id)

    if resolved.name == "domestic":  # 装了 nautilus 的环境走另一条分支
        assert "NautilusTrader 未安装" in logs[0]
        assert "回退" in logs[0]
        hits = [message for message in messages if "NautilusTrader 未安装" in message]
        assert len(hits) == 1


async def test_unknown_engine_fallback_is_logged() -> None:
    from app.core.logging import logger
    from app.services.backtest import engine as engine_module

    engine_module._FALLBACK_LOGGED.clear()
    messages: list[str] = []
    sink_id = logger.add(lambda message: messages.append(message.record["message"]), level="WARNING")
    try:
        engine, logs = get_engine("不存在的引擎")
    finally:
        logger.remove(sink_id)

    assert engine.name == "domestic"
    assert "未知回测引擎" in logs[0]
    assert any("未知回测引擎" in message for message in messages)


async def test_empty_frame_returns_failed_result() -> None:
    result = FastVectorEngine().run(
        pd.DataFrame(columns=["time", "open", "high", "low", "close"]),
        pd.Series(dtype="float64"),
        BacktestConfig(),
    )
    assert result.status == "failed"
    assert result.error
