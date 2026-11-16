"""个股跟随：成交活跃度、放量突破与多周期趋势组合。"""

import pandas as pd
import talib
from akquant import FloatParam, IntParam, Strategy

PARAMS = [
    {"name": "top_n", "label": "每日持仓数", "type": "int", "default": 3, "min": 1, "max": 8},
    {"name": "rebalance_every", "label": "调仓间隔(日)", "type": "int", "default": 5, "min": 1, "max": 20},
    {
        "name": "take_profit_pct",
        "label": "止盈",
        "type": "float",
        "default": 0.12,
        "min": 0.02,
        "max": 0.5,
        "step": 0.01,
    },
    {
        "name": "stop_loss_pct",
        "label": "止损",
        "type": "float",
        "default": 0.06,
        "min": 0.01,
        "max": 0.2,
        "step": 0.01,
    },
    {
        "name": "trailing_stop_pct",
        "label": "移动止损",
        "type": "float",
        "default": 0.08,
        "min": 0.01,
        "max": 0.3,
        "step": 0.01,
    },
    {"name": "max_holding_days", "label": "最长持有(日)", "type": "int", "default": 20, "min": 3, "max": 80},
    {
        "name": "min_volume_surge",
        "label": "最低放量倍数",
        "type": "float",
        "default": 1.1,
        "min": 0.5,
        "max": 3.0,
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
    {
        "name": "momentum_weight",
        "label": "动量权重",
        "type": "float",
        "default": 0.35,
        "min": 0,
        "max": 1,
        "step": 0.05,
    },
    {
        "name": "trend_weight",
        "label": "趋势权重",
        "type": "float",
        "default": 0.30,
        "min": 0,
        "max": 1,
        "step": 0.05,
    },
    {
        "name": "volume_weight",
        "label": "量能权重",
        "type": "float",
        "default": 0.25,
        "min": 0,
        "max": 1,
        "step": 0.05,
    },
    {
        "name": "quality_weight",
        "label": "量价质量权重",
        "type": "float",
        "default": 0.10,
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
    top_n = max(1, int(params.get("top_n", 3)))
    rebalance_every = max(1, int(params.get("rebalance_every", 5)))
    min_surge = float(params.get("min_volume_surge", 1.1))
    vol_floor = float(params.get("market_volume_floor", 0.85))
    m = _prep(market)
    dates = m.index
    factors = {key: {} for key in ("mom20", "mom60", "trend", "surge", "breakout", "quality", "atr")}

    for symbol, raw in frames.items():
        x = _prep(raw).reindex(dates)
        close = x["close"].ffill()
        amount = x["amount"].fillna(0.0)
        prev = close.shift(1)
        high = x["high"].fillna(close)
        low = x["low"].fillna(close)
        close_values = close.to_numpy(dtype="float64")
        ma60 = pd.Series(talib.SMA(close_values, timeperiod=60), index=dates)
        atr = (
            pd.Series(
                talib.ATR(
                    high.to_numpy(dtype="float64"),
                    low.to_numpy(dtype="float64"),
                    close_values,
                    timeperiod=14,
                ),
                index=dates,
            )
            / close.replace(0, 1e-9)
        )
        factors["mom20"][symbol] = pd.Series(
            talib.ROCP(close_values, timeperiod=20),
            index=dates,
        )
        factors["mom60"][symbol] = pd.Series(
            talib.ROCP(close_values, timeperiod=60),
            index=dates,
        )
        factors["trend"][symbol] = close / ma60.replace(0, 1e-9) - 1.0
        amount_values = amount.to_numpy(dtype="float64")
        factors["surge"][symbol] = pd.Series(
            talib.SMA(amount_values, timeperiod=5),
            index=dates,
        ) / pd.Series(
            talib.SMA(amount_values, timeperiod=20),
            index=dates,
        ).replace(0, 1e-9)
        factors["breakout"][symbol] = (
            close
            / pd.Series(
                talib.MAX(high.to_numpy(dtype="float64"), timeperiod=20),
                index=dates,
            ).shift(1).replace(0, 1e-9)
            - 1.0
        )
        up_amount = pd.Series(
            talib.SUM(
                amount.where(close > prev, 0.0).to_numpy(dtype="float64"),
                timeperiod=10,
            ),
            index=dates,
        )
        down_amount = pd.Series(
            talib.SUM(
                amount.where(close < prev, 0.0).to_numpy(dtype="float64"),
                timeperiod=10,
            ),
            index=dates,
        )
        factors["quality"][symbol] = up_amount / down_amount.replace(0, 1e-9)
        factors["atr"][symbol] = atr

    panel = {key: pd.DataFrame(value, index=dates) for key, value in factors.items()}
    score = (
        float(params.get("momentum_weight", 0.35))
        * (0.6 * panel["mom20"].rank(axis=1, pct=True) + 0.4 * panel["mom60"].rank(axis=1, pct=True))
        + float(params.get("trend_weight", 0.30)) * panel["trend"].rank(axis=1, pct=True)
        + float(params.get("volume_weight", 0.25))
        * (0.6 * panel["surge"].rank(axis=1, pct=True) + 0.4 * panel["breakout"].rank(axis=1, pct=True))
        + float(params.get("quality_weight", 0.10)) * panel["quality"].rank(axis=1, pct=True)
        - 0.05 * panel["atr"].rank(axis=1, pct=True)
    )
    close_panel = pd.DataFrame(
        {s: _prep(df).reindex(dates)["close"].ffill() for s, df in frames.items()}, index=dates
    )
    ma20_panel = pd.DataFrame(
        {
            symbol: talib.SMA(close_panel[symbol].to_numpy(dtype="float64"), timeperiod=20)
            for symbol in close_panel.columns
        },
        index=dates,
    )
    ma60_panel = pd.DataFrame(
        {
            symbol: talib.SMA(close_panel[symbol].to_numpy(dtype="float64"), timeperiod=60)
            for symbol in close_panel.columns
        },
        index=dates,
    )
    eligible = (
        (panel["mom20"] > 0.015)
        & (close_panel > ma20_panel)
        & (ma20_panel > ma60_panel)
        & (panel["surge"] > min_surge)
        & (panel["breakout"] > -0.03)
    )
    market_ma = pd.Series(
        talib.SMA(m["close"].to_numpy(dtype="float64"), timeperiod=20),
        index=dates,
    )
    market_volume = pd.Series(
        talib.SMA(m["volume"].to_numpy(dtype="float64"), timeperiod=20),
        index=dates,
    )
    regime = (m["close"] > market_ma) & (m["volume"] > market_volume * vol_floor)

    weights = pd.DataFrame(0.0, index=dates, columns=list(frames))
    for i in range(len(dates)):
        if i > 0:
            weights.iloc[i] = weights.iloc[i - 1]
        if i % rebalance_every != 0 or not bool(regime.iloc[i]):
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

    top_n = IntParam(3, title="每日持仓数", ge=1, le=8)
    rebalance_every = IntParam(5, title="调仓间隔(日)", ge=1, le=20)
    take_profit_pct = FloatParam(0.12, title="止盈", ge=0.02, le=0.5)
    stop_loss_pct = FloatParam(0.06, title="止损", ge=0.01, le=0.2)
    trailing_stop_pct = FloatParam(0.08, title="移动止损", ge=0.01, le=0.3)
    max_holding_days = IntParam(20, title="最长持有(日)", ge=3, le=80)
    min_volume_surge = FloatParam(1.1, title="最低放量倍数", ge=0.5, le=3.0)
    market_volume_floor = FloatParam(0.85, title="大盘量能下限", ge=0.5, le=1.5)
    momentum_weight = FloatParam(0.35, title="动量权重", ge=0, le=1)
    trend_weight = FloatParam(0.3, title="趋势权重", ge=0, le=1)
    volume_weight = FloatParam(0.25, title="量能权重", ge=0, le=1)
    quality_weight = FloatParam(0.1, title="量价质量权重", ge=0, le=1)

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
