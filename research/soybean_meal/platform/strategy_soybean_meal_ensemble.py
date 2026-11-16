"""豆粕（M）多模型综合信号策略（平台版）。

来源：research/soybean_meal（研究项目）的规则综合信号，原样移植为平台单文件策略。
逻辑：
1. 趋势模型：EMA 快/慢 + ADX14 过滤 + 20 日唐奇安突破 + 20 日斜率确认，
   吊灯止损（22 日、5×ATR）或跌破慢 EMA 离场；
2. 波段模型：20 日唐奇安突破入场、16 日通道 + 3×ATR + 最长 20 日离场，
   120 日均线顺势过滤，ADX≥15；
3. 震荡模型：布林(15, 2.0) + RSI(14) 均值回归，ADX<30 才启用，
   2×ATR 止损/最长 8 日/回中轨离场；
4. 行情状态（ADX14 与 ER20）决定权重：
   趋势：趋势 0.45 / 波段 0.40 / 震荡 0.15；震荡：0.15 / 0.35 / 0.50；
   过渡：两者各半；
5. 加权得分绝对值 ≥ 阈值、且至少 2 个子模型同向才给目标仓位（-1/0/+1）。

所有指标只使用当前 bar 及之前的数据；平台回测引擎在下一交易日开盘撮合，无未来函数。
参数默认值来自豆粕规则的样本内（IS）标定结果；平台回测区间 2019-09-02 ~ 2026-11-06。
"""

import numpy as np

import pandas as pd

from akquant import FloatParam, IntParam, Strategy


PARAMS = [
    {
        "name": "enter_threshold",
        "label": "综合开仓阈值",
        "type": "float",
        "default": 0.35,
        "min": 0.05,
        "max": 0.90,
        "step": 0.05,
        "description": "加权方向得分的绝对值达到该阈值才给出方向信号",
    },
    {
        "name": "min_agree",
        "label": "最少同向模型数",
        "type": "int",
        "default": 2,
        "min": 1,
        "max": 3,
        "step": 1,
        "description": "至少 N 个子模型与综合方向一致，否则空仓",
    },
    {
        "name": "adx_trend",
        "label": "趋势/震荡分界 ADX",
        "type": "float",
        "default": 23.0,
        "min": 15.0,
        "max": 35.0,
        "step": 1.0,
        "description": "ADX14 ≥ 该值且 ER20≥0.30 视为趋势行情",
    },
]

# 子模型参数（豆粕 IS 标定结果，固定）
TREND = {"ema_fast": 20, "ema_slow": 60, "adx_min": 20.0, "chand_mult": 3.0, "slope_n": 20, "min_hold": 0}
SWING = {"entry": 25, "exit": 8, "atr_stop": 2.5, "max_hold": 20, "trend_ma": 60, "adx_min": 15.0}
OSC = {
    "boll_n": 20,
    "boll_k": 1.5,
    "rsi_n": 14,
    "rsi_low": 40.0,
    "rsi_high": 60.0,
    "adx_max": 25.0,
    "atr_stop": 2.5,
    "max_hold": 5,
}
WEIGHTS_TREND = {"trend": 0.45, "swing": 0.40, "oscillation": 0.15}
WEIGHTS_RANGE = {"trend": 0.15, "swing": 0.35, "oscillation": 0.50}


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


def _slope(x, n):
    """n 日 OLS 斜率（按均价归一化）；用滚动和向量化实现，避免 rolling.apply。"""
    s = _s(x)
    idx = np.arange(len(s), dtype="float64")
    sx = s.rolling(n, min_periods=n).sum()
    sxx = (s * pd.Series(idx)).rolling(n, min_periods=n).sum()
    start = idx - (n - 1)
    tbar = (n - 1) / 2.0
    var = n * (n * n - 1) / 12.0
    xbar = sx / n
    # 窗口内相对时间轴的 Σ(t*x) = Σ(global_idx*x) - start * Σx
    cov = sxx - pd.Series(start) * sx - n * tbar * xbar
    slope = cov / var
    mean_x = xbar
    out = np.where(np.abs(mean_x) > 1e-12, slope / mean_x, 0.0)
    out = np.asarray(out, dtype="float64")
    out[np.isnan(slope.to_numpy(dtype="float64"))] = np.nan
    return out


