"""仿真策略求值与独立的订单 / 头寸 / 权益账本。"""

from __future__ import annotations

import asyncio
import math
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import cache
from app.core.config import settings
from app.db.models import (
    SimulationAccount,
    SimulationEquityPoint,
    SimulationLog,
    SimulationOrder,
    SimulationPosition,
    SimulationSignal,
)
from app.schemas.market import MarketKey, Period
from app.schemas.simulation import SimulationExecutionConfig
from app.services.backtest.instruments import InstrumentSpec, resolve_instrument
from app.services.backtest.loader import load_bars, load_portfolio_frames
from app.services.market.auction import AuctionSnapshot, AuctionSnapshotError, auction_service
from app.services.market.catalog import find_symbol
from app.services.market.service import market_service
from app.services.market.symbols import symbol_cache
from app.services.simulation.signal_push import derive_action, sign, summarize_actions
from app.services.strategy.runtime import StrategyError, StrategyNamespace, strategy_runtime


class SimulationExecutionError(RuntimeError):
    """仿真求值或撮合失败。"""


@dataclass(frozen=True, slots=True)
class PaperInstrument:
    market: MarketKey
    multiplier: float
    margin_rate: float
    lot_size: int
    tick_size: float
    commission_rate: float
    min_commission: float
    stamp_duty: float
    commission_per_lot: float
    close_today_commission_rate: float

    @property
    def is_futures(self) -> bool:
        return self.market is MarketKey.FUTURES


@dataclass(slots=True)
class TargetPlan:
    targets: dict[str, float]
    prices: dict[str, float]
    signal_time: str
    market_time: str
    source: str
    auction: dict[str, dict[str, Any]] = field(default_factory=dict)


def _execution(account: SimulationAccount) -> SimulationExecutionConfig:
    return SimulationExecutionConfig.model_validate(account.execution or {})


def _adjust(market: MarketKey) -> str:
    return (
        "qfq"
        if market in (MarketKey.A_SHARE, MarketKey.US_STOCK, MarketKey.HK_STOCK)
        else "none"
    )


def _has_portfolio(namespace: StrategyNamespace) -> bool:
    if namespace.strategy_cls is not None and callable(
        getattr(namespace.strategy_cls, "evaluate_portfolio_weights", None)
    ):
        return True
    return callable(namespace.globals.get("generate_portfolio_weights"))


def _auction_signal_time(snapshot: AuctionSnapshot) -> str:
    return f"{snapshot.trade_date}T09:25:00+08:00"


def _with_auction_bar(frame: pd.DataFrame, snapshot: AuctionSnapshot) -> pd.DataFrame:
    """Replace any same-day bar with an auction-only OHLCV bar."""
    if frame.empty:
        return frame
    data = frame.copy()
    dates = pd.to_datetime(data["time"]).dt.normalize()
    trade_date = pd.Timestamp(snapshot.trade_date)
    data = data[dates < trade_date]
    row = {
        # Match the platform's existing daily-bar string shape.  Strategy
        # sandboxes normalize this to a date; timezone text in a mixed series
        # breaks older pandas parsing paths.
        "time": f"{snapshot.trade_date}T15:00",
        "open": snapshot.auction_price,
        "high": max(snapshot.pre_close_price, snapshot.auction_price),
        "low": min(snapshot.pre_close_price, snapshot.auction_price),
        "close": snapshot.auction_price,
        "volume": snapshot.auction_volume,
        "amount": snapshot.auction_amount,
        "open_interest": 0.0,
    }
    return pd.concat([data, pd.DataFrame([row])], ignore_index=True)


def _with_neutral_market_date(
    frame: pd.DataFrame,
    snapshot: AuctionSnapshot,
) -> pd.DataFrame:
    """Keep the benchmark on the auction date without fabricating an index auction."""
    if frame.empty:
        return frame
    data = frame.copy()
    dates = pd.to_datetime(data["time"]).dt.normalize()
    trade_date = pd.Timestamp(snapshot.trade_date)
    data = data[dates < trade_date]
    if data.empty:
        return frame
    last = data.iloc[-1]
    row = {
        "time": f"{snapshot.trade_date}T15:00",
        "open": float(last["close"]),
        "high": float(last["close"]),
        "low": float(last["close"]),
        "close": float(last["close"]),
        "volume": float(last.get("volume", 0.0) or 0.0),
        "amount": float(last.get("amount", 0.0) or 0.0),
        "open_interest": 0.0,
    }
    return pd.concat([data, pd.DataFrame([row])], ignore_index=True)


