# -*- coding: utf-8 -*-
"""生成平台可加载的生猪反转策略单文件（AkQuant 格式）。

平台沙箱只允许 import akquant / numpy / pandas / talib / math / typing，
且策略只能拿到行情历史（OHLCV），拿不到研究端的仓单 CSV。
因此本脚本把研究端的：
    - 指标函数（src/lh/indicators.py）
    - 反转策略逻辑（src/lh/reversal.py）
    - 注册仓单分数（按交易日、滞后 1 日对齐）
拼成一个单文件策略，并把仓单分数以常量表形式内嵌，运行时按当前日期查表。

输出：research/live_hog/platform/strategy_live_hog_reversal.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lh.continuous import load_continuous  # noqa: E402
from lh.receipts import align_receipts, load_receipts  # noqa: E402
from lh.reversal import ReversalParams  # noqa: E402

OUT = ROOT / "platform" / "strategy_live_hog_reversal.py"
INFO = ROOT / "platform" / "reversal_build_info.json"
BEST = ROOT / "output" / "optimization" / "best_params.json"


def _literal(values: list, name: str, per_line: int = 8) -> str:
    lines = [f"{name} = ("]
    for i in range(0, len(values), per_line):
        chunk = ", ".join(repr(v) for v in values[i : i + per_line])
        lines.append(f"    {chunk},")
    lines.append(")")
    return "\n".join(lines)


def main() -> int:
    df = load_continuous(ROOT / "data" / "raw" / "LH_continuous.csv")
    receipts = load_receipts(ROOT / "data" / "raw" / "lh_receipts.csv")
    if df.empty:
        raise SystemExit("连续合约为空")
    dates = df["date"].astype(str).tolist()
    aligned = align_receipts(dates, receipts, lag_days=1)
    score_by_date = {
        str(d): float(s)
        for d, s, ok in zip(aligned["date"], aligned["receipt_score"], aligned["receipt_available"])
        if bool(ok)
    }
    receipt_dates = sorted(score_by_date)
    receipt_values = [round(score_by_date[d], 6) for d in receipt_dates]
    calendar = [str(d) for d in dates]

    best = ReversalParams()
    if BEST.exists():
        payload = json.loads(BEST.read_text(encoding="utf-8"))
        raw = payload.get("best_params") or {}
        best = ReversalParams(**{k: v for k, v in raw.items() if k in ReversalParams().__dict__})
    p = best.to_dict()

    indicators_src = (ROOT / "src" / "lh" / "indicators.py").read_text(encoding="utf-8")
    indicators = indicators_src[indicators_src.index("def s("):].strip()

    header = f'''"""生猪（LH）反转趋势策略（平台版，自动生成）。

来源：research/live_hog（策略 src/lh/reversal.py + 指标 src/lh/indicators.py + 仓单 src/lh/receipts.py）。
逻辑：EMA/MACD/ADX-DMI/唐奇安/回归斜率 5 指标合成方向分数；向上反转确认做多、向下反转确认做空；
趋势分数回落到 exit 阈值、跌破 ATR 移动止损或 EMA200 方向过滤失败则平仓；无反转时空仓；每日必出信号。
仓单：注册仓单分数按交易日内嵌（已滞后 1 个交易日），运行时按当前日期查表，数据截止 2026-11-25。
所有指标只使用当前及历史 bar；平台在下一交易日开盘撮合。

