"""多标的 A 股组合回测引擎。

策略在日线收盘后给出下一交易日目标权重；该引擎在下一交易日开盘调仓，
并独立执行止盈、止损、移动止损和最长持有期。未选中标的时保持现金。
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

import pandas as pd

from app.core.logging import logger
from app.schemas.backtest import BacktestResult, EquityPoint, TradeRecord
from app.schemas.market import MarketKey
from app.services.backtest.instruments import InstrumentSpec, resolve_instrument
from app.services.backtest.metrics import compute_metrics, max_drawdown

if TYPE_CHECKING:
    from app.services.backtest.engine import BacktestConfig


@dataclass(slots=True)
class _Holding:
    symbol: str
    name: str
    sector: str
    quantity: int
    entry_price: float
    entry_index: int
    entry_time: str
    entry_date: str
    entry_fee: float
    entry_basis: float
    high_water: float


class PortfolioEventEngine:
    """A 股候选池轮动 + 止盈止损组合回测。"""

    name = "portfolio"

    def run(
        self,
        frames: dict[str, pd.DataFrame],
        market_frame: pd.DataFrame,
        weights: pd.DataFrame,
        metadata: dict[str, dict[str, str]],
        config: BacktestConfig,
    ) -> BacktestResult:
        started = time.perf_counter()
        bars = {symbol: self._normalize(frame) for symbol, frame in frames.items() if not frame.empty}
        market = self._normalize(market_frame)
        dates = list(market.index)
        if not bars or not dates:
            return BacktestResult(
                name=config.name or "A股组合",
                status="failed",
                engine=self.name,
                market=config.market,
                symbol=config.symbol,
                period=config.period,
                error="组合行情为空",
            )

        target_frame = weights.copy()
        target_frame.index = pd.to_datetime(target_frame.index).normalize()
        target_frame = target_frame[~target_frame.index.duplicated(keep="last")]
        target = (
            target_frame.reindex(index=dates, columns=list(bars))
            .fillna(0.0)
            .shift(1)
            .fillna(0.0)
        )
        cash = float(config.initial_capital)
        holdings: dict[str, _Holding] = {}
        trades: list[dict[str, Any]] = []
        equity_values: list[float] = []
        exposures: list[float] = []
        logs: list[str] = []
        total_fees = 0.0
        turnover = 0.0
        cash_days = 0

        params = config.params
        take_profit = max(0.0, float(params.get("take_profit_pct", 0.12)))
        stop_loss = max(0.0, float(params.get("stop_loss_pct", 0.06)))
        trailing_stop = max(0.0, float(params.get("trailing_stop_pct", 0.08)))
        max_holding_days = max(1, int(params.get("max_holding_days", 20)))
        slip = config.slippage_bps / 10_000.0

        for index, date in enumerate(dates):
            desired = target.iloc[index]
            exited_today: set[str] = set()

            # 先处理信号退出和超时，释放现金后再买新目标。
            for symbol in list(holdings):
                bar = self._bar(bars[symbol], date)
                if bar is None:
                    continue
                holding = holdings[symbol]
                held_days = index - holding.entry_index
                if float(desired.get(symbol, 0.0)) <= 0:
                    reason = "signal"
                elif held_days >= max_holding_days:
                    reason = "timeout"
                else:
                    continue
                if not self._can_sell(holding, bar, config):
                    continue
                trade = self._close(
                    holding,
                    bar,
                    index,
                    float(bar["open"]),
                    reason,
                    bars[symbol],
                    date,
                    config,
                    slip,
                )
                if trade is None:
                    continue
                record, fee, notional = trade
                cash += holding.quantity * float(record["close_price"]) - fee
                total_fees += fee
                turnover += notional / config.initial_capital
                trades.append(record)
                exited_today.add(symbol)
                holdings.pop(symbol)

            # 开盘后可用当根高低价触发止盈止损。A 股 T+1 当日买入不强平。
            for symbol in list(holdings):
                holding = holdings[symbol]
                bar = self._bar(bars[symbol], date)
                if bar is None or not self._can_sell(holding, bar, config):
                    continue
                high = float(bar["high"])
                low = float(bar["low"])
                open_price = float(bar["open"])
                stop_price = holding.entry_price * (1 - stop_loss)
                profit_price = holding.entry_price * (1 + take_profit)
                trail_price = holding.high_water * (1 - trailing_stop)
                fill_raw: float | None = None
                reason = ""
                if stop_loss > 0 and low <= stop_price:
                    fill_raw = min(open_price, stop_price)
                    reason = "stop_loss"
                elif trailing_stop > 0 and low <= trail_price:
                    fill_raw = min(open_price, trail_price)
                    reason = "trailing_stop"
                elif take_profit > 0 and high >= profit_price:
                    fill_raw = max(open_price, profit_price)
                    reason = "take_profit"
                if fill_raw is None:
                    holding.high_water = max(holding.high_water, high)
                    continue
                trade = self._close(
                    holding,
                    bar,
                    index,
                    fill_raw,
                    reason,
                    bars[symbol],
                    date,
                    config,
                    slip,
                )
                if trade is None:
                    continue
                record, fee, notional = trade
                cash += holding.quantity * float(record["close_price"]) - fee
                total_fees += fee
                turnover += notional / config.initial_capital
                trades.append(record)
                exited_today.add(symbol)
                holdings.pop(symbol)

            # 按上一交易日收盘产生的目标权重，在本日开盘买入。
            open_value = cash
            for symbol, holding in holdings.items():
                bar = self._bar(bars[symbol], date)
                if bar is not None:
                    open_value += holding.quantity * float(bar["open"])
            ranked_targets = desired[desired > 0].sort_values(ascending=False)
            for symbol, weight in ranked_targets.items():
                if symbol in holdings or symbol in exited_today or symbol not in bars:
                    continue
                bar = self._bar(bars[symbol], date)
                if bar is None or float(bar["volume"]) <= 0:
                    continue
                meta = metadata.get(symbol, {})
                instrument = resolve_instrument(
                    MarketKey.A_SHARE,
                    symbol,
                    commission_rate=config.commission_rate,
                    min_commission=config.min_commission,
                    stamp_duty=config.stamp_duty,
                    tick_size=config.tick_size,
                    lot_size=config.lot_size,
                    t_plus_one=config.t_plus_one,
                )
                fill = self._fill_price(float(bar["open"]), 1, slip, instrument.tick_size)
                if self._limit_blocked(
                    fill,
                    float(bar["high"]),
                    float(bar["low"]),
                    self._prev_close(bars[symbol], date),
                    1,
                    config,
                    instrument,
                ):
                    continue
                budget = max(0.0, min(cash, open_value * float(weight) * config.position_pct))
                quantity = math.floor(budget / (fill * instrument.lot_size)) * instrument.lot_size
                if quantity <= 0:
                    continue
                notional = quantity * fill
                fee = max(notional * instrument.commission_rate, instrument.min_commission)
                if cash < notional + fee:
                    continue
                cash -= notional + fee
                total_fees += fee
                turnover += notional / config.initial_capital
                holdings[symbol] = _Holding(
                    symbol=symbol,
                    name=str(meta.get("name", symbol)),
                    sector=str(meta.get("sector", "未知板块")),
                    quantity=quantity,
                    entry_price=fill,
                    entry_index=index,
                    entry_time=str(bar["time"]),
                    entry_date=str(date.date()),
                    entry_fee=fee,
                    entry_basis=notional,
                    high_water=max(fill, float(bar["high"])),
                )

            close_value = cash
            for symbol, holding in holdings.items():
                bar = self._bar(bars[symbol], date)
                if bar is not None:
                    close_value += holding.quantity * float(bar["close"])
            equity_values.append(max(0.0, close_value))
            exposures.append((close_value - cash) / close_value if close_value > 0 else 0.0)
            if not holdings:
                cash_days += 1

        if holdings:
            last_date = dates[-1]
            for symbol in list(holdings):
                holding = holdings[symbol]
                bar = self._bar(bars[symbol], last_date)
                if bar is None:
                    continue
                trade = self._close(
                    holding,
                    bar,
                    len(dates) - 1,
                    float(bar["close"]),
                    "end",
                    bars[symbol],
                    last_date,
                    config,
                    slip,
                )
                if trade is None:
                    continue
                record, fee, notional = trade
                cash += holding.quantity * float(record["close_price"]) - fee
                total_fees += fee
                turnover += notional / config.initial_capital
                trades.append(record)
                holdings.pop(symbol)
            equity_values[-1] = max(0.0, cash)
            exposures[-1] = 0.0

        equity = pd.Series(equity_values, index=pd.Index(dates), dtype="float64")
        returns = equity.pct_change().fillna(0.0)
        market_close = market["close"].reindex(dates).ffill()
        benchmark = market_close / float(market_close.dropna().iloc[0]) * config.initial_capital
        returns.attrs["benchmark_return"] = float(benchmark.iloc[-1] / config.initial_capital - 1.0)
        _, duration, drawdown = max_drawdown(equity)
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
                time=str(dates[index]),
                equity=round(float(equity.iloc[index]), 2),
                benchmark=round(float(benchmark.iloc[index] / config.initial_capital), 6),
                drawdown=round(float(drawdown.iloc[index]), 6),
                position=round(float(exposures[index]), 4),
            )
            for index in range(len(dates))
        ]
        logs.extend(
            [
                f"组合候选池 {len(bars)} 只；成交 {len(trades)} 笔；空仓 {cash_days} 个交易日",
                f"止盈 {take_profit:.1%} / 止损 {stop_loss:.1%} / "
                f"移动止损 {trailing_stop:.1%} / 最长持有 {max_holding_days} 日",
            ]
        )
        logger.info("组合回测完成：{} 只候选，{} 笔成交，{} 天空仓", len(bars), len(trades), cash_days)
        return BacktestResult(
            name=config.name or f"{config.symbol} 组合策略",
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
    def _normalize(frame: pd.DataFrame) -> pd.DataFrame:
        data = frame.copy()
        data["date"] = pd.to_datetime(data["time"]).dt.normalize()
        data = data.drop_duplicates(subset=["date"], keep="last")
        return data.set_index("date").sort_index()

    @staticmethod
    def _bar(frame: pd.DataFrame, date: pd.Timestamp) -> pd.Series | None:
        if date not in frame.index:
            return None
        return frame.loc[date]

    @staticmethod
    def _prev_close(frame: pd.DataFrame, date: pd.Timestamp) -> float:
        previous = frame.index[frame.index < date]
        if len(previous) == 0:
            return 0.0
        return float(frame.loc[previous[-1], "close"])

    @staticmethod
    def _fill_price(raw: float, side: int, slip: float, tick: float) -> float:
        value = raw * (1 + side * slip)
        return round(math.floor(value / tick + 0.5) * tick, 8) if tick > 0 else value

    @staticmethod
    def _limit_blocked(
        price: float,
        high: float,
        low: float,
        prev_close: float,
        side: int,
        config: BacktestConfig,
        instrument: InstrumentSpec,
    ) -> bool:
        if not config.enforce_price_limit or instrument.price_limit_pct is None or prev_close <= 0:
            return False
        limit_up = round(prev_close * (1 + instrument.price_limit_pct), 2)
        limit_down = round(prev_close * (1 - instrument.price_limit_pct), 2)
        locked_limit = high == low
        if side > 0:
            return locked_limit and price >= limit_up - 0.001
        return locked_limit and price <= limit_down + 0.001

    def _can_sell(self, holding: _Holding, bar: pd.Series, config: BacktestConfig) -> bool:
        if float(bar["volume"]) <= 0:
            return False
        date = str(bar.name.date())
        return not (config.market is MarketKey.A_SHARE and date <= holding.entry_date)

    def _close(
        self,
        holding: _Holding,
        bar: pd.Series,
        index: int,
        raw_price: float,
        reason: str,
        stock_frame: pd.DataFrame,
        date: pd.Timestamp,
        config: BacktestConfig,
        slip: float,
    ) -> tuple[dict[str, Any], float, float] | None:
        instrument = resolve_instrument(
            MarketKey.A_SHARE,
            holding.symbol,
            commission_rate=config.commission_rate,
            min_commission=config.min_commission,
            stamp_duty=config.stamp_duty,
            tick_size=config.tick_size,
            lot_size=config.lot_size,
            t_plus_one=config.t_plus_one,
        )
        prev_close = self._prev_close(stock_frame, date)
        if self._limit_blocked(
            raw_price,
            float(bar["high"]),
            float(bar["low"]),
            prev_close,
            -1,
            config,
            instrument,
        ):
            return None
        fill = self._fill_price(raw_price, -1, slip, instrument.tick_size)
        notional = fill * holding.quantity
        fee = max(notional * instrument.commission_rate, instrument.min_commission)
        fee += notional * instrument.stamp_duty
        gross = (fill - holding.entry_price) * holding.quantity
        pnl = gross - holding.entry_fee - fee
        record = {
            "symbol": holding.symbol,
            "name": holding.name,
            "sector": holding.sector,
            "open_time": holding.entry_time,
            "close_time": str(bar["time"]),
            "direction": "long",
            "open_price": round(holding.entry_price, 6),
            "close_price": round(fill, 6),
            "size": holding.quantity,
            "pnl": round(pnl, 2),
            "return_pct": round(pnl / holding.entry_basis, 6) if holding.entry_basis else 0.0,
            "commission": round(holding.entry_fee + fee, 2),
            "holding_bars": int(index - holding.entry_index),
            "exit_reason": reason,
        }
        return record, fee, notional


portfolio_engine = PortfolioEventEngine()
