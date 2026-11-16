"""白糖（SR）综合信号策略（平台版）。

来源：research/white_sugar（研究项目）的规则综合信号。研究结论：白糖趋势/波段模型
在样本内（IS）夏普为负，按「IS 夏普筛选」规则不进入综合，因此综合信号 = 震荡模型
（唯一 IS 夏普为正的规则模型，权重 1.0），开仓阈值 0.20。

逻辑：
1. 布林(15, 2.0) 下轨/上轨触及 + RSI(14) 超卖≤45 / 超买≥60 → 均值回归入场；
2. 仅在 ADX14 < 30 的震荡行情启用（趋势启动后不逆势）；
3. 2×ATR14 止损 / 回布林中轨 / ADX≥30 / 最长 8 日离场；
4. 综合信号：|震荡模型得分| ≥ 0.20 且方向一致时给目标仓位（-1/0/+1），否则空仓。

所有指标只使用当前 bar 及之前的数据；平台回测引擎在下一交易日开盘撮合，无未来函数。
参数默认值来自白糖规则的样本内（IS）标定结果；平台回测区间 2019-09-02 ~ 2026-11-06。
"""

import numpy as np

import pandas as pd

from akquant import FloatParam, IntParam, Strategy


PARAMS = [
    {
        "name": "enter_threshold",
        "label": "综合开仓阈值",
        "type": "float",
        "default": 0.20,
        "min": 0.05,
        "max": 0.90,
        "step": 0.05,
        "description": "震荡模型方向得分绝对值达到该阈值才给出信号",
    },
    {
        "name": "adx_max",
        "label": "震荡市 ADX 上限",
        "type": "float",
        "default": 30.0,
        "min": 15.0,
        "max": 45.0,
        "step": 1.0,
        "description": "ADX14 低于该值才启用均值回归",
    },
    {
        "name": "boll_n",
        "label": "布林周期",
        "type": "int",
        "default": 15,
        "min": 10,
        "max": 40,
        "step": 1,
        "description": "布林带中轨/上下轨的滚动窗口",
    },
    {
        "name": "boll_k",
        "label": "布林倍数",
        "type": "float",
        "default": 2.0,
        "min": 1.0,
        "max": 3.5,
        "step": 0.1,
        "description": "布林带宽度（标准差倍数）",
    },
    {
        "name": "rsi_low",
        "label": "RSI 超卖阈值",
        "type": "float",
        "default": 45.0,
        "min": 20.0,
        "max": 50.0,
        "step": 1.0,
        "description": "RSI(14) ≤ 该值视为超卖，允许下轨做多",
    },
    {
        "name": "rsi_high",
        "label": "RSI 超买阈值",
        "type": "float",
        "default": 60.0,
        "min": 50.0,
        "max": 80.0,
        "step": 1.0,
        "description": "RSI(14) ≥ 该值视为超买，允许上轨做空",
    },
]

# 固定子参数（白糖 IS 标定）
ATR_STOP = 2.0
MAX_HOLD = 8
RSI_N = 14


# ------------------------------------------------------------------ 指标
def _s(x):
    return pd.Series(np.asarray(x, dtype="float64"))


def _div(a, b, fill=0.0):
    a = np.asarray(a, dtype="float64")
    b = np.asarray(b, dtype="float64")
    out = np.full(len(a), fill, dtype="float64")
    np.divide(a, b, out=out, where=np.abs(b) > 1e-12)
    return out


def _sma(x, n):
    return _s(x).rolling(n, min_periods=n).mean().to_numpy()


def _ema(x, n):
    return _s(x).ewm(span=n, adjust=False, min_periods=1).mean().to_numpy()


def _wilder(x, n):
    return _s(x).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean().to_numpy()


