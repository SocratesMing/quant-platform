"""因子预览与因子信号回测。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import Factor
from app.schemas.backtest import BacktestResult
from app.schemas.factor import FactorBacktestRequest, FactorPreview, FactorPreviewRequest
from app.schemas.market import MarketKey, Period
from app.services.backtest.engine import (
    BacktestConfig,
    get_engine,
    periods_per_year,
    safe_run,
)
from app.services.backtest.loader import load_bars
from app.services.backtest.runner import BacktestSpec, persist_result
from app.services.factor.engine import FactorRule, evaluate_factor, preview_factor


def rule_from_factor(row: Factor) -> FactorRule:
    return FactorRule(
        expression=row.expression,
        method=row.method,  # type: ignore[arg-type]
        window=row.window,
        long_threshold=row.long_threshold,
        short_threshold=row.short_threshold,
        allow_short=row.allow_short,
    )


def _effective_request(
    row: Factor,
    payload: FactorPreviewRequest | FactorBacktestRequest,
) -> tuple[MarketKey, str, Period, str, int]:
    market = payload.market or MarketKey(row.market)
    symbol = payload.symbol or row.symbol
    period = payload.period or Period(row.period)
    adjust = getattr(payload, "adjust", None) or row.adjust
    bars = payload.bars or row.bars
    return market, symbol, period, adjust, bars


async def preview_saved_factor(
    row: Factor,
    payload: FactorPreviewRequest,
) -> FactorPreview:
    market, symbol, period, adjust, bars = _effective_request(row, payload)
    frame, response = await load_bars(
        market,
        symbol,
        period,
        limit=bars,
        start=payload.start,
        end=payload.end,
        adjust=adjust,
    )
    return preview_factor(
        factor_id=row.id,
        name=row.name,
        rule=rule_from_factor(row),
        frame=frame,
        market=market,
        symbol=symbol,
        symbol_name=response.name,
        period=period,
        adjust=adjust,
        source=response.source,
    )


async def run_factor_backtest(
    session: AsyncSession,
    row: Factor,
    payload: FactorBacktestRequest,
) -> BacktestResult:
    started = datetime.now()
    market, symbol, period, adjust, bars = _effective_request(row, payload)
    frame, response = await load_bars(
        market,
        symbol,
        period,
        limit=bars,
        start=payload.start,
        end=payload.end,
        adjust=adjust,
    )
    rule = FactorRule(
        expression=row.expression,
        method=row.method,  # type: ignore[arg-type]
        window=row.window,
        long_threshold=row.long_threshold,
        short_threshold=row.short_threshold,
        allow_short=row.allow_short if payload.allow_short is None else payload.allow_short,
    )
    evaluation = evaluate_factor(frame, rule)
    commission_rate = payload.commission_rate
    if commission_rate is None:
        commission_rate = (
            0.0001 if market is MarketKey.FUTURES else settings.default_commission_rate
        )
    min_commission = payload.min_commission
    if min_commission is None:
        min_commission = (
            0.0 if market is MarketKey.FUTURES else settings.default_min_commission
        )
    params = {
        "factor_id": row.id,
        "factor_name": row.name,
        "expression": row.expression,
        "method": row.method,
        "window": row.window,
        "long_threshold": row.long_threshold,
        "short_threshold": row.short_threshold,
        "allow_short": rule.allow_short,
        "coverage": float(evaluation.value.notna().mean()),
        "source": response.source,
    }
    config = BacktestConfig(
        market=market,
        symbol=symbol,
        period=period,
        initial_capital=payload.initial_capital,
        commission_rate=commission_rate,
        min_commission=min_commission,
        slippage_bps=payload.slippage_bps,
        stamp_duty=payload.stamp_duty,
        position_pct=payload.position_pct,
        allow_short=rule.allow_short,
        contract_multiplier=payload.contract_multiplier,
        margin_rate=payload.margin_rate,
        lot_size=payload.lot_size,
        tick_size=payload.tick_size,
        t_plus_one=payload.t_plus_one,
        price_limit_pct=payload.price_limit_pct,
        commission_per_lot=payload.commission_per_lot,
        close_today_commission_rate=payload.close_today_commission_rate,
        enforce_price_limit=payload.enforce_price_limit,
        periods_per_year=periods_per_year(period),
        name=payload.name or f"因子 · {row.name} · {symbol}",
        params=params,
    )
    engine, engine_logs = _resolve_engine(payload.engine, market)
    result = await asyncio.to_thread(safe_run, engine, frame, evaluation.signal, config)
    result.logs = [
        f"因子：{row.name} · {row.expression}",
        f"规则：{row.method} / window={row.window} / "
        f"long≥{row.long_threshold:g} / short≤{row.short_threshold:g}",
        f"信号：多头 {int(evaluation.signal.gt(0).sum())} 根，"
        f"空头 {int(evaluation.signal.lt(0).sum())} 根，"
        f"空仓 {int(evaluation.signal.eq(0).sum())} 根",
        f"行情源：{response.source}（{len(frame)} 根 {period.value} K 线）",
        *engine_logs,
        *result.logs,
    ]
    spec = BacktestSpec(
        code="",
        factor_id=row.id,
        market=market,
        symbol=symbol,
        period=period,
        bars=bars,
        start=payload.start,
        end=payload.end,
        adjust=adjust,
        name=config.name,
        initial_capital=payload.initial_capital,
        commission_rate=payload.commission_rate,
        min_commission=payload.min_commission,
        slippage_bps=payload.slippage_bps,
        stamp_duty=payload.stamp_duty,
        position_pct=payload.position_pct,
        allow_short=rule.allow_short,
        contract_multiplier=payload.contract_multiplier,
        margin_rate=payload.margin_rate,
        lot_size=payload.lot_size,
        tick_size=payload.tick_size,
        t_plus_one=payload.t_plus_one,
        price_limit_pct=payload.price_limit_pct,
        commission_per_lot=payload.commission_per_lot,
        close_today_commission_rate=payload.close_today_commission_rate,
        enforce_price_limit=payload.enforce_price_limit,
        engine=payload.engine,
    )
    await persist_result(session, spec, result, params, started)
    return result


def _resolve_engine(name: str, market: MarketKey) -> tuple[Any, list[str]]:
    if name == "domestic" and market not in (MarketKey.A_SHARE, MarketKey.FUTURES):
        engine, logs = get_engine("fast")
        return engine, [
            f"domestic 引擎仅覆盖 A 股/期货，{market.value} 自动使用 fast 向量引擎",
            *logs,
        ]
    try:
        return get_engine(name)
    except Exception as exc:  # noqa: BLE001
        engine, logs = get_engine("domestic")
        return engine, [f"请求引擎 {name} 不可用（{exc}），回退 domestic", *logs]
