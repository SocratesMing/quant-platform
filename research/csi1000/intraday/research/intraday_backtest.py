"""中证1000ETF 三时点日内信号：状态机 + T+1 回测 + 信号准确性统计。

时点与成交（A 股 ETF，T+1）：
- 09:30 集合竞价后：用 open_0930 决策，open_0930 成交
- 11:30 上午收盘后：用 price_1130 决策，13:00 开盘（open_1300）成交
- 14:55 收盘集合竞价前：用 price_1455 决策，15:00 收盘集合竞价（close_1500）成交

动作：开仓 / 加仓 / 观望 / 平仓（level 0~3，对应 0、1/3、2/3、1 倍仓位，再乘 95% 上限）。
规则固定（预注册）：mom10 > entry 且当日上涨 → 开仓；mom10 > add 且价格强于开盘 → 加仓；
mom10 < exit 或跌破 ma20 → 平仓（仅卖 T+1 可卖部分）。空仓不加杠杆。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
DATA = BASE.parent / "data"
OUT = BASE
POSITION_PCT = 0.95
LOT = 100
COMMISSION = 0.0003
MIN_COMMISSION = 5.0
SLIP = 0.0001
LEVELS = 3

DEFAULTS = {"entry_thr": 0.01, "add_thr": 0.025, "exit_thr": 0.0}


# --------------------------------------------------------------------------- 数据
def load_points(code: str) -> pd.DataFrame:
    frame = pd.read_csv(DATA / f"decision_points_{code}.csv", parse_dates=["date"])
    return frame.sort_values("date").reset_index(drop=True)


# --------------------------------------------------------------------------- 信号状态机
def run_signal_state(points: pd.DataFrame, params: dict, slots: tuple[str, ...] = ("0930", "1130", "1455")):
    """返回 (信号日志 DataFrame, 每日状态 DataFrame)。

    日志列：date, slot, action, level_before, level_after, sellable, price, day_chg, mom10, ma20
    """
    entry_thr, add_thr, exit_thr = params["entry_thr"], params["add_thr"], params["exit_thr"]
    exit_slots = params.get("exit_slots", {"0930", "1130", "1455"})
    add_slots = params.get("add_slots", {"0930", "1130", "1455"})
    closes = points["close_1500"].to_numpy()
    opens = points["open_0930"].to_numpy()
    p1130 = points["price_1130"].to_numpy()
    p1455 = points["price_1455"].to_numpy()
    dates = points["date"].to_numpy()

    slot_price = {"0930": opens, "1130": p1130, "1455": p1455}
    slot_exec = {"0930": opens, "1130": points["open_1300"].to_numpy(), "1455": closes}

    level = 0
    buy_dates: list = []  # 每个档位对应的买入日期
    log_rows = []
    day_rows = []

    for i in range(len(points)):
        today = dates[i]
        prev_close = closes[i - 1] if i >= 1 else np.nan
        close_10 = closes[i - 10] if i >= 10 else np.nan
        close_19 = closes[max(0, i - 19) : i]
        for slot in ("0930", "1130", "1455"):
            if slot not in slots:
                continue
            price = float(slot_price[slot][i])
            exec_price = float(slot_exec[slot][i])
            mom10 = price / close_10 - 1 if close_10 == close_10 and close_10 > 0 else np.nan
            ma20 = (float(np.sum(close_19)) + price) / (len(close_19) + 1) if len(close_19) else np.nan
            day_chg = price / prev_close - 1 if prev_close == prev_close and prev_close > 0 else np.nan

            sellable = sum(1 for d in buy_dates if d < today)
            before = level
            action = "观望"
            sell_levels = 0
            buy_levels = 0
            if level > 0 and slot in exit_slots and (mom10 < exit_thr or price < ma20):
                if sellable > 0:
                    sell_levels = min(sellable, level)
                    level -= sell_levels
                    for _ in range(sell_levels):
                        # 卖出最早买入的档位
                        buy_dates.pop(0)
                    action = "平仓"
                else:
                    action = "观望"  # T+1 限制，无法卖出
            elif level == 0 and mom10 > entry_thr and day_chg > 0:
                level = 1
                buy_dates.append(today)
                buy_levels = 1
                action = "开仓"
            elif 0 < level < LEVELS and slot in add_slots and mom10 > add_thr and price > opens[i] and day_chg > 0:
                level += 1
                buy_dates.append(today)
                buy_levels = 1
                action = "加仓"

            sellable_after = sum(1 for d in buy_dates if d < today)
            log_rows.append(
                {
                    "date": today,
                    "slot": slot,
                    "action": action,
                    "level_before": before,
                    "level_after": level,
                    "buy_levels": buy_levels,
                    "sell_levels": sell_levels,
                    "sellable": sellable,
                    "price": round(price, 4),
                    "exec_price": round(exec_price, 4),
                    "day_chg": round(day_chg, 5) if day_chg == day_chg else np.nan,
                    "mom10": round(mom10, 5) if mom10 == mom10 else np.nan,
                    "ma20": round(ma20, 4) if ma20 == ma20 else np.nan,
                }
            )
        day_rows.append({"date": today, "level": level, "close": closes[i], "open": opens[i]})

    return pd.DataFrame(log_rows), pd.DataFrame(day_rows), {"level": level, "buy_dates": list(buy_dates)}


# --------------------------------------------------------------------------- 回测
def backtest(points: pd.DataFrame, log: pd.DataFrame, name: str) -> tuple[dict, pd.DataFrame]:
    """按信号日志逐笔撮合：T+1、整手、佣金最低 5 元、1bp 滑点。"""
    dates = points["date"].tolist()
    close_map = dict(zip(points["date"], points["close_1500"]))
    log_by_date = {d: part for d, part in log.groupby("date")}

    cash = 1_000_000.0
    units = 0.0
    equity_rows = []
    trade_rows = []
    total_fee = 0.0

    for date in dates:
        part = log_by_date.get(date)
        if part is not None:
            for row in part.itertuples():
                price = row.exec_price
                equity_now = cash + units * price
                if row.buy_levels > 0:
                    target = equity_now * POSITION_PCT / LEVELS
                    fill = price * (1 + SLIP)
                    qty = math.floor(target / (fill * LOT)) * LOT
                    if qty > 0:
                        notional = qty * fill
                        fee = max(notional * COMMISSION, MIN_COMMISSION)
                        cash -= notional + fee
                        units += qty
                        total_fee += fee
                        trade_rows.append(
                            {
                                "date": date,
                                "slot": row.slot,
                                "side": "buy",
                                "action": row.action,
                                "price": round(fill, 4),
                                "qty": qty,
                                "fee": round(fee, 2),
                            }
                        )
                if row.sell_levels > 0:
                    target = equity_now * POSITION_PCT / LEVELS * row.sell_levels
                    fill = price * (1 - SLIP)
                    qty = min(math.floor(target / (fill * LOT)) * LOT, math.floor(units / LOT) * LOT)
                    if qty > 0:
                        notional = qty * fill
                        fee = max(notional * COMMISSION, MIN_COMMISSION)
                        cash += notional - fee
                        units -= qty
                        total_fee += fee
                        trade_rows.append(
                            {
                                "date": date,
                                "slot": row.slot,
                                "side": "sell",
                                "action": row.action,
                                "price": round(fill, 4),
                                "qty": qty,
                                "fee": round(fee, 2),
                            }
                        )
        close = close_map[date]
        equity_rows.append({"date": date, "equity": cash + units * close, "position": units * close / (cash + units * close) if cash + units * close else 0.0})

    equity = pd.DataFrame(equity_rows)
    equity["ret"] = equity["equity"].pct_change().fillna(0.0)
    total_return = equity["equity"].iloc[-1] / equity["equity"].iloc[0] - 1
    years = len(equity) / 252
    annual = (1 + total_return) ** (1 / years) - 1 if years > 0 and total_return > -1 else total_return
    running_max = equity["equity"].cummax()
    drawdown = equity["equity"] / running_max - 1
    std = equity["ret"].std()
    sharpe = float(equity["ret"].mean() / std * math.sqrt(252)) if std > 0 else 0.0
    trades = pd.DataFrame(trade_rows)
    metrics = {
        "name": name,
        "total_return": float(total_return),
        "annual_return": float(annual),
        "max_drawdown": float(drawdown.min()),
        "sharpe": sharpe,
        "trades": int(len(trades)),
        "avg_position": float(equity["position"].mean()),
        "final_equity": float(equity["equity"].iloc[-1]),
        "total_fee": float(total_fee),
        "bars": int(len(equity)),
        "start": str(equity["date"].iloc[0].date()),
        "end": str(equity["date"].iloc[-1].date()),
    }
    equity["drawdown"] = drawdown
    return metrics, equity


# --------------------------------------------------------------------------- 准确率
def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def signal_accuracy(points: pd.DataFrame, log: pd.DataFrame) -> pd.DataFrame:
    """按 时点 × 动作 统计后续收益与命中率。

    后续收益基于「决策时点价格」计算（不含费用），用于评价信号方向；
    开仓/加仓命中 = 后续收益 > 0，平仓命中 = 后续收益 < 0。
    """
    p = points.set_index("date")
    closes = p["close_1500"]
    dates = list(p.index)
    idx = {d: i for i, d in enumerate(dates)}
    slot_price = {
        "0930": p["open_0930"].to_dict(),
        "1130": p["price_1130"].to_dict(),
        "1455": p["price_1455"].to_dict(),
    }
    next_slot = {"0930": "1130", "1130": "1455", "1455": None}

    def fwd(date, slot, kind):
        i = idx[date]
        if kind == "next_slot":
            ns = next_slot[slot]
            if ns is None:  # 14:55 → 次日 09:30
                if i + 1 >= len(dates):
                    return np.nan
                return slot_price["0930"][dates[i + 1]] / slot_price[slot][date] - 1
            return slot_price[ns][date] / slot_price[slot][date] - 1
        if kind == "today_close":
            return closes[date] / slot_price[slot][date] - 1
        if kind == "next_close":
            return closes[dates[i + 1]] / slot_price[slot][date] - 1 if i + 1 < len(dates) else np.nan
        if kind == "d5":
            return closes[dates[i + 5]] / slot_price[slot][date] - 1 if i + 5 < len(dates) else np.nan
        raise ValueError(kind)

    rows = []
    baseline_cache: dict[tuple[str, str], tuple[float, float]] = {}
    for slot in ("0930", "1130", "1455"):
        sl = p[f"open_0930"] if slot == "0930" else p[f"price_1130"] if slot == "1130" else p[f"price_1455"]
        for kind in ("next_slot", "today_close", "next_close", "d5"):
            vals = np.array([fwd(d, slot, kind) for d in dates], dtype=float)
            vals = vals[~np.isnan(vals)]
            baseline_cache[(slot, kind)] = (float(vals.mean()), float((vals > 0).mean()))
        for action in ("开仓", "加仓", "平仓", "观望"):
            sub = log[(log["slot"] == slot) & (log["action"] == action)]
            if sub.empty:
                continue
            for kind in ("next_slot", "today_close", "next_close", "d5"):
                vals = np.array([fwd(d, slot, kind) for d in sub["date"]], dtype=float)
                vals = vals[~np.isnan(vals)]
                if len(vals) == 0:
                    continue
                if action in ("开仓", "加仓"):
                    hits = int((vals > 0).sum())
                elif action == "平仓":
                    hits = int((vals < 0).sum())
                else:
                    hits = int((vals > 0).sum())
                low, high = _wilson(hits, len(vals))
                base_mean, base_hit = baseline_cache[(slot, kind)]
                if action == "平仓":  # 平仓命中=后续下跌，基线也应为下跌概率
                    base_hit = 1.0 - base_hit
                rows.append(
                    {
                        "slot": slot,
                        "action": action,
                        "horizon": kind,
                        "n": int(len(vals)),
                        "avg_return": float(vals.mean()),
                        "hit_rate": float(hits / len(vals)),
                        "hit_ci_low": low,
                        "hit_ci_high": high,
                        "base_avg_return": base_mean,
                        "base_hit_rate": base_hit,
                        "ev_per_signal_pct": float(vals.mean() * 100),
                    }
                )
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- 变体
def variant_backtest(points, params, slots, name):
    log, _, _ = run_signal_state(points, params, slots=slots)
    metrics, equity = backtest(points, log, name)
    return metrics, equity, log


def v1_daily_benchmark(points: pd.DataFrame) -> dict:
    """v1 日频 10 日动量：t 日收盘信号、t+1 开盘成交（用三时点面板的日 K）。"""
    close = points["close_1500"].to_numpy()
    open_ = points["open_0930"].to_numpy()
    n = len(points)
    mom = close / np.roll(close, 10) - 1
    mom[:10] = np.nan
    signals = np.zeros(n)
    state = 0
    for i in range(n):
        if np.isnan(mom[i]):
            signals[i] = 0
            continue
        if state == 0:
            if mom[i] > 0.01:
                state = 1
        elif mom[i] < 0.0:
            state = 0
        signals[i] = state
    cash, units, trades = 1_000_000.0, 0.0, 0
    fee_total = 0.0
    equity = []
    positions = []
    for i in range(n):
        target = signals[i - 1] if i >= 1 else 0
        price = open_[i] * (1 + SLIP if target == 1 and units == 0 else 1 - SLIP if target == 0 and units > 0 else 1)
        equity_now = cash + units * price
        if target == 1 and units == 0:
            target_notional = equity_now * POSITION_PCT
            qty = math.floor(target_notional / (price * LOT)) * LOT
            if qty > 0:
                notional = qty * price
                fee = max(notional * COMMISSION, MIN_COMMISSION)
                cash -= notional + fee
                units = qty
                trades += 1
                fee_total += fee
        elif target == 0 and units > 0:
            notional = units * price
            fee = max(notional * COMMISSION, MIN_COMMISSION)
            cash += notional - fee
            units = 0.0
            trades += 1
            fee_total += fee
        equity.append(cash + units * close[i])
        positions.append(units * close[i] / equity[-1] if equity[-1] else 0.0)
    eq = pd.Series(equity)
    ret = eq.pct_change().fillna(0)
    dd = (eq / eq.cummax() - 1).min()
    total = eq.iloc[-1] / eq.iloc[0] - 1
    years = n / 252
    return {
        "name": "v1_daily",
        "total_return": float(total),
        "annual_return": float((1 + total) ** (1 / years) - 1),
        "max_drawdown": float(dd),
        "sharpe": float(ret.mean() / ret.std() * math.sqrt(252)) if ret.std() > 0 else 0.0,
        "trades": int(trades),
        "avg_position": float(np.mean(positions)),
        "final_equity": float(eq.iloc[-1]),
        "total_fee": fee_total,
    }


def buy_hold(points: pd.DataFrame) -> dict:
    open_ = points["open_0930"].to_numpy()
    close = points["close_1500"].to_numpy()
    cash = 1_000_000.0
    qty = math.floor(cash * POSITION_PCT / (open_[0] * LOT)) * LOT
    fee = max(qty * open_[0] * COMMISSION, MIN_COMMISSION)
    cash -= qty * open_[0] + fee
    eq = cash + qty * close
    ret = pd.Series(eq).pct_change().fillna(0)
    total = eq[-1] / 1_000_000.0 - 1
    years = len(points) / 252
    return {
        "name": "buy_hold",
        "total_return": float(total),
        "annual_return": float((1 + total) ** (1 / years) - 1),
        "max_drawdown": float((pd.Series(eq) / pd.Series(eq).cummax() - 1).min()),
        "sharpe": float(ret.mean() / ret.std() * math.sqrt(252)) if ret.std() > 0 else 0.0,
        "trades": 1,
        "avg_position": POSITION_PCT,
        "final_equity": float(eq[-1]),
        "total_fee": fee,
    }


# --------------------------------------------------------------------------- 长样本（仅 09:30，日频 5 年）
def long_sample_open_only(daily: pd.DataFrame, params: dict) -> dict:
    """用 5 年日频 open 决策、open 成交（T+1 允许次日卖），检验 09:30 信号方向性。"""
    daily = daily.sort_values("date").reset_index(drop=True)
    open_ = daily["open"].to_numpy()
    close = daily["close"].to_numpy()
    n = len(daily)
    level = 0
    buy_dates: list = []
    cash, units = 1_000_000.0, 0.0
    equity, trades = [], 0
    fee_total = 0.0
    entry_thr, add_thr, exit_thr = params["entry_thr"], params["add_thr"], params["exit_thr"]
    for i in range(n):
        today = daily["date"].iloc[i]
        price = open_[i]
        prev_close = close[i - 1] if i >= 1 else np.nan
        close_10 = close[i - 10] if i >= 10 else np.nan
        close_19 = close[max(0, i - 19) : i]
        mom10 = price / close_10 - 1 if close_10 == close_10 else np.nan
        ma20 = (float(np.sum(close_19)) + price) / (len(close_19) + 1) if len(close_19) else np.nan
        day_chg = price / prev_close - 1 if prev_close == prev_close else np.nan
        sellable = sum(1 for d in buy_dates if d < today)
        equity_now = cash + units * price
        if level > 0 and (mom10 < exit_thr or price < ma20) and sellable > 0:
            target = equity_now * POSITION_PCT / LEVELS * sellable
            fill = price * (1 - SLIP)
            qty = min(math.floor(target / (fill * LOT)) * LOT, math.floor(units / LOT) * LOT)
            if qty > 0:
                notional = qty * fill
                fee = max(notional * COMMISSION, MIN_COMMISSION)
                cash += notional - fee
                units -= qty
                fee_total += fee
                trades += 1
            for _ in range(sellable):
                buy_dates.pop(0)
            level -= sellable
        elif level == 0 and mom10 > entry_thr and day_chg > 0:
            target = equity_now * POSITION_PCT / LEVELS
            fill = price * (1 + SLIP)
            qty = math.floor(target / (fill * LOT)) * LOT
            if qty > 0:
                notional = qty * fill
                fee = max(notional * COMMISSION, MIN_COMMISSION)
                cash -= notional + fee
                units += qty
                fee_total += fee
                trades += 1
            level = 1
            buy_dates.append(today)
        # 注：09:30 时点 P == open_0930，规则要求 P > open_0930 才加仓，因此该时点永远不加仓。
        equity.append(cash + units * close[i])
    eq = pd.Series(equity)
    ret = eq.pct_change().fillna(0)
    total = eq.iloc[-1] / eq.iloc[0] - 1
    years = n / 252
    return {
        "name": "open_only_5y",
        "start": str(daily["date"].iloc[0].date()),
        "end": str(daily["date"].iloc[-1].date()),
        "bars": int(n),
        "total_return": float(total),
        "annual_return": float((1 + total) ** (1 / years) - 1),
        "max_drawdown": float((eq / eq.cummax() - 1).min()),
        "sharpe": float(ret.mean() / ret.std() * math.sqrt(252)) if ret.std() > 0 else 0.0,
        "trades": int(trades),
        "final_equity": float(eq.iloc[-1]),
        "total_fee": float(fee_total),
    }


# --------------------------------------------------------------------------- 主流程
def main() -> None:
    points = load_points("512100")
    params = dict(DEFAULTS)

    # 1) 主变体：三时点
    metrics_main, equity_main, log_main = variant_backtest(points, params, ("0930", "1130", "1455"), "三时点全开")

    # 2) 单时点变体
    variants = [metrics_main]
    for slot, label in (("0930", "仅09:30"), ("1130", "仅11:30"), ("1455", "仅14:55")):
        m, _, _ = variant_backtest(points, params, (slot,), label)
        variants.append(m)

    # 3) v1 日频与买入持有
    variants.append(v1_daily_benchmark(points))
    variants.append(buy_hold(points))

    # 4) 信号准确率
    accuracy = signal_accuracy(points, log_main)

    # 5) 稳健性：前后半、参数邻域、跨标的
    mid = len(points) // 2
    halves = []
    for label, part in (("前半", points.iloc[:mid].reset_index(drop=True)), ("后半", points.iloc[mid:].reset_index(drop=True))):
        m, _, _ = variant_backtest(part, params, ("0930", "1130", "1455"), label)
        halves.append(m)

    grid = []
    for entry in (0.005, 0.01, 0.015, 0.02):
        for add in (0.015, 0.025, 0.035):
            for exit_ in (-0.01, 0.0, 0.01):
                trial = {"entry_thr": entry, "add_thr": add, "exit_thr": exit_}
                m, _, _ = variant_backtest(points, trial, ("0930", "1130", "1455"), "grid")
                m.update({"entry_thr": entry, "add_thr": add, "exit_thr": exit_})
                grid.append(m)
    grid_df = pd.DataFrame(grid)

    points_159845 = load_points("159845")
    m_cross, equity_cross, _ = variant_backtest(points_159845, params, ("0930", "1130", "1455"), "159845三时点")

    # 5b) 时点权限变体（由信号诊断驱动：09:30 平仓、14:55 加仓在样本内表现最差）
    slot_variants = {
        "三时点-禁0930平仓": {**params, "exit_slots": {"1130", "1455"}},
        "三时点-禁1455加仓": {**params, "add_slots": {"0930", "1130"}},
        "三时点-禁0930平仓+禁1455加仓": {**params, "exit_slots": {"1130", "1455"}, "add_slots": {"0930", "1130"}},
        "11:30+14:55-禁0930": {**params, "exit_slots": {"1130", "1455"}, "add_slots": {"1130"}},
    }
    slot_rows = []
    for label, trial in slot_variants.items():
        m_full, _, _ = variant_backtest(points, trial, ("0930", "1130", "1455"), label)
        m_h1, _, _ = variant_backtest(points.iloc[:mid].reset_index(drop=True), trial, ("0930", "1130", "1455"), label + "·前半")
        m_h2, _, _ = variant_backtest(points.iloc[mid:].reset_index(drop=True), trial, ("0930", "1130", "1455"), label + "·后半")
        slot_rows.extend([m_full, m_h1, m_h2])

    # 6) 长样本：仅 09:30（5 年日频）
    daily = pd.read_csv(BASE.parent.parent / "data" / "csi1000_etf_512100_qfq.csv", parse_dates=["date"])
    daily = daily[(daily["date"] >= "2021-10-28") & (daily["date"] <= "2026-10-27")].reset_index(drop=True)
    long_metrics = long_sample_open_only(daily, params)

    # 输出
    OUT.mkdir(parents=True, exist_ok=True)
    summary = pd.DataFrame(variants + halves + [m_cross, long_metrics])
    summary.to_csv(OUT / "backtest_summary.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(slot_rows).to_csv(OUT / "slot_variants.csv", index=False, encoding="utf-8-sig")
    accuracy.to_csv(OUT / "signal_accuracy.csv", index=False, encoding="utf-8-sig")
    log_main.to_csv(OUT / "signal_log_512100.csv", index=False, encoding="utf-8-sig")
    equity_main.to_csv(OUT / "equity_all3.csv", index=False, encoding="utf-8-sig")
    equity_cross.to_csv(OUT / "equity_159845.csv", index=False, encoding="utf-8-sig")
    grid_df.to_csv(OUT / "param_grid.csv", index=False, encoding="utf-8-sig")

    results = {
        "data": {
            "code": "512100",
            "start": str(points["date"].iloc[0].date()),
            "end": str(points["date"].iloc[-1].date()),
            "days": int(len(points)),
            "slots": ["09:30", "11:30", "14:55"],
        },
        "params": params,
        "summary": summary.to_dict("records"),
        "accuracy": accuracy.to_dict("records"),
        "param_grid": {
            "n": int(len(grid_df)),
            "annual_median": float(grid_df["annual_return"].median()),
            "annual_p25": float(grid_df["annual_return"].quantile(0.25)),
            "annual_p75": float(grid_df["annual_return"].quantile(0.75)),
            "annual_min": float(grid_df["annual_return"].min()),
            "annual_max": float(grid_df["annual_return"].max()),
        },
        "action_counts": log_main["action"].value_counts().to_dict(),
        "slot_variants": slot_rows,
    }
    (OUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    pd.set_option("display.width", 240)
    pd.set_option("display.float_format", lambda x: f"{x:.4f}")
    print("=== 组合回测（2024-10-25 ~ 2026-11-06，494 个交易日） ===")
    print(summary[["name", "annual_return", "max_drawdown", "sharpe", "trades", "avg_position"]].to_string(index=False))
    print("\n=== 动作分布 ===", log_main["action"].value_counts().to_dict())
    print("\n=== 信号准确率（节选，按 n>=5） ===")
    print(
        accuracy[accuracy["n"] >= 5][
            ["slot", "action", "horizon", "n", "avg_return", "hit_rate", "hit_ci_low", "hit_ci_high", "base_avg_return", "base_hit_rate"]
        ].to_string(index=False)
    )
    print("\n=== 参数网格 ===", json.dumps(results["param_grid"], ensure_ascii=False))


if __name__ == "__main__":
    main()

