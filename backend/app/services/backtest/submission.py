"""把 BacktestRequest 解析成 BacktestSpec，供同步接口与后台队列共用。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.backtest import BacktestRequest
from app.schemas.market import MarketKey, Period
from app.services.backtest.runner import BacktestSpec
from app.services.strategy import manager


class BacktestSubmissionError(ValueError):
    pass


class BacktestNotFoundError(BacktestSubmissionError):
    pass


async def build_backtest_spec(
    session: AsyncSession,
    payload: BacktestRequest,
) -> BacktestSpec:
    overrides = payload.model_fields_set
    strategy_id = payload.strategy_id
    code = payload.code
    strategy_version_no: int | None = None
    market = payload.market
    symbol = payload.symbol
    period = payload.period
    params = dict(payload.params)

    if strategy_id is not None:
        strategy = await manager.get_strategy(session, strategy_id)
        if strategy is None:
            raise BacktestNotFoundError("策略不存在")
        detail = await manager.to_detail(session, strategy)
        if not detail.code.strip():
            raise BacktestSubmissionError("策略没有可用代码")
        code = detail.code
        strategy_version_no = strategy.latest_version
        market = payload.market if "market" in overrides else MarketKey(detail.market)
        symbol = payload.symbol if "symbol" in overrides else detail.symbol
        period = payload.period if "period" in overrides else Period(detail.period)
        params = {**detail.params, **payload.params}
    elif not code:
        raise BacktestSubmissionError("strategy_id 与 code 至少提供一个")

    symbols = list(payload.symbols or params.get("universe") or [])
    return BacktestSpec(
        code=str(code or ""),
        market=market,
        symbol=symbol,
        symbols=symbols,
        period=period,
        params=params,
        strategy_id=strategy_id,
        strategy_version_no=strategy_version_no,
        bars=payload.bars,
        start=payload.start or params.get("_backtest_start"),
        end=payload.end or params.get("_backtest_end"),
        adjust=(
            "qfq"
            if market in (MarketKey.A_SHARE, MarketKey.US_STOCK, MarketKey.HK_STOCK)
            else "none"
        ),
        name=payload.name,
        initial_capital=payload.initial_capital,
        commission_rate=payload.commission_rate,
        min_commission=payload.min_commission,
        slippage_bps=payload.slippage_bps,
        stamp_duty=payload.stamp_duty,
        position_pct=payload.position_pct,
        allow_short=payload.allow_short,
        contract_multiplier=payload.contract_multiplier,
        margin_rate=payload.margin_rate,
        lot_size=payload.lot_size,
        tick_size=payload.tick_size,
        t_plus_one=payload.t_plus_one,
        price_limit_pct=payload.price_limit_pct,
        commission_per_lot=payload.commission_per_lot,
        close_today_commission_rate=payload.close_today_commission_rate,
        enforce_price_limit=payload.enforce_price_limit,
        engine="portfolio" if symbols else payload.engine,
        persist=True,
    )