生成时间：{pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")}
行情区间：{dates[0]} ~ {dates[-1]}（{len(dates)} 根）
"""

import numpy as np
import pandas as pd

from akquant import FloatParam, IntParam, Strategy


PARAMS = [
    {{
        "name": "entry_threshold",
        "label": "反转入场阈值",
        "type": "float",
        "default": {p['entry_threshold']},
        "min": 0.10,
        "max": 0.80,
        "step": 0.05,
        "description": "综合方向分数绝对值突破该阈值且确认后才开仓",
    }},
    {{
        "name": "exit_threshold",
        "label": "趋势衰减离场阈值",
        "type": "float",
        "default": {p['exit_threshold']},
        "min": 0.0,
        "max": 0.60,
        "step": 0.05,
        "description": "持仓后综合分数回落到 ±该阈值内则平仓",
    }},
    {{
        "name": "min_agree",
        "label": "最少同向指标数",
        "type": "int",
        "default": {int(p['min_agree'])},
        "min": 1,
        "max": 5,
        "step": 1,
        "description": "5 个趋势指标中至少 N 个同向才确认反转",
    }},
    {{
        "name": "confirm_days",
        "label": "反转确认天数",
        "type": "int",
        "default": {int(p['confirm_days'])},
        "min": 1,
        "max": 5,
        "step": 1,
        "description": "连续满足反转条件 N 日后开仓",
    }},
    {{
        "name": "atr_stop",
        "label": "ATR 移动止损倍数",
        "type": "float",
        "default": {p['atr_stop']},
        "min": 1.0,
        "max": 10.0,
        "step": 0.5,
        "description": "持仓后按最高/最低收盘回撤 N×ATR 离场",
    }},
    {{
        "name": "receipt_weight",
        "label": "仓单权重",
        "type": "float",
        "default": {p['receipt_weight']},
        "min": 0.0,
        "max": 0.5,
        "step": 0.05,
        "description": "仓单分数并入方向分数的权重；0 表示只用技术指标",
    }},
]

DEFAULT_PARAMS = {json.dumps(p, ensure_ascii=False)}

#: 仓单分数（按交易日、滞后 1 日对齐）；日期升序，运行时二分查找
{_literal(receipt_dates, "RECEIPT_DATES")}

{_literal(receipt_values, "RECEIPT_VALUES")}

#: 行情交易日历（用于把历史 bar 映射到日期；实盘无 trading_days 时兜底）
{_literal(calendar, "CALENDAR")}

'''

    # 指标函数：去掉 ind. 前缀在策略体里使用
    body = indicators

    logic = '''

def _p(params):
    """合并平台参数与默认参数，并转成 Python 原生类型。"""
    p = dict(DEFAULT_PARAMS)
    if params:
        for key in (
            "entry_threshold", "exit_threshold", "min_agree", "confirm_days",
            "atr_stop", "receipt_weight",
        ):
            if params.get(key) is not None:
                p[key] = params[key]
    int_fields = ("ema_fast", "ema_slow", "macd_fast", "macd_slow", "macd_signal", "adx_n",
                  "don_n", "slope_n", "min_agree", "confirm_days", "atr_n", "ma_filter_n", "receipt_lag")
    for key in int_fields:
        p[key] = int(p[key])
    for key in ("entry_threshold", "exit_threshold", "adx_min", "atr_stop", "receipt_weight", "receipt_gate"):
        p[key] = float(p[key])
    return p


def _score_for(date_str):
    """按日期查仓单分数（二分查最后一个 <= date_str 的值；无历史返回 NaN）。"""
    n = len(RECEIPT_DATES)
    if n == 0:
        return np.nan
    lo, hi = 0, n - 1
    best = -1
    while lo <= hi:
        mid = (lo + hi) // 2
        if RECEIPT_DATES[mid] <= date_str:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return float(RECEIPT_VALUES[best]) if best >= 0 else np.nan


def _component_signals(df, p):
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    atr14 = atr(high, low, close, p["atr_n"])
    atr_pct = np.where(close > 0, atr14 / close, np.nan)

    ema_f = ema(close, p["ema_fast"])
    ema_s = ema(close, p["ema_slow"])
    ema_sig = np.clip((ema_f - ema_s) / (2.0 * atr14), -1.0, 1.0)

    _, _, hist = macd(close, p["macd_fast"], p["macd_slow"], p["macd_signal"])
    macd_sig = np.clip(hist / (2.0 * atr14), -1.0, 1.0)

    adx14, pdi, mdi = adx(high, low, close, p["adx_n"])
    dmi_sig = np.clip((pdi - mdi) / 30.0, -1.0, 1.0)

    don_up, don_dn = donchian(high, low, p["don_n"])
    width = np.where((don_up - don_dn) > 1e-12, don_up - don_dn, np.nan)
    don_sig = np.clip(2.0 * (close - don_dn) / width - 1.0, -1.0, 1.0)

    slope_v = slope(close, p["slope_n"])
    slope_unit = np.where(atr_pct > 1e-12, atr_pct / np.sqrt(p["slope_n"]), np.nan)
    slope_sig = np.clip(slope_v / (2.0 * slope_unit), -1.0, 1.0)

    ma = ema(close, p["ma_filter_n"]) if p["ma_filter_n"] > 0 else np.full(len(close), np.nan)
    return {
        "ema": ema_sig, "macd": macd_sig, "dmi": dmi_sig, "don": don_sig, "slope": slope_sig,
        "atr": atr14, "atr_pct": atr_pct, "adx": adx14, "pdi": pdi, "mdi": mdi,
        "ema_fast": ema_f, "ema_slow": ema_s, "ma": ma,
    }


def _combine(components, p, receipt_score, receipt_available):
    names = ("ema", "macd", "dmi", "don", "slope")
    total_w = sum(p["weights"][k] for k in names)
    stacked = np.vstack([components[k] for k in names])
    valid = np.isfinite(stacked)
    weighted = np.zeros(len(stacked[0]))
    for k in names:
        weighted += np.nan_to_num(components[k], nan=0.0) * p["weights"][k]
    base = weighted / total_w
    base[~valid.any(axis=0)] = np.nan

    combined = base.copy()
    w = float(np.clip(p["receipt_weight"], 0.0, 0.8))
    use_rec = receipt_available.astype(bool) & np.isfinite(receipt_score)
    combined[use_rec] = (1.0 - w) * base[use_rec] + w * receipt_score[use_rec]

    long_agree = np.zeros(len(base), dtype=int)
    short_agree = np.zeros(len(base), dtype=int)
    for k in names:
        sig = components[k]
        long_agree += (sig > 0.05).astype(int)
        short_agree += (sig < -0.05).astype(int)
    return np.clip(combined, -1.0, 1.0), base, long_agree, short_agree


def _signals(df, dates, p):
    n = len(df)
    comp = _component_signals(df, p)
    close = df["close"].to_numpy(float)
    atr14 = comp["atr"]
    receipt_score = np.array([_score_for(str(d)[:10]) for d in dates], dtype=float)
    receipt_available = np.isfinite(receipt_score)
    receipt_score = np.nan_to_num(receipt_score, nan=0.0)
    score, base, long_agree, short_agree = _combine(comp, p, receipt_score, receipt_available)
    adx14, ma = comp["adx"], comp["ma"]
    ma_on = p["ma_filter_n"] > 0

    target = np.zeros(n, dtype=int)
    state = 0
    anchor = 0.0
    pending_dir, pending_count = 0, 0
    for i in range(n):
        c = close[i]
        a = atr14[i]
        if (not np.isfinite(score[i]) or not np.isfinite(adx14[i]) or not np.isfinite(a)
                or not np.isfinite(comp["ema_slow"][i]) or not np.isfinite(comp["don"][i])):
            target[i] = 0
            state = 0
            continue
        s = float(score[i])
        s_prev = float(score[i - 1]) if i > 0 and np.isfinite(score[i - 1]) else 0.0

        if state > 0:
            anchor = max(anchor, c)
            if c < anchor - p["atr_stop"] * a:
                state = 0
        elif state < 0:
            anchor = min(anchor, c)
            if c > anchor + p["atr_stop"] * a:
                state = 0

        if state > 0 and s < p["exit_threshold"]:
            state = 0
        elif state < 0 and s > -p["exit_threshold"]:
            state = 0
        if ma_on:
            if state > 0 and c < ma[i]:
                state = 0
            elif state < 0 and c > ma[i]:
                state = 0

        ma_ok_long = (not ma_on) or c > ma[i]
        ma_ok_short = (not ma_on) or c < ma[i]
        rec_ok_long = (not receipt_available[i]) or receipt_score[i] >= -p["receipt_gate"]
        rec_ok_short = (not receipt_available[i]) or receipt_score[i] <= p["receipt_gate"]
        adx_ok = adx14[i] >= p["adx_min"]
        long_base = bool(s >= p["entry_threshold"] and long_agree[i] >= p["min_agree"]
                         and ma_ok_long and rec_ok_long and adx_ok)
        short_base = bool(s <= -p["entry_threshold"] and short_agree[i] >= p["min_agree"]
                          and ma_ok_short and rec_ok_short and adx_ok)
        if long_base:
            if pending_dir == 1:
                pending_count += 1
            elif s_prev < p["entry_threshold"]:
                pending_dir, pending_count = 1, 1
            else:
                pending_dir, pending_count = 0, 0
        elif short_base:
            if pending_dir == -1:
                pending_count += 1
            elif s_prev > -p["entry_threshold"]:
                pending_dir, pending_count = -1, 1
            else:
                pending_dir, pending_count = 0, 0
        else:
            pending_dir, pending_count = 0, 0
        confirmed = pending_count >= max(1, p["confirm_days"])
        if confirmed and pending_dir == 1 and state != 1:
            state = 1
            anchor = c
            pending_dir, pending_count = 0, 0
        elif confirmed and pending_dir == -1 and state != -1:
            state = -1
            anchor = c
            pending_dir, pending_count = 0, 0
        target[i] = state
    return target, score, base, receipt_score, receipt_available


def generate_signals(df, params=None):
    """兼容入口：平台调试/回测直接调用；日期用行情日历尾部兜底。"""
    p = _p(params)
    n = len(df)
    if n == 0:
        return pd.Series(dtype=float)
    dates = CALENDAR[-n:] if n <= len(CALENDAR) else [str(d) for d in pd.bdate_range(end=CALENDAR[-1], periods=n)]
    target, *_ = _signals(df.reset_index(drop=True), dates, p)
    return pd.Series(target, index=df.index, dtype=float)


class AkQuantStrategy(Strategy):
    """平台事件驱动包装：每根 bar 取最近 history_window 根历史求值。"""

    entry_threshold = FloatParam(
        DEFAULT_PARAMS["entry_threshold"], title="反转入场阈值", description="综合分数上穿/下穿阈值并确认", ge=0.10, le=0.80
    )
    exit_threshold = FloatParam(
        DEFAULT_PARAMS["exit_threshold"], title="趋势衰减离场阈值", description="分数回落到 ±该值内平仓", ge=0.0, le=0.60
    )
    min_agree = IntParam(
        DEFAULT_PARAMS["min_agree"], title="最少同向指标数", description="5 个趋势指标中至少 N 个同向", ge=1, le=5
    )
    confirm_days = IntParam(
        DEFAULT_PARAMS["confirm_days"], title="反转确认天数", description="连续满足 N 日反转条件后开仓", ge=1, le=5
    )
    atr_stop = FloatParam(
        DEFAULT_PARAMS["atr_stop"], title="ATR 移动止损倍数", description="回撤 N×ATR 离场", ge=1.0, le=10.0
    )
    receipt_weight = FloatParam(
        DEFAULT_PARAMS["receipt_weight"], title="仓单权重", description="仓单分数并入综合分数的权重", ge=0.0, le=0.5
    )

    history_window = 620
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
        return frame

    def _dates_for(self, count):
        cur = None
        try:
            if self.now is not None:
                cur = pd.Timestamp(self.now).strftime("%Y-%m-%d")
        except Exception:
            cur = None
        if cur is None:
            try:
                td = self.trading_day
                cur = pd.Timestamp(td).strftime("%Y-%m-%d") if td is not None else None
            except Exception:
                cur = None
        if cur is None:
            return CALENDAR[-count:]
        try:
            days = [pd.Timestamp(x).strftime("%Y-%m-%d") for x in self.trading_days]
            days = [d for d in days if d <= cur]
            if len(days) >= count:
                return days[-count:]
        except Exception:
            pass
        try:
            idx = CALENDAR.index(cur)
            return CALENDAR[max(0, idx - count + 1): idx + 1]
        except ValueError:
            end = pd.Timestamp(cur)
            return [d.strftime("%Y-%m-%d") for d in pd.bdate_range(end=end, periods=count)]

    def on_bar(self, bar):
        frame = self._history_frame(bar.symbol)
        if len(frame) < 220:
            return
        dates = self._dates_for(len(frame))
        if len(dates) != len(frame):
            dates = CALENDAR[-len(frame):]
        target_array, *_ = _signals(frame, dates, _p(self.params.model_dump()))
        raw = int(target_array[-1])
        position = float(self.get_position())
        previous = int(self._last_target.get(bar.symbol, 0))
        if raw == previous and (raw == 0 or (raw > 0 and position > 0) or (raw < 0 and position < 0)):
            return
        if position != 0 and (raw == 0 or position * raw < 0):
            self.close_position()
        if raw != 0:
            self.order_target(target=float(raw))
        self._last_target[bar.symbol] = raw

    @classmethod
    def evaluate_signals(cls, df, params=None):
        return generate_signals(df, params)
'''

    code = header + "\n\n" + body + "\n" + logic
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(code, encoding="utf-8")
    info = {
        "generated_at": pd.Timestamp.now().isoformat(timespec="seconds"),
        "code_path": str(OUT.relative_to(ROOT.parent.parent)).replace("\\", "/"),
        "code_bytes": len(code.encode("utf-8")),
        "data_range": [dates[0], dates[-1]],
        "bars": len(dates),
        "receipt_dates": len(receipt_dates),
        "receipt_range": [receipt_dates[0], receipt_dates[-1]] if receipt_dates else None,
        "params": p,
    }
    INFO.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved: {OUT} ({info['code_bytes']/1024:.1f} KB)")
    print(f"info:  {INFO}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