def _er(close, n):
    c = _s(close)
    net = (c - c.shift(n)).abs()
    path = c.diff().abs().rolling(n, min_periods=n).sum()
    return _div(net.to_numpy(), path.to_numpy())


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
    upper = mid + k * sd
    lower = mid - k * sd
    return mid, upper, lower


def _donchian(high, low, n):
    h, l = _s(high), _s(low)
    upper = h.shift(1).rolling(n, min_periods=n).max().to_numpy()
    lower = l.shift(1).rolling(n, min_periods=n).min().to_numpy()
    return upper, lower


def _chandelier(high, low, close, n=22, mult=3.0):
    h, l = _s(high), _s(low)
    a = _atr(h, l, close, 14)
    long_stop = h.rolling(n, min_periods=n).max().to_numpy() - mult * a
    short_stop = l.rolling(n, min_periods=n).min().to_numpy() + mult * a
    return long_stop, short_stop


# ------------------------------------------------------------------ 趋势模型
def _trend(df):
    p = TREND
    n = len(df)
    close = df["close"].to_numpy(dtype="float64")
    high = df["high"].to_numpy(dtype="float64")
    low = df["low"].to_numpy(dtype="float64")
    adx14, _, _ = _adx(high, low, close, 14)
    atr14 = _atr(high, low, close, 14)
    don_up, don_dn = _donchian(high, low, 20)
    long_stop, short_stop = _chandelier(high, low, close, 22, p["chand_mult"])
    slope = _slope(close, p["slope_n"])
    ema_f = _ema(close, p["ema_fast"])
    ema_s = _ema(close, p["ema_slow"])

    target = np.zeros(n, dtype=int)
    score = np.zeros(n, dtype=float)
    pos = 0
    entry_i = 0
    for i in range(n):
        c = close[i]
        a = atr14[i]
        if (
            np.isnan(adx14[i])
            or np.isnan(a)
            or np.isnan(slope[i])
            or np.isnan(don_up[i])
            or np.isnan(don_dn[i])
            or np.isnan(long_stop[i])
        ):
            continue
        if pos > 0 and (i - entry_i) >= p["min_hold"]:
            if c < long_stop[i] or c < ema_s[i]:
                pos = 0
                continue
        elif pos < 0 and (i - entry_i) >= p["min_hold"]:
            if c > short_stop[i] or c > ema_s[i]:
                pos = 0
                continue
        long_ok = ema_f[i] > ema_s[i] and adx14[i] >= p["adx_min"] and slope[i] > 0 and c > don_up[i]
        short_ok = ema_s[i] > ema_f[i] and adx14[i] >= p["adx_min"] and slope[i] < 0 and c < don_dn[i]

        def _strength(spread_atr, adx_val):
            adx_part = float(np.clip((adx_val - 15.0) / 25.0, 0.0, 1.0))
            spread_part = float(np.clip(spread_atr / 3.0, 0.0, 1.0))
            return float(np.clip(0.35 + 0.65 * (0.5 * adx_part + 0.5 * spread_part), 0.05, 1.0))

        if long_ok and pos != 1:
            pos = 1
            entry_i = i
            target[i] = 1
            score[i] = _strength(abs(ema_f[i] - ema_s[i]) / max(a, 1e-9), adx14[i])
            continue
        if short_ok and pos != -1:
            pos = -1
            entry_i = i
            target[i] = -1
            score[i] = -_strength(abs(ema_f[i] - ema_s[i]) / max(a, 1e-9), adx14[i])
            continue
        target[i] = pos
        if pos > 0:
            score[i] = _strength((ema_f[i] - ema_s[i]) / max(a, 1e-9), adx14[i])
        elif pos < 0:
            score[i] = -_strength((ema_s[i] - ema_f[i]) / max(a, 1e-9), adx14[i])
    return target, score


