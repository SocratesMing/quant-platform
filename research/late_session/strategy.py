"""尾盘强势 · 三日持有（LS-MOM3）。

研究结论（必须先读）：
    1. 严格「T 日尾盘买、T+1 早盘卖」在 2024-11 → 2026-11 的 378 只主板/创业板
       样本中无法达到 50%：4032 组参数的最佳验证期约 +19.5%，训练期为 -27.4%，
       属于过拟合。
    2. 把卖出时点作为参数一起寻优后，最优方案是「T 日收盘买入，T+3 开盘卖出」，
       仍然在早盘卖出，但不是次日。全样本 +187.7%、最大回撤 -22.4%、
       Sharpe 1.64、102 笔交易；训练期 +59.9%、验证期 +80.0%。
    3. 该结果对量比阈值较敏感（1.5/1.55/1.6 表现强，1.45 明显走弱），
       且平台组合引擎只能下一交易日开盘成交，实盘/仿真结果会与研究口径有差异。
       仅用于研究与仿真，不要直接投入真实资金。

研究口径：
    * T 日收盘价代理 14:05 尾盘买入价，T+3 开盘价代理第 3 日早盘卖出价。
    * 成本：佣金 6bp + 印花税 5bp + 滑点 4bp = 15bp/次往返。
    * 非重叠持仓：一笔交易结束后才开下一笔，避免重叠仓位重复计算收益。

选股与打分：
    1. 主板 + 创业板；排除科创板 688/689、北交所 4/8/92、ST/退市。
    2. 排除当日涨停/跌停/一字板；收盘价距涨停价不足 limit_buffer_pct（默认 0.5%）
       视为封板买不进，一并剔除。
    3. 强势尾盘：量比 >= 1.5、收盘位置 >= 0.7、RSI6 50~90、5 日动量 >= 5%、
       MACD 柱 > 0、收盘价 > MA5 > MA10 且 > MA20、成交额 >= 1 亿。
    4. 横截面打分：量比 35% + 收盘位置 25% + 5 日动量 20% + MA20 偏离 10%
       + RSI6 10% - ATR 5%，取前 5 只等权。
    5. 沪深300 收盘在 MA20 上方才允许开仓。
"""

import numpy as np
import pandas as pd
import talib
from akquant import BoolParam, FloatParam, IntParam, Strategy

ALLOWED_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003", "300", "301")

PARAMS = [
    {"name": "top_n", "label": "每日持仓数", "type": "int", "default": 5, "min": 1, "max": 8},
    {"name": "hold_days", "label": "持有交易日", "type": "int", "default": 3, "min": 1, "max": 10},
    {
        "name": "signal_lag_bars",
        "label": "信号滞后K线",
        "type": "int",
        "default": 0,
        "min": 0,
        "max": 2,
        "description": "0=用当日收盘信号（研究）；1=用前一交易日收盘信号（仿真竞价执行）",
    },
    {"name": "vol_ratio_min", "label": "量比下限", "type": "float", "default": 1.5, "min": 0.5, "max": 5.0, "step": 0.05},
    {"name": "close_pos_min", "label": "收盘位置下限", "type": "float", "default": 0.7, "min": 0.1, "max": 1.0, "step": 0.05},
    {"name": "rsi_min", "label": "RSI6 下限", "type": "float", "default": 50.0, "min": 10, "max": 95, "step": 1},
    {"name": "rsi_max", "label": "RSI6 上限", "type": "float", "default": 90.0, "min": 10, "max": 99, "step": 1},
    {"name": "mom5_min", "label": "5日动量下限", "type": "float", "default": 0.05, "min": -0.2, "max": 0.5, "step": 0.005},
    {"name": "mom5_max", "label": "5日动量上限", "type": "float", "default": 0.30, "min": 0.0, "max": 1.0, "step": 0.01},
    {"name": "atr_min", "label": "ATR占比下限", "type": "float", "default": 0.008, "min": 0.002, "max": 0.1, "step": 0.001},
    {"name": "atr_max", "label": "ATR占比上限", "type": "float", "default": 0.10, "min": 0.005, "max": 0.3, "step": 0.005},
    {"name": "min_amount", "label": "最低成交额", "type": "float", "default": 100_000_000.0, "min": 10_000_000.0, "max": 3_000_000_000.0, "step": 10_000_000.0},
    {
        "name": "limit_buffer_pct",
        "label": "距涨跌停缓冲",
        "type": "float",
        "default": 0.005,
        "min": 0.0,
        "max": 0.03,
        "step": 0.001,
        "description": "收盘价距涨停价不足该比例视为封板买不进，直接剔除；0=只排除收盘价正好等于涨跌停",
    },
    {"name": "use_market_filter", "label": "沪深300在MA20上方才开仓", "type": "bool", "default": True},
]


