"""T+0 纳指 ETF 隔夜反转策略（研究参考实现）。

真实策略需要两件平台单标的引擎拿不到的信息：
1. 上一交易日纳斯达克综合指数（^IXIC）收益；
2. 5 只纳指 ETF 当日开盘缺口的横截面比较。

因此本文件只保留一个**单标的缺口过滤**的参考实现，便于在策略面板查看参数与
信号结构；完整组合回测见 ``backtest_nasdaq.py`` 与平台回测快照。

平台撮合按「上一根 K 线信号、下一根开盘成交」执行，09:30 的信号会在 10:30
成交，比研究口径晚一小时；真实研究是 09:30 开盘买入、15:00 收盘卖出。
"""

import pandas as pd
from akquant import FloatParam, Strategy

PARAMS = [
    {
        "name": "gap_threshold",
        "label": "开盘缺口阈值",
        "type": "float",
        "default": -0.005,
        "min": -0.05,
        "max": 0.0,
        "step": 0.001,
        "description": "开盘价相对昨收的缺口低于该值才考虑买入",
    },
]


def generate_signals(df: pd.DataFrame, params: dict) -> pd.Series:
    threshold = float(params.get("gap_threshold", -0.005))
    frame = df.copy()
    original_index = frame.index.copy()
    if "time" in frame.columns:
        frame.index = pd.to_datetime(frame["time"])
    else:
        frame.index = pd.to_datetime(frame.index)
    frame = frame.sort_index()
    frame["clock"] = frame.index.strftime("%H:%M")
    frame["date"] = frame.index.normalize()

    signal = pd.Series(0, index=frame.index, dtype=int)
    previous_close = None
    for _, group in frame.groupby("date"):
        group = group.sort_index()
        first = group[group["clock"] == "09:30"]
        if first.empty or previous_close is None or previous_close <= 0:
            previous_close = float(group.iloc[-1]["close"])
            continue
        first_bar = first.iloc[-1]
        gap = float(first_bar["open"]) / previous_close - 1.0
        if gap <= threshold:
            signal.loc[first.index[-1]] = 1
            hold = group[(group["clock"] >= "10:30") & (group["clock"] <= "13:30")]
            signal.loc[hold.index] = 1
            last = group[group["clock"] == "14:30"]
            if not last.empty:
                signal.loc[last.index[-1]] = 0
        previous_close = float(group.iloc[-1]["close"])
    return pd.Series(signal.to_numpy(), index=original_index, dtype=int)


class AkQuantStrategy(Strategy):
    """参考策略：单标的缺口过滤，完整横截面逻辑在研究脚本中。"""

    gap_threshold = FloatParam(-0.005, title="开盘缺口阈值", ge=-0.05, le=0.0)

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
        target = 1 if raw > 0.5 else 0
        position = float(self.get_position(bar.symbol))
        previous = int(getattr(self, "_akquant_last_target", {}).get(bar.symbol, 0))
        if target == previous and (target == 0 or (target > 0 and position > 0)):
            return
        if position != 0 and target == 0:
            self.close_position(bar.symbol)
        if target != 0:
            self.order_target_percent(symbol=bar.symbol, target_percent=self.target_weight * target)
        self._akquant_last_target[bar.symbol] = target

    @classmethod
    def evaluate_signals(cls, df, params):
        return generate_signals(df, params)
