"""回测引擎。

三种实现：
1. ``DomesticEventEngine``：A 股 / 期货国内规则事件引擎，默认使用；
2. ``FastVectorEngine``：纯 pandas/numpy 的向量化撮合，毫秒级出结果，
   用于策略面板的即时预览与参数扫参；
3. ``NautilusEngine``：接入 NautilusTrader（同源支持外汇/贵金属/股票/期货，
   回测与实盘共用一套事件驱动内核），用于高保真撮合与实盘前验证。

三者输出同一个 ``BacktestResult`` 结构，前端无感切换。
"""

from __future__ import annotations

import math
import time
import traceback
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Protocol

import pandas as pd

from app.core.config import settings
from app.core.logging import logger
from app.schemas.backtest import BacktestMetrics, BacktestResult, EquityPoint, TradeRecord
from app.schemas.market import MarketKey, Period
from app.services.backtest.instruments import InstrumentSpec, resolve_instrument
from app.services.backtest.metrics import compute_metrics, max_drawdown


@dataclass(slots=True)
class BacktestConfig:
    """回测撮合与费用参数。"""

    market: MarketKey = MarketKey.A_SHARE
    symbol: str = "600519"
    period: Period = Period.D1
    initial_capital: float = 1_000_000.0
    commission_rate: float = 0.0003
    min_commission: float = 5.0
    slippage_bps: float = 1.0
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
    periods_per_year: int = settings.trading_days_per_year
    risk_free_rate: float = settings.risk_free_rate
    name: str = ""
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def round_trip_cost(self) -> float:
        """单边成本（手续费 + 滑点），用于向量化净值的近似扣减。"""
        return self.commission_rate + self.slippage_bps / 10_000.0


@dataclass(slots=True)
class _OpenPosition:
    direction: int
    quantity: float
    entry_price: float
    entry_index: int
    entry_time: str
    entry_date: str
    entry_fee: float
    entry_basis: float
    margin: float


def periods_per_year(period: Period) -> int:
    """按 K 线周期折算年化因子，避免分钟线沿用日线 252。"""
    return {
        Period.M1: 252 * 240,
        Period.M5: 252 * 48,
        Period.M15: 252 * 16,
        Period.M30: 252 * 8,
        Period.H1: 252 * 4,
        Period.D1: 252,
        Period.W1: 52,
        Period.MON1: 12,
    }[period]


class BacktestEngine(Protocol):
    name: str

    def run(self, frame: pd.DataFrame, signals: pd.Series, config: BacktestConfig) -> BacktestResult:
        ...