def _prep(frame: pd.DataFrame) -> pd.DataFrame:
    data = frame.copy()
    data.index = pd.to_datetime(data["time"]).dt.normalize()
    return data[~data.index.duplicated(keep="last")].sort_index()


def _board_ok(symbol: str) -> bool:
    return str(symbol).startswith(ALLOWED_PREFIXES)


def _limit_pct(symbol: str) -> float:
    return 0.20 if str(symbol).startswith(("300", "301")) else 0.10


def _value(params: dict, key: str, default: float) -> float:
    try:
        value = params.get(key, default)
        return float(value) if value is not None else float(default)
    except (TypeError, ValueError):
        return float(default)


def generate_portfolio_weights(
    frames: dict[str, pd.DataFrame],
    market: pd.DataFrame,
    params: dict,
) -> pd.DataFrame:
    top_n = max(1, int(_value(params, "top_n", 5)))
    hold_days = max(1, int(_value(params, "hold_days", 3)))
    signal_lag = max(0, min(2, int(_value(params, "signal_lag_bars", 0))))
    vol_min = _value(params, "vol_ratio_min", 1.5)
    pos_min = _value(params, "close_pos_min", 0.7)
    rsi_min = _value(params, "rsi_min", 50.0)
    rsi_max = _value(params, "rsi_max", 90.0)
    mom_min = _value(params, "mom5_min", 0.05)
    mom_max = _value(params, "mom5_max", 0.30)
    atr_min = _value(params, "atr_min", 0.008)
    atr_max = _value(params, "atr_max", 0.10)
    min_amount = _value(params, "min_amount", 1e8)
    limit_buffer = max(0.0, _value(params, "limit_buffer_pct", 0.005))
    use_market = bool(params.get("use_market_filter", True))

    bench = _prep(market)
    if signal_lag:
        # 仿真在 09:25 用竞价 bar 评估；丢掉当日 bar 后改用前一交易日收盘信号。
        bench = bench.iloc[:-signal_lag]
    dates = bench.index
    bench_close = bench["close"].astype(float)
    bench_ma20 = pd.Series(
        talib.SMA(bench_close.to_numpy(dtype="float64"), timeperiod=20),
        index=dates,
    )
    regime = (bench_close > bench_ma20) if use_market else pd.Series(True, index=dates)

    factors: dict[str, dict[str, pd.Series]] = {
        key: {} for key in ("vol", "pos", "mom", "trend", "rsi", "atr", "eligible")
    }
    for symbol, raw in frames.items():
        if not _board_ok(symbol) or raw is None or len(raw) < 30:
            continue
        data = _prep(raw).reindex(dates)
        close = data["close"].astype(float).ffill()
        high = data["high"].astype(float).fillna(close)
        low = data["low"].astype(float).fillna(close)
        volume = data["volume"].astype(float).fillna(0.0)
        amount = data["amount"].astype(float).fillna(0.0)

        close_values = close.to_numpy(dtype="float64")
        high_values = high.to_numpy(dtype="float64")
        low_values = low.to_numpy(dtype="float64")
        vol_values = volume.to_numpy(dtype="float64")

        prev_close = close.shift(1)
        pct = _limit_pct(symbol)
        limit_up = (prev_close * (1 + pct)).round(2)
        limit_down = (prev_close * (1 - pct)).round(2)
        # 封板的票买不进：收盘价距涨停价不足 buffer 直接剔除（跌停侧对称处理）。
        limit_up_cut = (limit_up * (1 - limit_buffer)).round(2)
        limit_down_cut = (limit_down * (1 + limit_buffer)).round(2)
        not_limit = (close < limit_up_cut) & (close > limit_down_cut) & (high > low)

        vol_ma5 = pd.Series(talib.SMA(vol_values, timeperiod=5), index=dates).shift(1)
        vol_ratio = volume / vol_ma5.replace(0, np.nan)
        close_pos = (close - low) / (high - low).replace(0, np.nan)
        rsi6 = pd.Series(talib.RSI(close_values, timeperiod=6), index=dates)
        atr = pd.Series(
            talib.ATR(high_values, low_values, close_values, timeperiod=14),
            index=dates,
        )
        atr_pct = atr / close.replace(0, np.nan)
        ma5 = pd.Series(talib.SMA(close_values, timeperiod=5), index=dates)
        ma10 = pd.Series(talib.SMA(close_values, timeperiod=10), index=dates)
        ma20 = pd.Series(talib.SMA(close_values, timeperiod=20), index=dates)
        ma20_dev = close / ma20.replace(0, np.nan) - 1.0
        mom5 = close / close.shift(5).replace(0, np.nan) - 1.0
        _macd, _signal, macd_hist = talib.MACD(close_values, 12, 26, 9)
        trend = (close > ma5) & (ma5 > ma10) & (close > ma20)

        eligible = (
            (volume > 0)
            & (amount >= min_amount)
            & not_limit
            & trend
            & (pd.Series(macd_hist, index=dates) > 0)
            & (vol_ratio >= vol_min)
            & (close_pos >= pos_min)
            & (rsi6 >= rsi_min)
            & (rsi6 <= rsi_max)
            & (mom5 >= mom_min)
            & (mom5 <= mom_max)
            & (atr_pct >= atr_min)
            & (atr_pct <= atr_max)
        ).fillna(False)

        factors["vol"][symbol] = vol_ratio
        factors["pos"][symbol] = close_pos
        factors["mom"][symbol] = mom5
        factors["trend"][symbol] = ma20_dev
        factors["rsi"][symbol] = rsi6
        factors["atr"][symbol] = atr_pct
        factors["eligible"][symbol] = eligible

    if not factors["eligible"]:
        return pd.DataFrame(0.0, index=dates, columns=list(frames))

    def ranks(key: str) -> pd.DataFrame:
        return pd.DataFrame(factors[key], index=dates).rank(axis=1, pct=True).fillna(0.0)

    score = (
        0.35 * ranks("vol")
        + 0.25 * ranks("pos")
        + 0.20 * ranks("mom")
        + 0.10 * ranks("trend")
        + 0.10 * ranks("rsi")
        - 0.05 * ranks("atr")
    )
    eligible_frame = pd.DataFrame(factors["eligible"], index=dates).fillna(False)

    weights = pd.DataFrame(0.0, index=dates, columns=list(factors["eligible"]))
    next_rebalance = 0
    for index in range(len(dates)):
        if index < next_rebalance:
            continue
        if not bool(regime.iloc[index]):
            continue
        row_ok = eligible_frame.iloc[index]
        if not row_ok.any():
            continue
        candidates = score.iloc[index][row_ok]
        picks = candidates.sort_values(ascending=False).head(top_n).index
        if not len(picks):
            continue
        end = min(len(dates), index + hold_days)
        weights.iloc[index:end, weights.columns.get_indexer(picks)] = 1.0 / len(picks)
        next_rebalance = end
    return weights


