"""把研究端的指标与子模型拼成平台可加载的单文件策略。

平台沙箱只允许 import akquant/math/numpy/pandas/talib/typing，因此不能引用
``lh`` 包；这里把 indicators.py 与 strategy.py 的函数体拼接到一个文件里，
并换成 dict 参数，保证研究端与平台端使用同一套逻辑。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IND = (ROOT / "src" / "lh" / "indicators.py").read_text(encoding="utf-8")
STRAT = (ROOT / "src" / "lh" / "strategy.py").read_text(encoding="utf-8")

ind_body = IND[IND.index("def s("):].strip()
# 平台单文件里没有 ind. 命名空间；slope 函数会被 trend_model 的同名局部变量遮蔽，
# 因此把指标函数改名为 slope_ind，策略体里只替换调用，不动局部变量。
ind_body = ind_body.replace("def slope(", "def slope_ind(", 1)
strat_body = STRAT[STRAT.index("def _strength("):STRAT.index("def generate_signals(")].strip()
strat_body = strat_body.replace("ind.", "").replace("slope(close", "slope_ind(close")

HEADER = '''"""生猪（LH）多模型综合信号策略（平台版，自动生成）。

来源：research/live_hog。四个子模型：
1. 趋势：EMA20/60 + ADX14 + 20 日唐奇安突破 + 斜率 + 吊灯止损；
2. 波段：25 日突破 / 8 日通道 / ATR / 时间止损 + MA60 过滤；
3. 动量：MACD(12,26,9) + EMA50 + 成交量 + 持仓量 + ADX；
4. 震荡：布林(20,1.5) + RSI14 均值回归。
综合信号按 ADX/ER 分状态加权投票，并用 EMA200 做多空方向过滤。
所有指标只使用当前及历史 bar；平台在下一交易日开盘撮合。
"""

import numpy as np
import pandas as pd

from akquant import FloatParam, IntParam, Strategy


PARAMS = [
    {
        "name": "enter_threshold",
        "label": "综合开仓阈值",
        "type": "float",
        "default": 0.30,
        "min": 0.10,
        "max": 0.80,
        "step": 0.05,
        "description": "加权方向得分的绝对值达到该阈值才给出方向信号",
    },
    {
        "name": "min_agree",
        "label": "最少同向模型数",
        "type": "int",
        "default": 2,
        "min": 1,
        "max": 4,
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
        "description": "ADX14 ≥ 该值且 ER20 ≥ 0.30 视为趋势行情",
    },
    {
        "name": "trend_filter_n",
        "label": "长周期方向过滤 EMA",
        "type": "int",
        "default": 200,
        "min": 0,
        "max": 250,
        "step": 10,
        "description": "多头只在 EMA 之上、空头只在 EMA 之下；0 表示关闭",
    },
]

DEFAULT_PARAMS = {
    "enter_threshold": 0.30,
    "min_agree": 2,
    "adx_trend": 23.0,
    "trend_filter_n": 200,
    "trend": {"ema_fast": 20, "ema_slow": 60, "adx_min": 20.0, "chand_mult": 3.0, "slope_n": 20, "min_hold": 0},
    "swing": {"entry": 25, "exit": 8, "atr_stop": 2.5, "max_hold": 20, "trend_ma": 60, "adx_min": 15.0},
    "momentum": {"macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "ema_trend": 50,
                 "adx_min": 18.0, "vol_ratio_min": 1.0, "oi_lookback": 5, "atr_stop": 3.0, "max_hold": 15},
    "oscillation": {"boll_n": 20, "boll_k": 1.5, "rsi_n": 14, "rsi_low": 40.0, "rsi_high": 60.0,
                    "adx_max": 25.0, "atr_stop": 2.5, "max_hold": 5},
    "weights_trend": {"trend": 0.35, "swing": 0.30, "momentum": 0.30, "oscillation": 0.05},
    "weights_range": {"trend": 0.10, "swing": 0.25, "momentum": 0.15, "oscillation": 0.50},
}


def _merged(params):
    p = dict(DEFAULT_PARAMS)
    if params:
        for key in ("enter_threshold", "min_agree", "adx_trend", "trend_filter_n"):
            if key in params and params[key] is not None:
                p[key] = params[key]
    return p


'''

GENERATE = '''

def generate_signals(df, params=None):
    p = _merged(params)
    if "hold" not in df.columns and "open_interest" in df.columns:
        df = df.copy()
        df["hold"] = df["open_interest"]
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)

    t_target, t_score = trend_model(df, p["trend"])
    s_target, s_score = swing_model(df, p["swing"])
    m_target, m_score = momentum_model(df, p["momentum"])
    o_target, o_score = oscillation_model(df, p["oscillation"])

    adx14, _, _ = adx(high, low, close, 14)
    er20 = er(close, 20)
    names = ("trend", "swing", "momentum", "oscillation")
    targets = {"trend": t_target, "swing": s_target, "momentum": m_target, "oscillation": o_target}
    scores = {"trend": t_score, "swing": s_score, "momentum": m_score, "oscillation": o_score}
    threshold = float(p["enter_threshold"])
    min_agree = int(p["min_agree"])
    adx_trend = float(p["adx_trend"])
    w_trend = p["weights_trend"]
    w_range = p["weights_range"]

    out = np.zeros(len(df), dtype=float)
    for i in range(len(df)):
        if np.isnan(adx14[i]) or np.isnan(er20[i]):
            continue
        if adx14[i] >= adx_trend and er20[i] >= 0.30:
            weights = w_trend
        elif adx14[i] < adx_trend or er20[i] <= 0.22:
            weights = w_range
        else:
            weights = {k: 0.5 * w_trend[k] + 0.5 * w_range[k] for k in names}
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

    trend_n = int(p["trend_filter_n"])
    if trend_n > 0:
        ema_n = ema(close, trend_n)
        for i in range(len(out)):
            if np.isnan(ema_n[i]):
                out[i] = 0.0
            elif out[i] > 0 and close[i] < ema_n[i]:
                out[i] = 0.0
            elif out[i] < 0 and close[i] > ema_n[i]:
                out[i] = 0.0
    return out


class AkQuantStrategy(Strategy):
    """平台事件驱动包装：每根 bar 取最近 340 根历史求值。"""

    enter_threshold = FloatParam(
        0.30, title="综合开仓阈值", description="加权方向得分绝对值阈值", ge=0.10, le=0.80
    )
    min_agree = IntParam(
        2, title="最少同向模型数", description="至少 N 个子模型同向", ge=1, le=4
    )
    adx_trend = FloatParam(
        23.0, title="趋势/震荡分界 ADX", description="ADX14 ≥ 该值且 ER20 ≥ 0.30 为趋势", ge=15.0, le=35.0
    )
    trend_filter_n = IntParam(
        200, title="长周期方向过滤 EMA", description="多头需在 EMA 上、空头需在 EMA 下；0 关闭", ge=0, le=250
    )

    history_window = 340
    warmup_period = 1

    def on_start(self):
        self.set_history_depth(self.history_window)
        self._last_target = {}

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
            fields=("open", "high", "low", "close", "volume", "open_interest"),
        )
        frame = self._frame_from_history(history)
        if not frame.empty and "amount" not in frame:
            frame["amount"] = frame["volume"] * frame["close"]
        if "hold" not in frame.columns:
            frame["hold"] = frame["open_interest"] if "open_interest" in frame.columns else np.nan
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
        # 不显式传 symbol：由执行后端用当前 bar 解析，避免单标的回测里
        # bar.symbol 与持仓键不一致导致重复下单 / 仓位累积。
        position = float(self.get_position())
        previous = int(getattr(self, "_last_target", {}).get(bar.symbol, 0))
        if target == previous and (
            target == 0 or (target > 0 and position > 0) or (target < 0 and position < 0)
        ):
            return
        if position != 0 and (target == 0 or position * target < 0):
            self.close_position()
        if target != 0:
            # 与研究端固定 1 手口径一致；平台仿真的实际手数由账户 position_pct 决定
            self.order_target(target=float(target))
        self._last_target[bar.symbol] = target

    @classmethod
    def evaluate_signals(cls, df, params):
        return generate_signals(df, params)
'''

content = HEADER + ind_body + "\n\n" + strat_body + "\n" + GENERATE
out = ROOT / "platform" / "strategy_live_hog_ensemble.py"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(content, encoding="utf-8")
print(f"wrote {out} ({len(content)} chars)")
