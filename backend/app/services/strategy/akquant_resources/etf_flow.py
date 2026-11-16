"""ETF资金流轮动：量价资金流、成交扩张和多周期趋势组合。"""

import pandas as pd
import talib
from akquant import BoolParam, FloatParam, IntParam, Strategy

PARAMS = [
    {"name": "top_n", "label": "每日ETF数", "type": "int", "default": 1, "min": 1, "max": 4},
    {"name": "rebalance_every", "label": "调仓间隔(日)", "type": "int", "default": 3, "min": 1, "max": 20},
    {
        "name": "take_profit_pct",
        "label": "止盈",
        "type": "float",
        "default": 0.10,
        "min": 0.02,
        "max": 0.4,
        "step": 0.01,
    },
    {
        "name": "stop_loss_pct",
        "label": "止损",
        "type": "float",
        "default": 0.05,
        "min": 0.01,
        "max": 0.2,
        "step": 0.01,
    },
    {
        "name": "trailing_stop_pct",
        "label": "移动止损",
        "type": "float",
        "default": 0.07,
        "min": 0.01,
        "max": 0.3,
        "step": 0.01,
    },
    {"name": "max_holding_days", "label": "最长持有(日)", "type": "int", "default": 15, "min": 3, "max": 60},
    {"name": "flow_window", "label": "资金流窗口", "type": "int", "default": 10, "min": 3, "max": 30},
    {
        "name": "min_flow",
        "label": "最低资金流",
        "type": "float",
        "default": 0.01,
        "min": -0.2,
        "max": 0.3,
        "step": 0.01,
    },
    {
        "name": "min_amount_ratio",
        "label": "最低成交扩张",
        "type": "float",
        "default": 0.9,
        "min": 0.5,
        "max": 2.0,
        "step": 0.05,
    },
    {
        "name": "market_volume_floor",
        "label": "大盘量能下限",
        "type": "float",
        "default": 0.85,
        "min": 0.5,
        "max": 1.5,
        "step": 0.05,
    },
    {"name": "use_market_trend", "label": "启用大盘趋势过滤", "type": "bool", "default": True},
    {
        "name": "flow_weight",
        "label": "资金流权重",
        "type": "float",
        "default": 0.45,
        "min": 0,
        "max": 1,
        "step": 0.05,
    },
    {
        "name": "momentum_weight",
        "label": "动量权重",
        "type": "float",
        "default": 0.30,
        "min": 0,
        "max": 1,
        "step": 0.05,
    },
    {
        "name": "amount_weight",
        "label": "成交扩张权重",
        "type": "float",
        "default": 0.25,
        "min": 0,
        "max": 1,
        "step": 0.05,
    },
]


def _prep(df):
    x = df.copy()
    x.index = pd.to_datetime(x["time"]).dt.normalize()
    return x[~x.index.duplicated(keep="last")].sort_index()