# ------------------------------------------------------------------ 波段模型
def _swing(df):
    p = SWING
    n = len(df)
    close = df["close"].to_numpy(dtype="float64")
    high = df["high"].to_numpy(dtype="float64")
    low = df["low"].to_numpy(dtype="float64")
    adx14, _, _ = _adx(high, low, close, 14)
    atr14 = _atr(high, low, close, 14)
    en_up, en_dn = _donchian(high, low, p["entry"])
    ex_up, ex_dn = _donchian(high, low, p["exit"])
    ma = _sma(close, p["trend_ma"]) if p["trend_ma"] > 0 else _sma(close, 20)

    target = np.zeros(n, dtype=int)
    score = np.zeros(n, dtype=float)
    pos = 0
    entry_i = 0
    entry_px = 0.0
    stop_px = 0.0

    def _strength(spread_atr, adx_val):
        spread_part = float(np.clip(spread_atr / 4.0, 0.0, 1.0))
        adx_part = float(np.clip((adx_val - 10.0) / 30.0, 0.0, 1.0))
        return float(np.clip(0.35 + 0.65 * (0.5 * spread_part + 0.5 * adx_part), 0.05, 1.0))

    for i in range(n):
        c = close[i]
        if (
            i < 1
            or np.isnan(adx14[i])
            or np.isnan(atr14[i])
            or np.isnan(ma[i])
            or np.isnan(en_up[i])
            or np.isnan(en_dn[i])
            or np.isnan(ex_up[i])
            or np.isnan(ex_dn[i])
            or np.isnan(en_up[i - 1])
            or np.isnan(en_dn[i - 1])
        ):
            continue
        if pos > 0:
            if c < ex_dn[i] or c < stop_px or (i - entry_i) >= p["max_hold"]:
                pos = 0
                continue
        elif pos < 0:
            if c > ex_up[i] or c > stop_px or (i - entry_i) >= p["max_hold"]:
                pos = 0
                continue
        trend_up = p["trend_ma"] <= 0 or c > ma[i]
        trend_dn = p["trend_ma"] <= 0 or c < ma[i]
        long_sig = c > en_up[i] and close[i - 1] <= en_up[i - 1] and adx14[i] >= p["adx_min"] and trend_up
        short_sig = c < en_dn[i] and close[i - 1] >= en_dn[i - 1] and adx14[i] >= p["adx_min"] and trend_dn
        if pos == 0 and long_sig:
            pos = 1
            entry_i = i
            entry_px = c
            stop_px = c - p["atr_stop"] * atr14[i]
            target[i] = 1
            score[i] = _strength((c - ma[i]) / max(atr14[i], 1e-9), adx14[i])
            continue
        if pos == 0 and short_sig:
            pos = -1
            entry_i = i
            entry_px = c
            stop_px = c + p["atr_stop"] * atr14[i]
            target[i] = -1
            score[i] = -_strength((ma[i] - c) / max(atr14[i], 1e-9), adx14[i])
            continue
        target[i] = pos
        if pos > 0:
            score[i] = _strength((c - ma[i]) / max(atr14[i], 1e-9), adx14[i])
        elif pos < 0:
            score[i] = -_strength((ma[i] - c) / max(atr14[i], 1e-9), adx14[i])
    return target, score