def _true_range(high, low, close):
    h, l, c = _s(high), _s(low), _s(close)
    prev = c.shift(1)
    tr = pd.concat([(h - l).abs(), (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
    tr.iloc[0] = h.iloc[0] - l.iloc[0]
    return tr.to_numpy()


def _atr(high, low, close, n=14):
    return _wilder(_true_range(high, low, close), n)


def _adx(high, low, close, n=14):
    h, l, c = _s(high), _s(low), _s(close)
    tr = _true_range(h, l, c)
    up = h.diff()
    dn = -l.diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    atr_n = _wilder(tr, n)
    plus_sm = _wilder(plus_dm, n)
    minus_sm = _wilder(minus_dm, n)
    pdi = 100.0 * _div(plus_sm, atr_n)
    mdi = 100.0 * _div(minus_sm, atr_n)
    dx = 100.0 * _div(np.abs(pdi - mdi), pdi + mdi)
    return _wilder(dx, n), pdi, mdi


def _rsi(close, n=14):
    c = _s(close)
    delta = c.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = _wilder(gain.to_numpy(), n)
    avg_loss = _wilder(loss.to_numpy(), n)
    rs = _div(avg_gain, avg_loss, fill=0.0)
    out = 100.0 - 100.0 / (1.0 + rs)
    out[np.isnan(avg_gain)] = np.nan
    return out


def _boll(close, n=20, k=2.0):
    c = _s(close)
    mid = _sma(c, n)
    sd = c.rolling(n, min_periods=n).std(ddof=0).to_numpy()
    return mid, mid + k * sd, mid - k * sd


# ------------------------------------------------------------------ 主逻辑
def generate_signals(df, params):
    n = len(df)
    close = df["close"].to_numpy(dtype="float64")
    high = df["high"].to_numpy(dtype="float64")
    low = df["low"].to_numpy(dtype="float64")

    boll_n = int(params.get("boll_n", 15))
    boll_k = float(params.get("boll_k", 2.0))
    rsi_low = float(params.get("rsi_low", 45.0))
    rsi_high = float(params.get("rsi_high", 60.0))
    adx_max = float(params.get("adx_max", 30.0))
    threshold = float(params.get("enter_threshold", 0.20))

    mid, upper, lower = _boll(close, boll_n, boll_k)
    rsi_n = _rsi(close, RSI_N)
    adx14, _, _ = _adx(high, low, close, 14)
    atr14 = _atr(high, low, close, 14)

    target = np.zeros(n, dtype=int)
    score = np.zeros(n, dtype=float)
    pos = 0
    entry_i = 0
    entry_px = 0.0
    stop_px = 0.0

    def _strength(c, mid_v, lower_v, rsi_val):
        band = max(mid_v - lower_v, 1e-9)
        depth = float(np.clip((mid_v - c) / band, 0.0, 1.5))
        rsi_part = float(np.clip((50.0 - rsi_val) / 20.0, 0.0, 1.0))
        return float(np.clip(0.30 + 0.70 * (0.5 * min(depth, 1.0) + 0.5 * rsi_part), 0.05, 1.0))

    for i in range(n):
        c = close[i]
        if (
            np.isnan(mid[i])
            or np.isnan(upper[i])
            or np.isnan(lower[i])
            or np.isnan(rsi_n[i])
            or np.isnan(adx14[i])
            or np.isnan(atr14[i])
        ):
            continue
        if pos > 0:
            if c >= mid[i] or c <= stop_px or adx14[i] >= adx_max or (i - entry_i) >= MAX_HOLD:
                pos = 0
                continue
        elif pos < 0:
            if c <= mid[i] or c >= stop_px or adx14[i] >= adx_max or (i - entry_i) >= MAX_HOLD:
                pos = 0
                continue
        regime_ok = adx14[i] < adx_max
        long_sig = regime_ok and low[i] <= lower[i] and c > lower[i] and rsi_n[i] <= rsi_low
        short_sig = regime_ok and high[i] >= upper[i] and c < upper[i] and rsi_n[i] >= rsi_high
        if pos == 0 and long_sig:
            pos = 1
            entry_i = i
            entry_px = c
            stop_px = c - ATR_STOP * atr14[i]
            target[i] = 1
            score[i] = _strength(c, mid[i], lower[i], rsi_n[i])
            continue
        if pos == 0 and short_sig:
            pos = -1
            entry_i = i
            entry_px = c
            stop_px = c + ATR_STOP * atr14[i]
            target[i] = -1
            score[i] = -_strength(2 * mid[i] - c, mid[i], lower[i], 100.0 - rsi_n[i])
            continue
        target[i] = pos
        if pos > 0:
            score[i] = _strength(c, mid[i], lower[i], rsi_n[i])
        elif pos < 0:
            score[i] = -_strength(2 * mid[i] - c, mid[i], lower[i], 100.0 - rsi_n[i])

    # 综合信号（仅震荡模型入选）：|score| ≥ threshold 且模型方向一致
    out = np.zeros(n, dtype=float)
    for i in range(n):
        if target[i] == 0 or np.isnan(score[i]):
            continue
        if abs(score[i]) >= threshold:
            out[i] = float(target[i])
    return out


# ---------------------------------------------------------------------------
# AKQuant strategy definition (generated by migrate_strategies_to_akquant.py)
# ---------------------------------------------------------------------------


class AkQuantStrategy(Strategy):
    """AKQuant event-driven strategy backed by the audited signal function."""

    enter_threshold = FloatParam(
        0.2, title="综合开仓阈值", description="震荡模型方向得分绝对值达到该阈值才给出信号", ge=0.05, le=0.9
    )
    adx_max = FloatParam(
        30.0, title="震荡市 ADX 上限", description="ADX14 低于该值才启用均值回归", ge=15.0, le=45.0
    )
    boll_n = IntParam(15, title="布林周期", description="布林带中轨/上下轨的滚动窗口", ge=10, le=40)
    boll_k = FloatParam(2.0, title="布林倍数", description="布林带宽度（标准差倍数）", ge=1.0, le=3.5)
    rsi_low = FloatParam(
        45.0, title="RSI 超卖阈值", description="RSI(14) ≤ 该值视为超卖，允许下轨做多", ge=20.0, le=50.0
    )
    rsi_high = FloatParam(
        60.0, title="RSI 超买阈值", description="RSI(14) ≥ 该值视为超买，允许上轨做空", ge=50.0, le=80.0
    )

    history_window = 320
    warmup_period = 1
    target_weight = 0.95

    def on_start(self):
        self.set_history_depth(self.history_window)
        self._akquant_last_target = {}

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

    def on_bar(self, bar):
        frame = self._history_frame(bar.symbol)
        if frame.empty:
            return
        values = self.evaluate_signals(frame, self.params.model_dump())
        if len(values) == 0:
            return
        raw = float(values.iloc[-1] if hasattr(values, "iloc") else values[-1])
        target = 1 if raw > 0.5 else (-1 if raw < -0.5 else 0)
        position = float(self.get_position(bar.symbol))
        previous = int(getattr(self, "_akquant_last_target", {}).get(bar.symbol, 0))
        if target == previous and (
            target == 0 or (target > 0 and position > 0) or (target < 0 and position < 0)
        ):
            return
        if position != 0 and (target == 0 or position * target < 0):
            self.close_position(bar.symbol)
        if target != 0:
            self.order_target_percent(
                symbol=bar.symbol,
                target_percent=self.target_weight * target,
            )
        self._akquant_last_target[bar.symbol] = target

    @classmethod
    def evaluate_signals(cls, df, params):
        return generate_signals(df, params)