def _round_lot(quantity: float, lot_size: int) -> float:
    sign = -1 if quantity < 0 else 1
    size = max(1, int(lot_size))
    return sign * math.floor(abs(quantity) / size) * size


def _round_price(value: float, tick: float) -> float:
    return round(math.floor(value / tick + 0.5) * tick, 8) if tick > 0 else value


def _instrument(
    account: SimulationAccount,
    symbol: str,
    execution: SimulationExecutionConfig,
    price: float,
) -> PaperInstrument:
    market = MarketKey(account.market)
    if market in (MarketKey.A_SHARE, MarketKey.FUTURES):
        spec: InstrumentSpec = resolve_instrument(
            market,
            symbol,
            contract_multiplier=execution.contract_multiplier,
            margin_rate=execution.margin_rate,
            lot_size=execution.lot_size,
            tick_size=execution.tick_size,
            commission_rate=execution.commission_rate,
            min_commission=execution.min_commission,
            stamp_duty=execution.stamp_duty,
            commission_per_lot=execution.commission_per_lot,
            close_today_commission_rate=execution.close_today_commission_rate,
        )
        return PaperInstrument(
            market=market,
            multiplier=spec.contract_multiplier,
            margin_rate=spec.margin_rate,
            lot_size=spec.lot_size,
            tick_size=spec.tick_size,
            commission_rate=spec.commission_rate,
            min_commission=spec.min_commission,
            stamp_duty=spec.stamp_duty,
            commission_per_lot=spec.commission_per_lot,
            close_today_commission_rate=spec.close_today_commission_rate,
        )
    # 外汇 / 贵金属 / 美股 / 港股使用简化现金账户规则。
    tick = execution.tick_size or (0.0001 if price < 10 else 0.01)
    return PaperInstrument(
        market=market,
        multiplier=execution.contract_multiplier or 1.0,
        margin_rate=0.0,
        lot_size=execution.lot_size or 1,
        tick_size=tick,
        commission_rate=execution.commission_rate
        if execution.commission_rate is not None
        else settings.default_commission_rate,
        min_commission=execution.min_commission
        if execution.min_commission is not None
        else 0.0,
        stamp_duty=0.0,
        commission_per_lot=execution.commission_per_lot,
        close_today_commission_rate=execution.close_today_commission_rate,
    )


def _fee(
    instrument: PaperInstrument,
    quantity: float,
    price: float,
    *,
    sell: bool,
) -> float:
    notional = abs(quantity * price * instrument.multiplier)
    value = max(notional * instrument.commission_rate, instrument.min_commission)
    value += abs(quantity) * instrument.commission_per_lot
    if sell and instrument.market is MarketKey.A_SHARE:
        value += notional * instrument.stamp_duty
    return round(max(0.0, value), 8)