class FastVectorEngine:
    """向量化信号回测引擎。

    成交假设：
    - 第 t 根 K 线产生的信号在第 t 根收盘成交，第 t+1 根开始持有收益；
    - 收益按收盘价对收盘价计算，成本按换手比例从净值中扣除；
    - A 股默认按卖出金额收取印花税，可通过 stamp_duty 配置。
    """

    name = "fast"

    def run(self, frame: pd.DataFrame, signals: pd.Series, config: BacktestConfig) -> BacktestResult:
        started = time.perf_counter()
        logs: list[str] = []
        # 向量引擎没有逐标的工具解析，缺省按股票印花税口径；ETF 请用 domestic 引擎。
        if config.stamp_duty is None:
            config = replace(config, stamp_duty=0.0005)
        if frame.empty:
            return BacktestResult(
                name=config.name or f"{config.market.value}/{config.symbol}",
                status="failed",
                engine=self.name,
                market=config.market,
                symbol=config.symbol,
                period=config.period,
                error="K 线数据为空",
            )

        index = frame.index
        close = frame["close"].astype(float)
        positions = signals.reindex(index).fillna(0.0).clip(-1, 1)
        if not config.allow_short:
            positions = positions.clip(lower=0)
        # 目标仓位作用于下一根 K 线
        effective = positions.shift(1).fillna(0.0)

        bar_returns = close.pct_change().fillna(0.0)
        gross = effective * bar_returns

        delta = effective.diff().abs().fillna(effective.abs())
        cost_rate = delta * config.round_trip_cost
        # 卖出额外征收印花税
        sells = effective.diff().fillna(0.0).lt(0)
        cost_rate = cost_rate + sells.astype(float) * config.stamp_duty
        net = gross - cost_rate

        equity = (1.0 + net).cumprod() * config.initial_capital
        benchmark = (1.0 + bar_returns).cumprod() * config.initial_capital
        _, duration, drawdown = max_drawdown(equity)
        returns = net.copy()
        returns.attrs["benchmark_return"] = float(benchmark.iloc[-1] / config.initial_capital - 1.0)

        trades = self._extract_trades(frame, close, effective, config)
        total_commission = sum(float(item["commission"]) for item in trades)
        turnover = float(delta.sum())
        metrics = compute_metrics(
            equity,
            returns,
            trades,
            initial_capital=config.initial_capital,
            periods_per_year=config.periods_per_year,
            risk_free_rate=config.risk_free_rate,
            total_commission=total_commission,
            turnover=turnover,
        )

        eq_index = equity / config.initial_capital
        bm_index = benchmark / config.initial_capital
        curve = [
            EquityPoint(
                time=str(frame["time"].iloc[i]),
                equity=round(float(equity.iloc[i]), 2),
                benchmark=round(float(bm_index.iloc[i]), 6),
                drawdown=round(float(drawdown.iloc[i]), 6),
                position=round(float(effective.iloc[i]), 4),
            )
            for i in range(len(frame))
        ]
        logs.append(f"向量化回测完成：{len(frame)} 根 K 线，换手 {turnover:.2f}，最长回撤 {duration} 根")
        logs.append(f"净值 {eq_index.iloc[-1]:.4f}，基准 {bm_index.iloc[-1]:.4f}")

        return BacktestResult(
            name=config.name or f"{config.market.value}/{config.symbol}",
            status="success",
            engine=self.name,
            market=config.market,
            symbol=config.symbol,
            period=config.period,
            params=config.params,
            metrics=metrics,
            equity_curve=curve,
            trades=[TradeRecord(**item) for item in trades],
            logs=logs,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            created_at=datetime.now(),
        )

    # ------------------------------------------------------------------ 成交明细
    def _extract_trades(
        self,
        frame: pd.DataFrame,
        close: pd.Series,
        positions: pd.Series,
        config: BacktestConfig,
    ) -> list[dict[str, Any]]:
        trades: list[dict[str, Any]] = []
        open_index: int | None = None
        open_price = 0.0
        current = 0.0

        for i in range(len(positions)):
            target = float(positions.iloc[i])
            if target != current:
                price = float(close.iloc[i])
                if current != 0 and open_index is not None:
                    trades.append(
                        self._close_trade(
                            frame, close, trades, open_index, i, open_price, price, current, config
                        )
                    )
                if target != 0:
                    open_index = i
                    open_price = price
                else:
                    open_index = None
                current = target

        if current != 0 and open_index is not None:
            last = len(positions) - 1
            trades.append(
                self._close_trade(
                    frame, close, trades, open_index, last, open_price, float(close.iloc[last]), current, config
                )
            )
        return trades

    def _close_trade(
        self,
        frame: pd.DataFrame,
        close: pd.Series,
        existing: list[dict[str, Any]],
        open_index: int,
        close_index: int,
        open_price: float,
        close_price: float,
        position: float,
        config: BacktestConfig,
    ) -> dict[str, Any]:
        notional = config.initial_capital * config.position_pct
        size = notional / open_price if open_price else 0.0
        gross = (close_price - open_price) * size * (1 if position > 0 else -1)
        commission = max(abs(notional) * config.commission_rate, config.min_commission)
        commission += max(abs(size * close_price) * config.commission_rate, config.min_commission)
        commission += abs(size * close_price) * config.stamp_duty
        pnl = gross - commission
        return {
            "open_time": str(frame["time"].iloc[open_index]),
            "close_time": str(frame["time"].iloc[close_index]),
            "direction": "long" if position > 0 else "short",
            "open_price": round(open_price, 6),
            "close_price": round(close_price, 6),
            "size": round(size, 4),
            "pnl": round(pnl, 2),
            "return_pct": round(pnl / notional, 6) if notional else 0.0,
            "commission": round(commission, 2),
            "holding_bars": int(close_index - open_index),
            "exit_reason": "signal",
        }