# ------------------------------------------------------------------ 震荡模型
def _oscillation(df):
    p = OSC
    n = len(df)
    close = df["close"].to_numpy(dtype="float64")
    high = df["high"].to_numpy(dtype="float64")
    low = df["low"].to_numpy(dtype="float64")
    mid, upper, lower = _boll(close, p["boll_n"], p["boll_k"])
    rsi_n = _rsi(close, p["rsi_n"])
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
            if c >= mid[i] or c <= stop_px or adx14[i] >= p["adx_max"] or (i - entry_i) >= p["max_hold"]:
                pos = 0
                continue
        elif pos < 0:
            if c <= mid[i] or c >= stop_px or adx14[i] >= p["adx_max"] or (i - entry_i) >= p["max_hold"]:
                pos = 0
                continue
        regime_ok = adx14[i] < p["adx_max"]
        long_sig = regime_ok and low[i] <= lower[i] and c > lower[i] and rsi_n[i] <= p["rsi_low"]
        short_sig = regime_ok and high[i] >= upper[i] and c < upper[i] and rsi_n[i] >= p["rsi_high"]
        if pos == 0 and long_sig:
            pos = 1
            entry_i = i
            entry_px = c
            stop_px = c - p["atr_stop"] * atr14[i]
            target[i] = 1
            score[i] = _strength(c, mid[i], lower[i], rsi_n[i])
            continue
        if pos == 0 and short_sig:
            pos = -1
            entry_i = i
            entry_px = c
            stop_px = c + p["atr_stop"] * atr14[i]
            target[i] = -1
            score[i] = -_strength(2 * mid[i] - c, mid[i], lower[i], 100.0 - rsi_n[i])
            continue
        target[i] = pos
        if pos > 0:
            score[i] = _strength(c, mid[i], lower[i], rsi_n[i])
        elif pos < 0:
            score[i] = -_strength(2 * mid[i] - c, mid[i], lower[i], 100.0 - rsi_n[i])
    return target, score


# ------------------------------------------------------------------ 综合
def generate_signals(df, params):
    n = len(df)
    close = df["close"].to_numpy(dtype="float64")
    high = df["high"].to_numpy(dtype="float64")
    low = df["low"].to_numpy(dtype="float64")

    t_target, t_score = _trend(df)
    s_target, s_score = _swing(df)
    o_target, o_score = _oscillation(df)

    adx14, _, _ = _adx(high, low, close, 14)
    er20 = _er(close, 20)
    threshold = float(params.get("enter_threshold", 0.35))
    min_agree = int(params.get("min_agree", 2))
    adx_trend = float(params.get("adx_trend", 23.0))

    names = ("trend", "swing", "oscillation")
    scores = {"trend": t_score, "swing": s_score, "oscillation": o_score}
    targets = {"trend": t_target, "swing": s_target, "oscillation": o_target}

    out = np.zeros(n, dtype=float)
    for i in range(n):
        if np.isnan(adx14[i]) or np.isnan(er20[i]):
            continue
        if adx14[i] >= adx_trend and er20[i] >= 0.30:
            weights = WEIGHTS_TREND
        elif adx14[i] < adx_trend or er20[i] <= 0.22:
            weights = WEIGHTS_RANGE
        else:
            weights = {k: 0.5 * WEIGHTS_TREND[k] + 0.5 * WEIGHTS_RANGE[k] for k in names}
        total = sum(weights[k] for k in names)
        if total <= 0:
            continue
        s = sum(weights[k] / total * float(scores[k][i]) for k in names)
        if s >= threshold:
            direction = 1
        elif s <= -threshold:
            direction = -1
        else:
            direction = 0
        if direction != 0:
            agree = sum(1 for k in names if int(targets[k][i]) == direction)
            if agree >= min_agree:
                out[i] = float(direction)
    return out


# ---------------------------------------------------------------------------
# AKQuant strategy definition (generated by migrate_strategies_to_akquant.py)
# ---------------------------------------------------------------------------


class AkQuantStrategy(Strategy):
    """AKQuant event-driven strategy backed by the audited signal function."""

    enter_threshold = FloatParam(
        0.35,
        title="综合开仓阈值",
        description="加权方向得分的绝对值达到该阈值才给出方向信号",
        ge=0.05,
        le=0.9,
    )
    min_agree = IntParam(
        2, title="最少同向模型数", description="至少 N 个子模型与综合方向一致，否则空仓", ge=1, le=3
    )
    adx_trend = FloatParam(
        23.0, title="趋势/震荡分界 ADX", description="ADX14 ≥ 该值且 ER20≥0.30 视为趋势行情", ge=15.0, le=35.0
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