def generate_portfolio_weights(frames, market, params):
    top_n = max(1, int(params.get("top_n", 1)))
    rebalance_every = max(1, int(params.get("rebalance_every", 3)))
    flow_window = max(3, int(params.get("flow_window", 10)))
    min_flow = float(params.get("min_flow", 0.01))
    min_amount_ratio = float(params.get("min_amount_ratio", 0.9))
    vol_floor = float(params.get("market_volume_floor", 0.85))
    use_trend = bool(params.get("use_market_trend", True))
    m = _prep(market)
    dates = m.index
    flow_tables = {}
    flow_short_tables = {}
    amount_tables = {}
    momentum_tables = {}
    trend_tables = {}

    for symbol, raw in frames.items():
        x = _prep(raw).reindex(dates)
        close = x["close"].ffill()
        amount = x["amount"].fillna(0.0)
        high = x["high"].fillna(close)
        low = x["low"].fillna(close)
        span = (high - low).replace(0, 1e-9)
        mfm = ((close - low) - (high - close)) / span
        signed_amount = (mfm * amount).to_numpy(dtype="float64")
        amount_values = amount.to_numpy(dtype="float64")
        signed_flow = pd.Series(
            talib.SUM(signed_amount, timeperiod=flow_window),
            index=dates,
        )
        flow_tables[symbol] = signed_flow / pd.Series(
            talib.SUM(amount_values, timeperiod=flow_window),
            index=dates,
        ).replace(0, 1e-9)
        flow5 = pd.Series(
            talib.SUM(signed_amount, timeperiod=5),
            index=dates,
        ) / pd.Series(
            talib.SUM(amount_values, timeperiod=5),
            index=dates,
        ).replace(0, 1e-9)
        flow20 = pd.Series(
            talib.SUM(signed_amount, timeperiod=20),
            index=dates,
        ) / pd.Series(
            talib.SUM(amount_values, timeperiod=20),
            index=dates,
        ).replace(0, 1e-9)
        flow_short_tables[symbol] = flow5 - flow20
        amount_tables[symbol] = pd.Series(
            talib.SMA(amount_values, timeperiod=5),
            index=dates,
        ) / pd.Series(
            talib.SMA(amount_values, timeperiod=20),
            index=dates,
        ).replace(0, 1e-9)
        close_values = close.to_numpy(dtype="float64")
        momentum_tables[symbol] = (
            0.7 * pd.Series(talib.ROCP(close_values, timeperiod=20), index=dates)
            + 0.3 * pd.Series(talib.ROCP(close_values, timeperiod=60), index=dates)
        )
        trend_tables[symbol] = (
            pd.Series(talib.SMA(close_values, timeperiod=20), index=dates)
            / pd.Series(talib.SMA(close_values, timeperiod=60), index=dates).replace(0, 1e-9)
            - 1.0
        )

    flow = pd.DataFrame(flow_tables, index=dates)
    flow_short = pd.DataFrame(flow_short_tables, index=dates)
    amount_ratio = pd.DataFrame(amount_tables, index=dates)
    momentum = pd.DataFrame(momentum_tables, index=dates)
    trend = pd.DataFrame(trend_tables, index=dates)
    score = (
        float(params.get("flow_weight", 0.45))
        * (0.65 * flow.rank(axis=1, pct=True) + 0.35 * flow_short.rank(axis=1, pct=True))
        + float(params.get("momentum_weight", 0.30)) * momentum.rank(axis=1, pct=True)
        + float(params.get("amount_weight", 0.25)) * amount_ratio.rank(axis=1, pct=True)
        + 0.08 * trend.rank(axis=1, pct=True)
    )
    eligible = (flow > min_flow) & (amount_ratio > min_amount_ratio) & (momentum > 0)
    market_ma = pd.Series(
        talib.SMA(m["close"].to_numpy(dtype="float64"), timeperiod=20),
        index=dates,
    )
    market_volume = pd.Series(
        talib.SMA(m["volume"].to_numpy(dtype="float64"), timeperiod=20),
        index=dates,
    )
    regime = m["volume"] > market_volume * vol_floor
    if use_trend:
        regime = regime & (m["close"] > market_ma)
    weights = pd.DataFrame(0.0, index=dates, columns=list(frames))
    for i in range(len(dates)):
        if i > 0:
            weights.iloc[i] = weights.iloc[i - 1]
        if i % rebalance_every != 0:
            continue
        if not bool(regime.iloc[i]):
            weights.iloc[i] = 0.0
            continue
        row_score = score.iloc[i]
        row_ok = eligible.iloc[i]
        picks = (
            row_score[row_ok.fillna(False) & row_score.notna()].sort_values(ascending=False).head(top_n).index
        )
        weights.iloc[i] = 0.0
        if len(picks):
            weights.loc[dates[i], list(picks)] = 1.0 / len(picks)
    return weights


# ---------------------------------------------------------------------------
# AKQuant strategy definition (generated by migrate_strategies_to_akquant.py)
# ---------------------------------------------------------------------------