class DomesticEventEngine:
    """A 股 / 国内期货事件回测。

    信号在 t 根 K 线产生，下一根 K 线开盘成交。账户按逐笔现金流和逐日盯市
    计算，支持 A 股手数、T+1、涨跌停、印花税，以及期货合约乘数、保证金、
    平今手续费和保证金不足强平。该引擎不处理模拟行情，数据真实性由 loader 保证。
    """

    name = "domestic"

    def run(self, frame: pd.DataFrame, signals: pd.Series, config: BacktestConfig) -> BacktestResult:
        started = time.perf_counter()
        if frame.empty:
            return BacktestResult(
                name=config.name or f"{config.market.value}/{config.symbol}",
                status="failed",
                engine=self.name,
                market=config.market,
                symbol=config.symbol,
                period=config.period,
                error="K 线数据为空",
            )

        spec = resolve_instrument(
            config.market,
            config.symbol,
            contract_multiplier=config.contract_multiplier,
            margin_rate=config.margin_rate,
            lot_size=config.lot_size,
            tick_size=config.tick_size,
            t_plus_one=config.t_plus_one,
            price_limit_pct=config.price_limit_pct,
            commission_rate=config.commission_rate,
            min_commission=config.min_commission,
            commission_per_lot=config.commission_per_lot,
            stamp_duty=config.stamp_duty,
            close_today_commission_rate=config.close_today_commission_rate,
        )

        positions = signals.reindex(frame.index).fillna(0.0).clip(-1, 1)
        cash = float(config.initial_capital)
        position: _OpenPosition | None = None
        blocked_direction = 0
        trades: list[dict[str, Any]] = []
        equity_values: list[float] = []
        exposure_values: list[float] = []
        logs: list[str] = []
        turnover = 0.0
        total_fees = 0.0
        prev_close = 0.0
        slip = config.slippage_bps / 10_000.0
        stop_loss = max(0.0, float(config.params.get("stop_loss_pct", config.params.get("stop_loss", 0.0)) or 0.0))
        take_profit = max(
            0.0, float(config.params.get("take_profit_pct", config.params.get("take_profit", 0.0)) or 0.0)
        )
        stopped_day: str | None = None

        for index in range(len(frame)):
            row = frame.iloc[index]
            trade_date = str(row["time"])[:10]
            open_price = float(row.get("open", 0.0) or 0.0)
            high_price = float(row.get("high", 0.0) or 0.0)
            low_price = float(row.get("low", 0.0) or 0.0)
            close_price = float(row["close"])
            volume = float(row.get("volume", 0.0) or 0.0)
            can_trade = open_price > 0 and close_price > 0 and volume > 0
            stopped = False

            target = self._target_position(positions.iloc[index - 1] if index > 0 else 0.0, config)
            if target == blocked_direction:
                target = 0
            elif target == 0:
                blocked_direction = 0

            if position is not None and target != position.direction:
                closed = self._close_position(
                    frame,
                    index,
                    open_price,
                    trade_date,
                    position,
                    spec,
                    config,
                    slip,
                    prev_close,
                    can_trade,
                    "signal",
                )
                if closed is not None:
                    trade, cash_delta, fee, notional = closed
                    cash += cash_delta
                    total_fees += fee
                    turnover += notional / config.initial_capital
                    trades.append(trade)
                    position = None

            # A 股 ETF/股票盘中止损止盈：同一根 K 线同时触发时按先止损处理。
            if (
                position is not None
                and can_trade
                and spec.market is MarketKey.A_SHARE
                and not spec.is_futures
                and (stop_loss > 0 or take_profit > 0)
            ):
                stop_price = position.entry_price * (1 - stop_loss) if stop_loss > 0 else None
                target_price = position.entry_price * (1 + take_profit) if take_profit > 0 else None
                fill_price = None
                reason = ""
                if stop_price is not None and low_price <= stop_price:
                    fill_price = min(open_price, stop_price)
                    reason = "stop_loss"
                elif target_price is not None and high_price >= target_price:
                    fill_price = max(open_price, target_price)
                    reason = "take_profit"
                if fill_price is not None:
                    closed = self._close_position(
                        frame,
                        index,
                        fill_price,
                        trade_date,
                        position,
                        spec,
                        config,
                        slip,
                        prev_close,
                        True,
                        reason,
                    )
                    if closed is not None:
                        trade, cash_delta, fee, notional = closed
                        cash += cash_delta
                        total_fees += fee
                        turnover += notional / config.initial_capital
                        trades.append(trade)
                        position = None
                        stopped = True
                        stopped_day = trade_date

            if (
                position is None
                and target != 0
                and can_trade
                and target != blocked_direction
                and not stopped
                and trade_date != stopped_day
            ):
                opened = self._open_position(
                    frame,
                    index,
                    open_price,
                    trade_date,
                    target,
                    cash,
                    spec,
                    config,
                    slip,
                    prev_close,
                )
                if opened is not None:
                    position, cash_delta, fee, notional = opened
                    cash += cash_delta
                    total_fees += fee
                    turnover += notional / config.initial_capital

            equity = self._equity(cash, position, close_price, spec)
            margin = self._margin(position, close_price, spec)
            if position is not None and spec.is_futures and equity < margin:
                closed = self._close_position(
                    frame,
                    index,
                    close_price,
                    trade_date,
                    position,
                    spec,
                    config,
                    slip,
                    prev_close,
                    True,
                    "margin_call",
                )
                if closed is not None:
                    trade, cash_delta, fee, notional = closed
                    cash += cash_delta
                    total_fees += fee
                    turnover += notional / config.initial_capital
                    trades.append(trade)
                    blocked_direction = position.direction
                    logs.append(f"{trade_date} 保证金不足，已强制平仓")
                    position = None
                    equity = cash

            equity_values.append(max(0.0, equity))
            exposure_values.append(self._exposure(position, close_price, equity, spec))
            prev_close = close_price

        if position is not None:
            last_index = len(frame) - 1
            last = frame.iloc[last_index]
            closed = self._close_position(
                frame,
                last_index,
                float(last["close"]),
                str(last["time"])[:10],
                position,
                spec,
                config,
                slip,
                prev_close,
                True,
                "end_of_data",
            )
            if closed is not None:
                trade, cash_delta, fee, notional = closed
                cash += cash_delta
                total_fees += fee
                turnover += notional / config.initial_capital
                trades.append(trade)
                equity_values[-1] = max(0.0, cash)
                exposure_values[-1] = 0.0

        equity = pd.Series(equity_values, index=frame.index, dtype="float64")
        returns = equity.pct_change().fillna(0.0)
        closes = frame["close"].astype(float)
        first_close = float(closes.iloc[0])
        benchmark = closes / first_close * config.initial_capital
        _, duration, drawdown = max_drawdown(equity)
        returns.attrs["benchmark_return"] = float(benchmark.iloc[-1] / config.initial_capital - 1.0)
        metrics = compute_metrics(
            equity,
            returns,
            trades,
            initial_capital=config.initial_capital,
            periods_per_year=config.periods_per_year,
            risk_free_rate=config.risk_free_rate,
            total_commission=total_fees,
            turnover=turnover,
        )
        curve = [
            EquityPoint(
                time=str(frame["time"].iloc[index]),
                equity=round(float(equity.iloc[index]), 2),
                benchmark=round(float(benchmark.iloc[index] / config.initial_capital), 6),
                drawdown=round(float(drawdown.iloc[index]), 6),
                position=round(float(exposure_values[index]), 4),
            )
            for index in range(len(frame))
        ]
        logs.insert(
            0,
            f"国内规则引擎：{spec.exchange} · 乘数 {spec.contract_multiplier:g} · "
            f"保证金率 {spec.margin_rate:.1%} · 手数 {spec.lot_size}",
        )
        logs.append(f"完成 {len(frame)} 根 K 线，成交 {len(trades)} 笔，费用 {total_fees:.2f}")
        return BacktestResult(
            name=config.name or f"{config.market.value}/{config.symbol}",
            status="success",
            engine=self.name,
            market=config.market,
            symbol=config.symbol,
            period=config.period,
            params=config.params,
            metrics=metrics,
            equity_curve=curve,
            trades=[TradeRecord(**item) for item in trades],
            logs=logs,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            created_at=datetime.now(),
        )

    @staticmethod
    def _target_position(raw: float, config: BacktestConfig) -> int:
        target = 1 if raw > 0.5 else -1 if raw < -0.5 else 0
        if target < 0 and not config.allow_short:
            return 0
        return target

    @staticmethod
    def _round_price(value: float, tick: float) -> float:
        if tick <= 0:
            return value
        return round(math.floor(value / tick + 0.5) * tick, 8)

    @staticmethod
    def _price_limits(
        prev_close: float, spec: InstrumentSpec, enabled: bool
    ) -> tuple[float | None, float | None]:
        if not enabled or spec.price_limit_pct is None or prev_close <= 0:
            return None, None
        return (
            DomesticEventEngine._round_price(prev_close * (1 + spec.price_limit_pct), spec.tick_size),
            DomesticEventEngine._round_price(prev_close * (1 - spec.price_limit_pct), spec.tick_size),
        )

    def _blocked_by_limit(
        self,
        side: int,
        price: float,
        prev_close: float,
        spec: InstrumentSpec,
        config: BacktestConfig,
    ) -> bool:
        limit_up, limit_down = self._price_limits(prev_close, spec, config.enforce_price_limit)
        if side > 0 and limit_up is not None:
            return price >= limit_up - spec.tick_size / 2
        if side < 0 and limit_down is not None:
            return price <= limit_down + spec.tick_size / 2
        return False

    @staticmethod
    def _fee(
        price: float,
        quantity: float,
        spec: InstrumentSpec,
        *,
        sell: bool = False,
        close_today: bool = False,
    ) -> float:
        notional = abs(price * quantity * spec.contract_multiplier)
        fee = max(notional * spec.commission_rate, spec.min_commission)
        fee += quantity * spec.commission_per_lot
        if close_today:
            fee += notional * spec.close_today_commission_rate
        if sell and spec.market is MarketKey.A_SHARE:
            fee += notional * spec.stamp_duty
        return max(0.0, fee)

    def _open_position(
        self,
        frame: pd.DataFrame,
        index: int,
        open_price: float,
        trade_date: str,
        direction: int,
        cash: float,
        spec: InstrumentSpec,
        config: BacktestConfig,
        slip: float,
        prev_close: float,
    ) -> tuple[_OpenPosition, float, float, float] | None:
        if self._blocked_by_limit(direction, open_price, prev_close, spec, config):
            return None
        fill = self._round_price(open_price * (1 + direction * slip), spec.tick_size)
        if fill <= 0:
            return None
        if spec.is_futures:
            margin_per_lot = fill * spec.contract_multiplier * spec.margin_rate
            budget = max(0.0, cash) * config.position_pct
            quantity = math.floor(budget / margin_per_lot) if margin_per_lot > 0 else 0
            quantity = math.floor(quantity / spec.lot_size) * spec.lot_size
        else:
            budget = max(0.0, cash) * config.position_pct
            quantity = math.floor(budget / (fill * spec.lot_size)) * spec.lot_size
        if quantity <= 0:
            return None

        notional = fill * quantity * spec.contract_multiplier
        fee = self._fee(fill, quantity, spec)
        margin = notional * spec.margin_rate if spec.is_futures else notional
        cash_delta = -notional - fee if not spec.is_futures else -fee
        position = _OpenPosition(
            direction=direction,
            quantity=float(quantity),
            entry_price=fill,
            entry_index=index,
            entry_time=str(frame["time"].iloc[index]),
            entry_date=trade_date,
            entry_fee=fee,
            entry_basis=margin if spec.is_futures else notional,
            margin=margin,
        )
        return position, cash_delta, fee, notional

    def _close_position(
        self,
        frame: pd.DataFrame,
        index: int,
        market_price: float,
        trade_date: str,
        position: _OpenPosition,
        spec: InstrumentSpec,
        config: BacktestConfig,
        slip: float,
        prev_close: float,
        can_trade: bool,
        reason: str,
    ) -> tuple[dict[str, Any], float, float, float] | None:
        if not can_trade or market_price <= 0:
            return None
        if (
            spec.t_plus_one
            and spec.market is MarketKey.A_SHARE
            and trade_date <= position.entry_date
        ):
            return None
        side = -position.direction
        if self._blocked_by_limit(side, market_price, prev_close, spec, config):
            return None

        fill = self._round_price(market_price * (1 + side * slip), spec.tick_size)
        close_today = spec.is_futures and trade_date == position.entry_date
        fee = self._fee(
            fill,
            position.quantity,
            spec,
            sell=position.direction > 0,
            close_today=close_today,
        )
        gross = (
            (fill - position.entry_price)
            * position.quantity
            * spec.contract_multiplier
            * position.direction
        )
        total_fee = position.entry_fee + fee
        pnl = gross - total_fee
        cash_delta = gross - fee if spec.is_futures else fill * position.quantity - fee
        notional = fill * position.quantity * spec.contract_multiplier
        trade = {
            "open_time": position.entry_time,
            "close_time": str(frame["time"].iloc[index]),
            "direction": "long" if position.direction > 0 else "short",
            "open_price": round(position.entry_price, 6),
            "close_price": round(fill, 6),
            "size": round(position.quantity, 4),
            "pnl": round(pnl, 2),
            "return_pct": round(pnl / position.entry_basis, 6) if position.entry_basis else 0.0,
            "commission": round(total_fee, 2),
            "holding_bars": int(index - position.entry_index),
            "exit_reason": reason,
        }
        return trade, cash_delta, fee, notional

    @staticmethod
    def _equity(cash: float, position: _OpenPosition | None, close_price: float, spec: InstrumentSpec) -> float:
        if position is None:
            return cash
        if spec.is_futures:
            unrealized = (
                (close_price - position.entry_price)
                * position.quantity
                * spec.contract_multiplier
                * position.direction
            )
            return cash + unrealized
        return cash + position.quantity * close_price

    @staticmethod
    def _margin(position: _OpenPosition | None, close_price: float, spec: InstrumentSpec) -> float:
        if position is None or not spec.is_futures:
            return 0.0
        return position.quantity * close_price * spec.contract_multiplier * spec.margin_rate

    @staticmethod
    def _exposure(
        position: _OpenPosition | None, close_price: float, equity: float, spec: InstrumentSpec
    ) -> float:
        if position is None or equity <= 0:
            return 0.0
        notional = position.quantity * close_price * spec.contract_multiplier
        return position.direction * notional / equity