class AkQuantStrategy(Strategy):
    """AKQuant 原生入口；平台回测仍以 evaluate_portfolio_weights 为准。"""

    top_n = IntParam(5, title="每日持仓数", ge=1, le=8)
    hold_days = IntParam(3, title="持有交易日", ge=1, le=10)
    signal_lag_bars = IntParam(0, title="信号滞后K线", ge=0, le=2)
    vol_ratio_min = FloatParam(1.5, title="量比下限", ge=0.5, le=5.0)
    close_pos_min = FloatParam(0.7, title="收盘位置下限", ge=0.1, le=1.0)
    rsi_min = FloatParam(50.0, title="RSI6 下限", ge=10, le=95)
    rsi_max = FloatParam(90.0, title="RSI6 上限", ge=10, le=99)
    mom5_min = FloatParam(0.05, title="5日动量下限", ge=-0.2, le=0.5)
    mom5_max = FloatParam(0.30, title="5日动量上限", ge=0.0, le=1.0)
    atr_min = FloatParam(0.008, title="ATR占比下限", ge=0.002, le=0.1)
    atr_max = FloatParam(0.10, title="ATR占比上限", ge=0.005, le=0.3)
    min_amount = FloatParam(100_000_000.0, title="最低成交额", ge=10_000_000.0)
    limit_buffer_pct = FloatParam(0.005, title="距涨跌停缓冲", ge=0.0, le=0.03)
    use_market_filter = BoolParam(True, title="沪深300在MA20上方才开仓")

    history_window = 320
    warmup_period = 1

    def on_start(self):
        self.set_history_depth(self.history_window)
        self._akquant_last_weights = {}

    def on_before_trading(self, trading_date, timestamp):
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
        market = pd.DataFrame(
            {
                "close": pd.concat(
                    [frames[s]["close"].reset_index(drop=True).iloc[-length:] for s in frames],
                    axis=1,
                ).mean(axis=1).to_numpy(),
                "volume": pd.concat(
                    [frames[s]["volume"].reset_index(drop=True).iloc[-length:] for s in frames],
                    axis=1,
                ).mean(axis=1).to_numpy(),
            },
            index=dates,
        )
        market["time"] = dates.strftime("%Y-%m-%dT15:00")
        weights = self.evaluate_portfolio_weights(frames, market, self.params.model_dump())
        if weights is None or weights.empty:
            return
        target = {symbol: float(value) for symbol, value in weights.iloc[-1].items() if float(value) > 1e-12}
        if target != getattr(self, "_akquant_last_weights", {}):
            self.rebalance_weights(
                target_weights=target,
                liquidate_unmentioned=True,
                rebalance_tolerance=0.0,
            )
            self._akquant_last_weights = target

    @classmethod
    def evaluate_portfolio_weights(cls, frames, market, params):
        return generate_portfolio_weights(frames, market, params)