class AkQuantStrategy(Strategy):
    """AKQuant event-driven strategy backed by the audited signal functions."""

    top_n = IntParam(1, title="每日ETF数", ge=1, le=4)
    rebalance_every = IntParam(3, title="调仓间隔(日)", ge=1, le=20)
    take_profit_pct = FloatParam(0.1, title="止盈", ge=0.02, le=0.4)
    stop_loss_pct = FloatParam(0.05, title="止损", ge=0.01, le=0.2)
    trailing_stop_pct = FloatParam(0.07, title="移动止损", ge=0.01, le=0.3)
    max_holding_days = IntParam(15, title="最长持有(日)", ge=3, le=60)
    flow_window = IntParam(10, title="资金流窗口", ge=3, le=30)
    min_flow = FloatParam(0.01, title="最低资金流", ge=-0.2, le=0.3)
    min_amount_ratio = FloatParam(0.9, title="最低成交扩张", ge=0.5, le=2.0)
    market_volume_floor = FloatParam(0.85, title="大盘量能下限", ge=0.5, le=1.5)
    use_market_trend = BoolParam(True, title="启用大盘趋势过滤")
    flow_weight = FloatParam(0.45, title="资金流权重", ge=0, le=1)
    momentum_weight = FloatParam(0.3, title="动量权重", ge=0, le=1)
    amount_weight = FloatParam(0.25, title="成交扩张权重", ge=0, le=1)

    history_window = 320
    warmup_period = 1

    def on_start(self):
        self.set_history_depth(self.history_window)
        self._akquant_last_target = {}
        self._akquant_last_weights = {}

    def on_before_trading(self, trading_date, timestamp):
        """Cross-section strategies subscribe to every symbol in the run."""
        self._akquant_universe = sorted(
            getattr(self, "_symbol_whitelist", None) or getattr(self, "_subscriptions", None) or []
        )
        return super().on_before_trading(trading_date, timestamp)

    @staticmethod
    def _frame_from_history(history):
        data = pd.DataFrame(history)
        if data.empty:
            return data
        if "close" in data:
            data = data.dropna(subset=["close"])
        return data.reset_index(drop=True)

    def _history_frame(self, symbol):
        history = self.get_history_multi(
            self.history_window,
            symbol,
            fields=("open", "high", "low", "close", "volume"),
        )
        frame = self._frame_from_history(history)
        if not frame.empty and "amount" not in frame:
            frame["amount"] = frame["volume"] * frame["close"]
        return frame

    def on_cross_section(self, trading_date, timestamp):
        universe = getattr(self, "_akquant_universe", [])
        frames = {symbol: self._history_frame(symbol) for symbol in universe}
        frames = {symbol: frame for symbol, frame in frames.items() if not frame.empty}
        if not frames:
            return
        length = min(len(frame) for frame in frames.values())
        if length < 2:
            return
        dates = pd.bdate_range(end=pd.Timestamp(timestamp, unit="ns", tz="UTC"), periods=length)
        for frame in frames.values():
            frame_dates = dates[-len(frame) :]
            frame.index = frame_dates
            frame["time"] = frame_dates.strftime("%Y-%m-%dT15:00")
        universe_symbols = list(frames)
        market = pd.DataFrame(
            {
                "close": pd.concat(
                    [frames[s]["close"].reset_index(drop=True).iloc[-length:] for s in universe_symbols],
                    axis=1,
                )
                .mean(axis=1)
                .to_numpy(),
                "volume": pd.concat(
                    [frames[s]["volume"].reset_index(drop=True).iloc[-length:] for s in universe_symbols],
                    axis=1,
                )
                .mean(axis=1)
                .to_numpy(),
            },
            index=dates,
        )
        market["time"] = dates.strftime("%Y-%m-%dT15:00")
        weights = self.evaluate_portfolio_weights(
            frames,
            market,
            self.params.model_dump(),
        )
        if weights is None or weights.empty:
            return
        target = {symbol: float(value) for symbol, value in weights.iloc[-1].items() if float(value) > 1e-12}
        previous = getattr(self, "_akquant_last_weights", {})
        if target != previous:
            self.rebalance_weights(
                target_weights=target,
                liquidate_unmentioned=True,
                rebalance_tolerance=0.0,
            )
            self._akquant_last_weights = target

    @classmethod
    def evaluate_portfolio_weights(cls, frames, market, params):
        return generate_portfolio_weights(frames, market, params)