class NautilusEngine:
    """NautilusTrader 适配引擎（回测与实盘同源）。

    NautilusTrader 提供事件驱动的撮合内核，可对接 IB / OANDA 等适配器。
    国内 A 股 / CTP 需要社区适配器，当前平台未内置。
    未安装可选依赖时，本引擎会抛出明确异常，由 ``get_engine`` 决定是否降级。
    """

    name = "nautilus"

    @staticmethod
    def is_available() -> bool:
        try:
            import nautilus_trader  # noqa: F401, PLC0415
        except Exception:  # noqa: BLE001 - 依赖缺失或依赖自身导入失败都算不可用
            return False
        return True

    def run(self, frame: pd.DataFrame, signals: pd.Series, config: BacktestConfig) -> BacktestResult:
        if not self.is_available():
            raise RuntimeError(
                "NautilusTrader 未安装。请执行 `uv sync --extra nautilus` 后重试，"
                "或改用 engine='domestic' / engine='fast'。"
            )
        # 真实接入点：把 frame 写入 ParquetDataCatalog → BacktestEngine.run()
        # 参考 docs/framework-selection.md 的接入清单。
        try:  # pragma: no cover - 依赖可选包，单元测试不覆盖
            from app.services.backtest.nautilus_adapter import run_with_nautilus

            return run_with_nautilus(frame, signals, config)
        except ImportError as exc:  # pragma: no cover
            logger.warning("Nautilus 适配器尚未就绪：{}", exc)
            raise RuntimeError(
                "NautilusTrader 适配器尚未完成接线，请使用 engine='domestic' 或 engine='fast'。"
                "接入步骤见 docs/framework-selection.md。"
            ) from exc