class SimulationEngine:
    """把策略最新目标转换为仿真调仓，并维护独立账本。"""

    async def probe_time(self, account: SimulationAccount) -> str:
        execution = _execution(account)
        market = MarketKey(account.market)
        symbols = execution.symbols or [account.symbol]
        symbol = next((item for item in symbols if item), account.symbol)
        if not symbol:
            return ""
        if market is MarketKey.A_SHARE:
            try:
                snapshots = await auction_service.fetch([symbol], stage="final")
            except AuctionSnapshotError as exc:
                raise SimulationExecutionError(str(exc)) from exc
            snapshot = snapshots.get(symbol)
            if snapshot is None:
                raise SimulationExecutionError(f"Fuyao 集合竞价快照缺少 {symbol}")
            return _auction_signal_time(snapshot)
        response = await market_service.kline(
            market,
            symbol,
            Period(account.period),
            limit=2,
            adjust=_adjust(market),
            allow_simulated=True,
        )
        return response.bars[-1].time if response.bars else ""

    async def refresh_market_data(self, account: SimulationAccount) -> int:
        """失效本账户相关行情缓存，确保本轮读到上游最新数据。

        行情中心默认带 TTL（K 线 60 秒、快照 3 秒），仅靠定时唤醒可能命中
        旧缓存而跳过重算。这里按标签精确清理，不影响其它账户的缓存。
        """
        execution = _execution(account)
        market = MarketKey(account.market)
        period = Period(account.period)
        adjust = _adjust(market)
        symbols = [account.symbol, *execution.symbols]
        if market is MarketKey.A_SHARE:
            symbols.append("000300")
        tags: set[str] = set()
        for symbol in dict.fromkeys(item for item in symbols if item):
            tags.add(f"dataset:{market.value}:{symbol}:{period.value}:{adjust}")
            tags.add(f"quote:{market.value}:{symbol}")
            if market is MarketKey.A_SHARE:
                # 组合策略与基准固定使用 A 股日线前复权。
                tags.add(f"dataset:a_share:{symbol}:1d:qfq")
                tags.add(f"quote:a_share:{symbol}")
        return cache.invalidate_tags(tags)

    async def evaluate(self, account: SimulationAccount) -> TargetPlan:
        execution = _execution(account)
        market = MarketKey(account.market)
        period = Period(account.period)
        try:
            namespace = await asyncio.to_thread(
                strategy_runtime.load, account.code_snapshot, use_cache=True
            )
        except StrategyError as exc:
            raise SimulationExecutionError(f"策略加载失败：{exc}") from exc
        params = dict(account.params or {})
        if _has_portfolio(namespace):
            symbols = execution.symbols or list(params.get("universe") or [])
            symbols = list(dict.fromkeys(str(item) for item in symbols if str(item).strip()))
            if not symbols:
                raise SimulationExecutionError("组合策略没有候选池 symbols / universe")
            auctions: dict[str, AuctionSnapshot] = {}
            if market is MarketKey.A_SHARE:
                try:
                    auctions = await auction_service.fetch(symbols, stage="final")
                except AuctionSnapshotError as exc:
                    raise SimulationExecutionError(str(exc)) from exc
                symbols = [symbol for symbol in symbols if symbol in auctions]
                if not symbols:
                    raise SimulationExecutionError(
                        "Fuyao 集合竞价快照没有返回任何候选标的"
                    )
            frames, market_frame, sources = await load_portfolio_frames(
                symbols,
                start=None,
                end=None,
                limit=max(execution.history_bars, 800),
            )
            if auctions:
                frames = {
                    symbol: _with_auction_bar(frame, auctions[symbol])
                    for symbol, frame in frames.items()
                    if symbol in auctions
                }
                signal_snapshot = max(auctions.values(), key=lambda item: item.timestamp_ms)
                market_frame = _with_neutral_market_date(market_frame, signal_snapshot)
            weights, namespace = await asyncio.wait_for(
                asyncio.to_thread(
                    strategy_runtime.generate_portfolio_weights,
                    account.code_snapshot,
                    frames,
                    market_frame,
                    params,
                    use_cache=True,
                ),
                timeout=settings.strategy_exec_timeout,
            )
            latest = weights.iloc[-1] if not weights.empty else pd.Series(dtype="float64")
            targets = {
                symbol: max(0.0, min(1.0, float(latest.get(symbol, 0.0))))
                for symbol in symbols
                if symbol in frames
            }
            if auctions:
                prices = {
                    symbol: auction.auction_price
                    for symbol, auction in auctions.items()
                    if symbol in targets
                }
                signal_time = _auction_signal_time(signal_snapshot)
                auction_source = "auction:fuyao:final"
            else:
                prices = {
                    symbol: float(frame["close"].iloc[-1])
                    for symbol, frame in frames.items()
                    if not frame.empty
                }
                signal_time = (
                    str(market_frame["time"].iloc[-1])
                    if not market_frame.empty
                    else datetime.now().isoformat(timespec="seconds")
                )
                auction_source = ""
            history_source = f"portfolio:{','.join(sorted(set(sources.values())))}"
            source = ";".join(item for item in (history_source, auction_source) if item)
            return TargetPlan(
                targets,
                prices,
                signal_time,
                signal_time,
                source,
                auction={symbol: item.to_dict() for symbol, item in auctions.items()},
            )

        frame, response = await load_bars(
            market,
            account.symbol,
            period,
            limit=execution.history_bars,
            adjust=_adjust(market),
        )
        snapshot: AuctionSnapshot | None = None
        if market is MarketKey.A_SHARE:
            try:
                snapshots = await auction_service.fetch([account.symbol], stage="final")
            except AuctionSnapshotError as exc:
                raise SimulationExecutionError(str(exc)) from exc
            snapshot = snapshots.get(account.symbol)
            if snapshot is None:
                raise SimulationExecutionError(
                    f"Fuyao 集合竞价快照缺少 {account.symbol}"
                )
            frame = _with_auction_bar(frame, snapshot)
        if strategy_runtime.has_weights(namespace):
            values, namespace = await asyncio.wait_for(
                asyncio.to_thread(
                    strategy_runtime.generate_weights,
                    account.code_snapshot,
                    frame,
                    params,
                    use_cache=True,
                ),
                timeout=settings.strategy_exec_timeout,
            )
            target = max(0.0, min(1.0, float(values.iloc[-1])))
        else:
            values, namespace = await asyncio.wait_for(
                asyncio.to_thread(
                    strategy_runtime.generate_signals,
                    account.code_snapshot,
                    frame,
                    params,
                    use_cache=True,
                ),
                timeout=settings.strategy_exec_timeout,
            )
            target = float(values.iloc[-1])
        if target < 0 and not execution.allow_short:
            target = 0.0
        signal_time = (
            _auction_signal_time(snapshot)
            if snapshot is not None
            else str(frame["time"].iloc[-1])
        )
        source = (
            f"history:{response.source};auction:fuyao:final"
            if snapshot is not None
            else response.source
        )
        return TargetPlan(
            targets={account.symbol: target},
            prices={
                account.symbol: (
                    snapshot.auction_price
                    if snapshot is not None
                    else float(frame["close"].iloc[-1])
                )
            },
            signal_time=signal_time,
            market_time=signal_time,
            source=source,
            auction=(
                {account.symbol: snapshot.to_dict()}
                if snapshot is not None
                else {}
            ),
        )

    async def _quotes(
        self,
        account: SimulationAccount,
        symbols: list[str],
        fallback: dict[str, float],
    ) -> dict[str, float]:
        market = MarketKey(account.market)
        semaphore = asyncio.Semaphore(6)

        async def one(symbol: str) -> tuple[str, float]:
            async with semaphore:
                try:
                    quote = await market_service.quote(market, symbol)
                    if quote.price > 0:
                        return symbol, float(quote.price)
                except Exception:  # noqa: BLE001 - 单个品种取价失败不阻塞账户
                    pass
            return symbol, float(fallback.get(symbol, 0.0))

        rows = await asyncio.gather(*(one(symbol) for symbol in symbols))
        return dict(rows)

    async def _mark_positions(
        self,
        session: AsyncSession,
        account: SimulationAccount,
        prices: dict[str, float],
    ) -> tuple[list[SimulationPosition], float]:
        positions = list(
            (
                await session.execute(
                    select(SimulationPosition).where(
                        SimulationPosition.simulation_id == account.id
                    )
                )
            )
            .scalars()
            .all()
        )
        missing = [item.symbol for item in positions if prices.get(item.symbol, 0.0) <= 0]
        if missing:
            fetched = await self._quotes(
                account,
                missing,
                {item.symbol: item.last_price for item in positions},
            )
            prices.update(fetched)

        market = MarketKey(account.market)
        execution = _execution(account)
        gross = 0.0
        signed = 0.0
        unrealized = 0.0
        margin = 0.0
        for position in positions:
            last = prices.get(position.symbol) or position.last_price
            if last <= 0:
                continue
            instrument = _instrument(account, position.symbol, execution, last)
            position.last_price = last
            position.market_value = round(
                position.quantity * last * instrument.multiplier, 8
            )
            position.unrealized_pnl = round(
                (last - position.avg_price)
                * position.quantity
                * instrument.multiplier,
                8,
            )
            gross += abs(position.market_value)
            signed += position.market_value
            unrealized += position.unrealized_pnl
            if market is MarketKey.FUTURES:
                margin += (
                    abs(position.quantity)
                    * last
                    * instrument.multiplier
                    * instrument.margin_rate
                )
        try:
            names = symbol_cache.name_map(
                market,
                sorted({position.symbol for position in positions}),
            )
        except Exception:  # noqa: BLE001 - 名称补全失败不应阻断盯市
            names = {}
        for position in positions:
            resolved = names.get(position.symbol, "")
            if resolved and (not position.name or position.name == position.symbol):
                position.name = resolved
        account.position_value = round(gross, 2)
        account.margin_used = round(margin, 2)
        account.unrealized_pnl = round(unrealized, 2)
        account.equity = round(
            account.cash + unrealized
            if market is MarketKey.FUTURES
            else account.cash + signed,
            2,
        )
        return positions, signed

    async def mark(
        self,
        session: AsyncSession,
        account: SimulationAccount,
        *,
        force_snapshot: bool = False,
    ) -> None:
        await self._mark_positions(session, account, {})
        await self._snapshot(session, account, force=force_snapshot)

    async def mark_if_due(
        self,
        session: AsyncSession,
        account: SimulationAccount,
        *,
        interval_seconds: int,
        force: bool = False,
    ) -> bool:
        """按指定周期刷新持仓市值与损益，避免空闲账户每次轮询都重新取价。"""
        latest_at = await session.scalar(
            select(SimulationEquityPoint.created_at)
            .where(SimulationEquityPoint.simulation_id == account.id)
            .order_by(SimulationEquityPoint.id.desc())
            .limit(1)
        )
        if (
            not force
            and latest_at is not None
            and (datetime.now() - latest_at).total_seconds()
            < max(30, int(interval_seconds))
        ):
            return False
        await self.mark(session, account, force_snapshot=True)
        return True

    async def execute(
        self,
        session: AsyncSession,
        account: SimulationAccount,
        plan: TargetPlan,
    ) -> list[SimulationOrder]:
        execution = _execution(account)
        market = MarketKey(account.market)
        all_symbols = list(
            dict.fromkeys(
                [
                    *plan.targets,
                    *(
                        item.symbol
                        for item in (
                            await session.execute(
                                select(SimulationPosition).where(
                                    SimulationPosition.simulation_id == account.id
                                )
                            )
                        )
                        .scalars()
                        .all()
                    ),
                ]
            )
        )
        auction_payload = dict(plan.auction)
        if market is MarketKey.A_SHARE:
            try:
                auctions = await auction_service.fetch(all_symbols, stage="final")
            except AuctionSnapshotError as exc:
                raise SimulationExecutionError(str(exc)) from exc
            missing = [symbol for symbol in all_symbols if symbol not in auctions]
            if missing:
                raise SimulationExecutionError(
                    "Fuyao 集合竞价快照缺少仿真标的：" + ", ".join(missing)
                )
            prices = {
                symbol: auctions[symbol].auction_price for symbol in all_symbols
            }
            auction_payload.update(
                {symbol: auctions[symbol].to_dict() for symbol in all_symbols}
            )
        else:
            prices = await self._quotes(account, all_symbols, plan.prices)
        positions, _ = await self._mark_positions(session, account, prices)
        by_symbol = {item.symbol: item for item in positions if item.quantity != 0}
        try:
            cached_names = symbol_cache.name_map(market, all_symbols)
        except Exception:  # noqa: BLE001 - 名称补全失败不应阻断撮合
            cached_names = {}
        display_names = {
            symbol: (
                str(auction_payload.get(symbol, {}).get("name") or "").strip()
                if str(auction_payload.get(symbol, {}).get("name") or "").strip()
                not in {"", symbol}
                else cached_names.get(symbol, "")
            )
            for symbol in all_symbols
        }
        trade_date = plan.signal_time[:10] or datetime.now().date().isoformat()

        # A 股 T+1：跨交易日才把上一日持仓转为可卖。
        for position in positions:
            if market is MarketKey.A_SHARE:
                if position.trade_date != trade_date:
                    position.available_quantity = position.quantity
                    position.trade_date = trade_date
            else:
                position.available_quantity = position.quantity

        desired_quantity: dict[str, float] = {}
        for symbol in all_symbols:
            weight = float(plan.targets.get(symbol, 0.0))
            price = prices.get(symbol, 0.0) or plan.prices.get(symbol, 0.0)
            if price <= 0:
                continue
            instrument = _instrument(account, symbol, execution, price)
            if market is MarketKey.FUTURES:
                # 期货按保证金预算折算手数，与 BacktestConfig.position_pct 口径一致：
                # 可用保证金 ≈ 账户资金 × position_pct，而不是合约名义价值。
                margin_per_lot = price * instrument.multiplier * max(
                    instrument.margin_rate, 1e-9
                )
                raw_quantity = (
                    max(0.0, account.cash) * execution.position_pct * weight
                ) / margin_per_lot
            else:
                desired_notional = (
                    account.notional_capital * weight * execution.position_pct
                )
                raw_quantity = desired_notional / (
                    price * instrument.multiplier
                )
            desired_quantity[symbol] = _round_lot(raw_quantity, instrument.lot_size)

        deltas: list[tuple[str, float]] = []
        for symbol in all_symbols:
            current = by_symbol[symbol].quantity if symbol in by_symbol else 0.0
            target = desired_quantity.get(symbol, 0.0)
            if target < 0 and not execution.allow_short:
                target = 0.0
            delta = target - current
            if abs(delta) < 1e-9:
                continue
            deltas.append((symbol, delta))
        deltas.sort(key=lambda item: 0 if item[1] < 0 else 1)

        created: list[SimulationOrder] = []
        for symbol, delta in deltas:
            price = prices.get(symbol, 0.0)
            if price <= 0:
                continue
            instrument = _instrument(account, symbol, execution, price)
            position = by_symbol.get(symbol)
            if delta < 0 and market is MarketKey.A_SHARE and position is not None:
                sellable = max(0.0, position.available_quantity)
                delta = -min(abs(delta), sellable)
                if abs(delta) < 1e-9:
                    rejected = self._rejected_order(
                        account,
                        symbol,
                        "sell",
                        abs(delta),
                        plan.signal_time,
                        "A 股 T+1：当日新开仓位暂不可卖",
                        plan.targets.get(symbol, 0.0),
                    )
                    session.add(rejected)
                    created.append(rejected)
                    continue
            side = "buy" if delta > 0 else "sell"
            fill = _round_price(price * (1 + (1 if delta > 0 else -1) * execution.slippage_bps / 10_000), instrument.tick_size)
            quantity = abs(delta)
            notional = quantity * fill * instrument.multiplier
            fee = _fee(instrument, quantity, fill, sell=delta < 0)

            if delta > 0:
                if market is MarketKey.FUTURES:
                    available = max(0.0, account.equity - account.margin_used)
                    required = (
                        notional * instrument.margin_rate + fee
                    )
                else:
                    available = max(0.0, account.cash)
                    required = notional + fee
                if required > available + 1e-9:
                    affordable = max(0.0, available - fee)
                    quantity = _round_lot(
                        affordable / max(fill * instrument.multiplier, 1e-12),
                        instrument.lot_size,
                    )
                    if quantity <= 0:
                        rejected = self._rejected_order(
                            account,
                            symbol,
                            side,
                            abs(delta),
                            plan.signal_time,
                            "可用资金 / 保证金不足",
                            plan.targets.get(symbol, 0.0),
                        )
                        session.add(rejected)
                        created.append(rejected)
                        continue
                    delta = quantity
                    notional = quantity * fill * instrument.multiplier
                    fee = _fee(instrument, quantity, fill, sell=False)

            position, realized_delta = await self._apply_fill(
                session,
                account,
                position,
                symbol,
                delta,
                fill,
                fee,
                instrument,
                trade_date,
                name=display_names.get(symbol, ""),
            )
            if position is not None:
                by_symbol[symbol] = position
            else:
                by_symbol.pop(symbol, None)
            order = SimulationOrder(
                simulation_id=account.id,
                order_ref=f"SIM-{uuid.uuid4().hex[:16].upper()}",
                symbol=symbol,
                name=(
                    (position.name if position is not None and position.name != symbol else "")
                    or display_names.get(symbol, "")
                    or (
                        find_symbol(market, symbol).name
                        if find_symbol(market, symbol)
                        else symbol
                    )
                ),
                side=side,
                quantity=quantity,
                order_type="market",
                status="filled",
                target_weight=float(plan.targets.get(symbol, 0.0)),
                requested_price=price,
                fill_price=fill,
                notional=round(notional, 8),
                fee=fee,
                realized_pnl=round(realized_delta, 8),
                signal_time=plan.signal_time,
                reason=f"目标权重 {plan.targets.get(symbol, 0.0):.4f}",
                created_at=datetime.now(),
                filled_at=datetime.now(),
            )
            session.add(order)
            created.append(order)
            session.add(
                SimulationLog(
                    simulation_id=account.id,
                    level="info",
                    message=(
                        f"{side.upper()} {symbol} {quantity:g} @ {fill:g}，"
                        f"费用 {fee:.2f}，已实现 {realized_delta:+.2f}"
                    ),
                )
            )

        await self._record_signal(
            session,
            account,
            plan,
            order_count=len(created),
            auction=auction_payload,
        )
        account.last_targets = {key: round(float(value), 6) for key, value in plan.targets.items()}
        account.last_signal_time = plan.signal_time
        account.last_market_time = plan.market_time
        account.last_run_at = datetime.now()
        account.next_run_at = datetime.now().replace(microsecond=0)
        account.last_error = ""
        await self._mark_positions(session, account, prices)
        await self._snapshot(session, account, force=True)
        session.add(
            SimulationLog(
                simulation_id=account.id,
                level="info",
                message=f"策略求值完成：{plan.source}，信号时间 {plan.signal_time}",
            )
        )
        return created

    @staticmethod
    def _normalized_values(values: dict[str, float]) -> dict[str, float]:
        return {
            str(key): round(float(value), 6)
            for key, value in values.items()
            if str(key).strip()
        }

    @classmethod
    def _targets_changed(
        cls,
        current: dict[str, float],
        previous: dict[str, float],
    ) -> bool:
        current_values = cls._normalized_values(current)
        previous_values = cls._normalized_values(previous)
        if not previous_values:
            return True
        keys = set(current_values) | set(previous_values)
        return any(
            abs(current_values.get(key, 0.0) - previous_values.get(key, 0.0)) > 1e-6
            for key in keys
        )

    async def _record_signal(
        self,
        session: AsyncSession,
        account: SimulationAccount,
        plan: TargetPlan,
        *,
        order_count: int,
        auction: dict[str, Any] | None = None,
    ) -> None:
        signal_time = plan.signal_time or plan.market_time
        if not signal_time:
            signal_time = datetime.now().isoformat(timespec="seconds")
        existing = await session.scalar(
            select(SimulationSignal.id).where(
                SimulationSignal.simulation_id == account.id,
                SimulationSignal.signal_time == signal_time,
            )
        )
        if existing is not None:
            return
        prior = dict(account.last_targets or {})
        actions = {
            symbol: derive_action(sign(prior.get(symbol, 0)), sign(target))
            for symbol, target in plan.targets.items()
        }
        # 组合账户的候选池可能有几百只，未选中的目标都是 0；信号表只保存
        # 真正有目标或刚被调出的标的，避免前端和推送里出现整页 0 目标。
        active_targets = {
            symbol: value
            for symbol, value in plan.targets.items()
            if abs(float(value)) > 1e-9
        }
        active_prices = {
            symbol: value
            for symbol, value in plan.prices.items()
            if symbol in active_targets
        }
        session.add(
            SimulationSignal(
                simulation_id=account.id,
                signal_time=signal_time,
                market_time=plan.market_time,
                source=plan.source,
                targets=self._normalized_values(active_targets),
                prices=self._normalized_values(active_prices),
                slot="bar",
                action=summarize_actions(actions) or ("flat" if not active_targets else ""),
                changed=self._targets_changed(plan.targets, account.last_targets),
                order_count=order_count,
            )
        )
        if auction:
            session.add(
                SimulationLog(
                    simulation_id=account.id,
                    level="info",
                    message=(
                        "Fuyao 集合竞价快照："
                        + ", ".join(sorted(str(symbol) for symbol in auction))
                    ),
                )
            )

    async def _apply_fill(
        self,
        session: AsyncSession,
        account: SimulationAccount,
        position: SimulationPosition | None,
        symbol: str,
        delta: float,
        fill: float,
        fee: float,
        instrument: PaperInstrument,
        trade_date: str,
        *,
        name: str = "",
    ) -> tuple[SimulationPosition | None, float]:
        old_q = float(position.quantity) if position else 0.0
        old_avg = float(position.avg_price) if position else 0.0
        old_available = float(position.available_quantity) if position else 0.0
        realized = 0.0
        new_q = old_q + delta
        new_avg = old_avg
        if old_q == 0 or (old_q > 0 and delta > 0) or (old_q < 0 and delta < 0):
            total_cost = old_avg * abs(old_q) + fill * abs(delta)
            new_avg = total_cost / abs(new_q) if new_q else 0.0
        elif old_q * new_q < 0:
            closed = min(abs(old_q), abs(delta))
            realized = (fill - old_avg) * closed * instrument.multiplier * (1 if old_q > 0 else -1)
            new_avg = fill
        elif abs(new_q) < 1e-9:
            realized = (fill - old_avg) * abs(delta) * instrument.multiplier * (1 if old_q > 0 else -1)
            new_avg = 0.0
        else:
            realized = (fill - old_avg) * abs(delta) * instrument.multiplier * (1 if old_q > 0 else -1)

        if instrument.market is MarketKey.FUTURES:
            account.cash += realized - fee
        else:
            account.cash -= delta * fill * instrument.multiplier
            account.cash -= fee
        account.realized_pnl += realized
        account.total_fees += fee

        available = old_available
        if instrument.market is MarketKey.A_SHARE:
            if delta < 0:
                available = max(0.0, available + delta)
            # 买入不增加当日可卖数量。
        else:
            available = new_q

        if abs(new_q) < 1e-9:
            if position is not None:
                await session.delete(position)
            return None, realized
        if position is None:
            known = find_symbol(MarketKey(account.market), symbol)
            display_name = (
                str(name or "").strip()
                or (known.name if known and known.name != symbol else "")
                or symbol
            )
            position = SimulationPosition(
                simulation_id=account.id,
                symbol=symbol,
                name=display_name,
                quantity=new_q,
                available_quantity=available,
                avg_price=fill,
                last_price=fill,
                market_value=new_q * fill * instrument.multiplier,
                realized_pnl=realized,
                unrealized_pnl=0.0,
                trade_date=trade_date,
                opened_at=datetime.now(),
            )
            session.add(position)
        else:
            if name and (not position.name or position.name == position.symbol):
                position.name = str(name).strip()
            position.quantity = new_q
            position.available_quantity = available
            position.avg_price = new_avg
            position.last_price = fill
            position.market_value = new_q * fill * instrument.multiplier
            position.realized_pnl += realized
            position.trade_date = trade_date
        return position, realized

    @staticmethod
    def _rejected_order(
        account: SimulationAccount,
        symbol: str,
        side: str,
        quantity: float,
        signal_time: str,
        error: str,
        target: float,
    ) -> SimulationOrder:
        return SimulationOrder(
            simulation_id=account.id,
            order_ref=f"SIM-{uuid.uuid4().hex[:16].upper()}",
            symbol=symbol,
            side=side,
            quantity=quantity,
            status="rejected",
            target_weight=target,
            signal_time=signal_time,
            reason=error,
            error=error,
            created_at=datetime.now(),
        )

    async def _snapshot(
        self,
        session: AsyncSession,
        account: SimulationAccount,
        *,
        force: bool = False,
    ) -> None:
        execution = _execution(account)
        latest = await session.scalar(
            select(SimulationEquityPoint)
            .where(SimulationEquityPoint.simulation_id == account.id)
            .order_by(SimulationEquityPoint.id.desc())
            .limit(1)
        )
        now = datetime.now()
        if (
            not force
            and latest is not None
            and (now - latest.created_at).total_seconds()
            < execution.snapshot_interval_seconds
        ):
            return
        session.add(
            SimulationEquityPoint(
                simulation_id=account.id,
                time=now.isoformat(timespec="seconds"),
                cash=round(account.cash, 2),
                equity=round(account.equity, 2),
                position_value=round(account.position_value, 2),
                margin_used=round(account.margin_used, 2),
                realized_pnl=round(account.realized_pnl, 2),
                unrealized_pnl=round(account.unrealized_pnl, 2),
                total_fees=round(account.total_fees, 2),
                exposure=round(account.position_value / account.equity, 6)
                if account.equity > 0
                else 0.0,
            )
        )


simulation_engine = SimulationEngine()
