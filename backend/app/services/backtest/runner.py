"""回测执行内核：把「代码 + 标的 + 费用」跑成 ``BacktestResult`` 并可选落库。

REST 接口与问答 Agent 共用这一段逻辑，保证「用户在问答页生成的策略」
和「在回测中心手点回测」走的是同一条撮合 / 指标 / 持久化路径。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import logger
from app.db.models import BacktestRun
from app.schemas.backtest import BacktestResult
from app.schemas.market import MarketKey, Period
from app.services.backtest.engine import BacktestConfig, get_engine, periods_per_year, safe_run
from app.services.backtest.loader import load_bars, load_portfolio_frames
from app.services.backtest.portfolio_engine import portfolio_engine
from app.services.backtest.universe import load_universe_file, symbol_metadata
from app.services.market.base import MarketDataError
from app.services.strategy.runtime import strategy_runtime


@dataclass(slots=True)
class BacktestSpec:
    code: str
    market: MarketKey = MarketKey.A_SHARE
    symbol: str = "600519"
    symbols: list[str] = field(default_factory=list)
    period: Period = Period.D1
    params: dict[str, Any] = field(default_factory=dict)
    strategy_id: int | None = None
    factor_id: int | None = None
    strategy_version_no: int | None = None
    bars: int = 500
    start: str | None = None
    end: str | None = None
    adjust: str = "none"
    name: str = ""
    initial_capital: float = settings.default_initial_capital
    commission_rate: float | None = None
    min_commission: float | None = None
    slippage_bps: float = settings.default_slippage_bps
    stamp_duty: float | None = None
    position_pct: float = 0.95
    allow_short: bool = False
    contract_multiplier: float | None = None
    margin_rate: float | None = None
    lot_size: int | None = None
    tick_size: float | None = None
    t_plus_one: bool | None = None
    price_limit_pct: float | None = None
    commission_per_lot: float = 0.0
    close_today_commission_rate: float = 0.0
    enforce_price_limit: bool = True
    engine: str = "domestic"
    persist: bool = True


async def execute(session: AsyncSession | None, spec: BacktestSpec) -> BacktestResult:
    started = datetime.now()
    if spec.symbols:
        return await _execute_portfolio(session, spec, started)
    frame, response = await load_bars(
        spec.market,
        spec.symbol,
        spec.period,
        limit=spec.bars,
        start=spec.start,
        end=spec.end,
        adjust=spec.adjust,
    )
    if frame.empty:
        raise MarketDataError("行情数据为空，无法回测")

    namespace = strategy_runtime.load(spec.code, use_cache=True)
    weight_mode = strategy_runtime.has_weights(namespace)
    generator = strategy_runtime.generate_weights if weight_mode else strategy_runtime.generate_signals
    signals, namespace = await asyncio.wait_for(
        asyncio.to_thread(generator, spec.code, frame, spec.params, use_cache=True),
        timeout=settings.strategy_exec_timeout,
    )

    merged_params = {**strategy_runtime.default_params(namespace.param_specs), **spec.params}
    commission_rate = spec.commission_rate
    if commission_rate is None:
        commission_rate = 0.0001 if spec.market is MarketKey.FUTURES else settings.default_commission_rate
    min_commission = spec.min_commission
    if min_commission is None:
        min_commission = 0.0 if spec.market is MarketKey.FUTURES else settings.default_min_commission
    config = BacktestConfig(
        market=spec.market,
        symbol=spec.symbol,
        period=spec.period,
        initial_capital=spec.initial_capital,
        commission_rate=commission_rate,
        min_commission=min_commission,
        slippage_bps=spec.slippage_bps,
        stamp_duty=spec.stamp_duty,
        position_pct=spec.position_pct,
        allow_short=spec.allow_short,
        contract_multiplier=spec.contract_multiplier,
        margin_rate=spec.margin_rate,
        lot_size=spec.lot_size,
        tick_size=spec.tick_size,
        t_plus_one=spec.t_plus_one,
        price_limit_pct=spec.price_limit_pct,
        commission_per_lot=spec.commission_per_lot,
        close_today_commission_rate=spec.close_today_commission_rate,
        enforce_price_limit=spec.enforce_price_limit,
        periods_per_year=periods_per_year(spec.period),
        name=spec.name or f"{spec.market.value}/{spec.symbol}",
        params=merged_params,
    )

    engine_name = "fast" if weight_mode else spec.engine
    engine, engine_logs = _resolve_engine(engine_name, spec.market)
    if weight_mode:
        engine_logs = ["策略使用连续目标权重（generate_weights），自动使用 fast 向量引擎", *engine_logs]
    result = await asyncio.to_thread(safe_run, engine, frame, signals, config)

    result.logs = [
        *engine_logs,
        f"行情源：{response.source}（{len(frame)} 根 {spec.period.value} K 线，"
        f"{frame['time'].iloc[0]} → {frame['time'].iloc[-1]}）",
        *result.logs,
        *[f"策略输出：{line}" for line in namespace.logs],
    ]
    if engine.name != spec.engine:
        result.logs.append(f"请求引擎 {spec.engine} 不可用，实际使用 {engine.name}")
    result.strategy_id = spec.strategy_id
    result.strategy_version_no = spec.strategy_version_no
    result.symbols = list(spec.symbols)

    await persist_result(session, spec, result, merged_params, started)
    return result


async def _execute_portfolio(
    session: AsyncSession | None, spec: BacktestSpec, started: datetime
) -> BacktestResult:
    frames, market_frame, sources = await load_portfolio_frames(
        spec.symbols,
        start=spec.start,
        end=spec.end,
        limit=max(spec.bars, 800),
    )
    weights, namespace = await asyncio.wait_for(
        asyncio.to_thread(
            strategy_runtime.generate_portfolio_weights,
            spec.code,
            frames,
            market_frame,
            spec.params,
            use_cache=True,
        ),
        timeout=settings.strategy_exec_timeout,
    )
    merged_params = {**strategy_runtime.default_params(namespace.param_specs), **spec.params}
    universe = load_universe_file()
    metadata = {symbol: symbol_metadata(symbol, universe) for symbol in frames}
    config = BacktestConfig(
        market=MarketKey.A_SHARE,
        symbol=spec.symbol or "A股组合",
        period=spec.period,
        initial_capital=spec.initial_capital,
        commission_rate=(
            spec.commission_rate
            if spec.commission_rate is not None
            else settings.default_commission_rate
        ),
        min_commission=(
            spec.min_commission
            if spec.min_commission is not None
            else settings.default_min_commission
        ),
        slippage_bps=spec.slippage_bps,
        stamp_duty=spec.stamp_duty,
        position_pct=spec.position_pct,
        allow_short=False,
        tick_size=spec.tick_size,
        lot_size=spec.lot_size,
        t_plus_one=spec.t_plus_one,
        enforce_price_limit=spec.enforce_price_limit,
        periods_per_year=periods_per_year(spec.period),
        name=spec.name or f"{spec.symbol} 组合策略",
        params=merged_params,
    )
    result = await asyncio.to_thread(
        portfolio_engine.run,
        frames,
        market_frame,
        weights,
        metadata,
        config,
    )
    result.logs = [
        f"真实行情：{len(frames)}/{len(spec.symbols)} 只候选加载成功，"
        f"来源 {sorted(set(sources.values()))}",
        *result.logs,
        *[f"策略输出：{line}" for line in namespace.logs],
    ]
    result.strategy_id = spec.strategy_id
    result.strategy_version_no = spec.strategy_version_no
    result.symbols = list(spec.symbols)
    await persist_result(session, spec, result, merged_params, started)
    return result


async def persist_result(
    session: AsyncSession | None,
    spec: BacktestSpec,
    result: BacktestResult,
    params: dict[str, Any],
    started: datetime,
) -> None:
    if not spec.persist or session is None:
        return
    row = BacktestRun(
        strategy_id=spec.strategy_id,
        factor_id=spec.factor_id,
        strategy_version_no=spec.strategy_version_no,
        code_snapshot=spec.code,
        symbols=list(spec.symbols),
        name=result.name,
        engine=result.engine,
        market=spec.market.value,
        symbol=spec.symbol,
        period=spec.period.value,
        status=result.status,
        params=params,
        metrics=result.metrics.model_dump(),
        equity_curve=[point.model_dump() for point in result.equity_curve],
        drawdown_curve=[
            {"time": point.time, "drawdown": point.drawdown} for point in result.equity_curve
        ],
        trades=[trade.model_dump() for trade in result.trades],
        logs=result.logs,
        error=result.error,
        duration_ms=result.duration_ms,
        created_at=started,
        finished_at=datetime.now(),
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    result.run_id = row.id
    result.factor_id = spec.factor_id
    result.strategy_version_no = spec.strategy_version_no
    result.symbols = list(spec.symbols)
    await _save_workspace_artifacts(row)


async def _save_workspace_artifacts(row: BacktestRun) -> None:
    """把回测产物写进策略自己的工作目录（失败不影响回测本身）。"""
    from app.services.strategy import workspace  # noqa: PLC0415 - 避免循环导入

    if not row.strategy_id:
        return
    payload = {
        "run_id": row.id,
        "strategy_id": row.strategy_id,
        "name": row.name,
        "engine": row.engine,
        "market": row.market,
        "symbol": row.symbol,
        "period": row.period,
        "status": row.status,
        "params": dict(row.params or {}),
        "metrics": dict(row.metrics or {}),
        "equity_curve": list(row.equity_curve or []),
        "trades": list(row.trades or []),
        "error": row.error,
        "duration_ms": row.duration_ms,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "logs": list(row.logs or []),
    }
    try:
        await asyncio.to_thread(workspace.record_backtest, int(row.strategy_id), payload)
    except Exception as exc:  # noqa: BLE001
        logger.warning("回测产物写入策略目录失败：{}", exc)


def _resolve_engine(name: str, market: MarketKey) -> tuple[Any, list[str]]:
    if name == "domestic" and market not in (MarketKey.A_SHARE, MarketKey.FUTURES):
        engine, logs = get_engine("fast")
        return engine, [f"domestic 引擎仅覆盖 A 股/期货，{market.value} 自动使用 fast 向量引擎", *logs]
    try:
        return get_engine(name)
    except Exception as exc:  # noqa: BLE001
        logger.warning("引擎解析失败：{}", exc)
        return get_engine("domestic")


def result_from_row(row: BacktestRun) -> BacktestResult:
    from app.schemas.backtest import BacktestMetrics, EquityPoint, TradeRecord  # noqa: PLC0415

    return BacktestResult(
        run_id=row.id,
        name=row.name,
        strategy_id=row.strategy_id,
        factor_id=row.factor_id,
        strategy_version_no=row.strategy_version_no,
        symbols=list(row.symbols or []),
        status=row.status,
        engine=row.engine,
        market=MarketKey(row.market),
        symbol=row.symbol,
        period=Period(row.period),
        params=dict(row.params or {}),
        metrics=BacktestMetrics(**(row.metrics or {})),
        equity_curve=[EquityPoint(**item) for item in (row.equity_curve or [])],
        trades=[TradeRecord(**item) for item in (row.trades or [])],
        logs=list(row.logs or []),
        error=row.error,
        duration_ms=row.duration_ms,
        created_at=row.created_at,
    )