_ENGINES: dict[str, BacktestEngine] = {
    "domestic": DomesticEventEngine(),
    "fast": FastVectorEngine(),
    "nautilus": NautilusEngine(),
}

#: 回退提示每个进程只写一次完整日志，避免每个回测请求刷屏
_FALLBACK_LOGGED: set[str] = set()


def _log_fallback(requested: str, message: str) -> None:
    if requested in _FALLBACK_LOGGED:
        logger.debug("{}（同上，已提示过）", message)
        return
    _FALLBACK_LOGGED.add(requested)
    logger.warning("{}", message)


def get_engine(name: str | None = None, *, allow_fallback: bool = True) -> tuple[BacktestEngine, list[str]]:
    """按名称获取引擎，返回 (引擎, 提示日志)。

    回退会在两处留痕：返回的 logs（写进回测结果与 ``backtest_runs.logs``，
    前端「回测结果」日志区可见）和 loguru 日志（``logs/backend.*.log``）。
    """
    requested = (name or settings.backtest_engine).lower()
    logs: list[str] = []
    engine = _ENGINES.get(requested)
    if engine is None:
        message = (
            f"未知回测引擎 {requested}，已回退到 domestic 国内规则引擎"
            "（可选：domestic / fast / nautilus）"
        )
        logs.append(message)
        _log_fallback(requested, message)
        engine = _ENGINES["domestic"]
    elif isinstance(engine, NautilusEngine) and not engine.is_available():
        if allow_fallback:
            message = (
                "NautilusTrader 未安装，已自动回退到 domestic 国内规则引擎"
                "（安装后可用：uv sync --extra nautilus）"
            )
            logs.append(message)
            _log_fallback(requested, message)
            engine = _ENGINES["domestic"]
        else:
            logs.append("NautilusTrader 未安装")
    return engine, logs


def safe_run(
    engine: BacktestEngine, frame: pd.DataFrame, signals: pd.Series, config: BacktestConfig
) -> BacktestResult:
    """统一捕获引擎异常，保证 API 始终返回结构化结果。"""
    try:
        return engine.run(frame, signals, config)
    except Exception as exc:  # noqa: BLE001
        logger.exception("回测执行失败")
        return BacktestResult(
            name=config.name or f"{config.market.value}/{config.symbol}",
            status="failed",
            engine=engine.name,
            market=config.market,
            symbol=config.symbol,
            period=config.period,
            params=config.params,
            metrics=BacktestMetrics(initial_capital=config.initial_capital),
            error=f"{type(exc).__name__}: {exc}",
            logs=[line for line in traceback.format_exc().splitlines() if line.strip()][-8:],
            created_at=datetime.now(),
        )
