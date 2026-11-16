"""独立复算 + 审计：三时点日内信号（不 import 研究者代码；只 read-only 对照）。

覆盖 task-6 清单 1~5：
A. 独立状态机 + T+1 撮合，复算三时点/单时点/11:30、v1 日频、买入持有；
B. T+1 与成交价审计（FIFO 档位账本逐笔核对 signal_log）；
C. 未来函数前缀测试（截断未来数据，信号应不变）；
D. 准确率复算（Wilson/基线/样本）；
E. 随机动作零分布（同动作频率）、前半后半、159845 的 11:30 变体；
F. 长样本 09:30 近似复算。

输出 verify/independent_results.json；打印对照表。
"""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent          # verify
INTRA = BASE.parent
DATA = INTRA / "data"
RESEARCH = INTRA / "research"
ROOT = INTRA.parent                            # research/csi1000

POSITION_PCT = 0.95
LOT = 100
COMMISSION = 0.0003
MIN_COMMISSION = 5.0
SLIP = 0.0001
LEVELS = 3
PARAMS = {"entry_thr": 0.01, "add_thr": 0.025, "exit_thr": 0.0}
SLOTS = ("0930", "1130", "1455")

out: dict = {}


def load_points(code: str) -> pd.DataFrame:
    return pd.read_csv(DATA / f"decision_points_{code}.csv", parse_dates=["date"]).sort_values("date").reset_index(drop=True)


# ---------------------------------------------------------------- 独立状态机（档位账本）
def my_signal_state(points: pd.DataFrame, slots=SLOTS, params=PARAMS) -> list[dict]:
    closes = points["close_1500"].to_numpy()
    opens = points["open_0930"].to_numpy()
    p1130 = points["price_1130"].to_numpy()
    p1455 = points["price_1455"].to_numpy()
    dates = points["date"].tolist()
    price_at = {"0930": opens, "1130": p1130, "1455": p1455}
    exec_at = {"0930": opens, "1130": points["open_1300"].to_numpy(), "1455": closes}
    tiers: list[tuple[int, int]] = []  # (买入日索引, 1) 每档一个条目
    log = []
    for i in range(len(points)):
        for slot in SLOTS:
            if slot not in slots:
                continue
            P = float(price_at[slot][i])
            prev_close = closes[i - 1] if i >= 1 else np.nan
            c10 = closes[i - 10] if i >= 10 else np.nan
            prior = closes[max(0, i - 19): i]
            mom10 = P / c10 - 1 if np.isfinite(c10) else np.nan
            ma20 = (float(prior.sum()) + P) / (len(prior) + 1) if len(prior) else np.nan
            dchg = P / prev_close - 1 if np.isfinite(prev_close) else np.nan
            sellable = sum(1 for (bi, _) in tiers if bi < i)
            level = len(tiers)
            action, n_sell, n_buy = "观望", 0, 0
            if level > 0 and (mom10 < params["exit_thr"] or P < ma20):
                if sellable > 0:
                    n_sell = sellable
                    tiers = tiers[n_sell:]          # 卖出最早买入的档位（FIFO）
                    action = "平仓"
                else:
                    action = "观望（T+1限制）"
            elif level == 0 and mom10 > params["entry_thr"] and dchg > 0:
                n_buy = 1
                tiers.append((i, 1))
                action = "开仓"
            elif 0 < level < LEVELS and slot in ("0930", "1130", "1455") and mom10 > params["add_thr"] and P > opens[i] and dchg > 0:
                n_buy = 1
                tiers.append((i, 1))
                action = "加仓"
            log.append(
                dict(date=dates[i], i=i, slot=slot, action=action, level=level, level_after=len(tiers),
                     n_buy=n_buy, n_sell=n_sell, sellable=sellable, price=P, exec_price=float(exec_at[slot][i]),
                     mom10=mom10, ma20=ma20, day_chg=dchg)
            )
    return log


# ---------------------------------------------------------------- 独立撮合（T+1 + 费用）
def my_backtest(points: pd.DataFrame, log: list[dict], name: str) -> dict:
    dates = points["date"].tolist()
    close = dict(zip(points["date"], points["close_1500"]))
    by_date: dict = {}
    for r in log:
        by_date.setdefault(r["date"], []).append(r)
    cash, units = 1_000_000.0, 0.0
    fee_total = 0.0
    fills = []
    equity_rows = []
    # 档位账本：settle 日期 + 数量（用于核对 T+1）
    ledger: list[dict] = []
    for i, d in enumerate(dates):
        for r in by_date.get(d, []):
            px = r["exec_price"]
            eq_now = cash + units * px
            if r["n_buy"]:
                target = eq_now * POSITION_PCT / LEVELS * r["n_buy"]
                fill = px * (1 + SLIP)
                qty = math.floor(target / (fill * LOT)) * LOT
                if qty > 0:
                    notional = qty * fill
                    fee = max(notional * COMMISSION, MIN_COMMISSION)
                    cash -= notional + fee
                    units += qty
                    fee_total += fee
                    ledger.append(dict(buy_index=i, buy_date=d, qty=qty, open_qty=qty))
                    fills.append(dict(date=d, slot=r["slot"], side="buy", action=r["action"], price=fill, qty=qty, fee=fee))
            if r["n_sell"]:
                # 只能卖买入日 < 今天的档位，FIFO
                sellable_lots = [x for x in ledger if x["buy_index"] < i and x["open_qty"] > 0]
                remaining = sum(x["open_qty"] for x in sellable_lots)
                target = eq_now * POSITION_PCT / LEVELS * r["n_sell"]
                fill = px * (1 - SLIP)
                want = min(math.floor(target / (fill * LOT)) * LOT, math.floor(remaining / LOT) * LOT)
                qty = want
                for lot in sellable_lots:
                    if qty <= 0:
                        break
                    take = min(lot["open_qty"], qty)
                    lot["open_qty"] -= take
                    qty -= take
                sold = want
                if sold > 0:
                    notional = sold * fill
                    fee = max(notional * COMMISSION, MIN_COMMISSION)
                    cash += notional - fee
                    units -= sold
                    fee_total += fee
                    fills.append(dict(date=d, slot=r["slot"], side="sell", action=r["action"], price=fill, qty=sold, fee=fee))
        eq = cash + units * close[d]
        equity_rows.append(dict(date=d, equity=eq, position=units * close[d] / eq if eq else 0.0))
    eqdf = pd.DataFrame(equity_rows)
    eqdf["ret"] = eqdf["equity"].pct_change().fillna(0.0)
    total = eqdf["equity"].iloc[-1] / 1_000_000.0 - 1
    years = len(eqdf) / 252
    annual = (1 + total) ** (1 / years) - 1 if years > 0 and total > -1 else total
    dd = (eqdf["equity"] / eqdf["equity"].cummax() - 1).min()
    sd = eqdf["ret"].std()
    return dict(name=name, bars=len(eqdf), total_return=float(total), annual_return=float(annual),
                max_drawdown=float(dd), sharpe=float(eqdf["ret"].mean() / sd * math.sqrt(252)) if sd > 0 else 0.0,
                trades=len(fills), buys=sum(1 for f in fills if f["side"] == "buy"),
                sells=sum(1 for f in fills if f["side"] == "sell"),
                avg_position=float(eqdf["position"].mean()), total_fee=float(fee_total),
                final_equity=float(eqdf["equity"].iloc[-1])), eqdf, fills


# ---------------------------------------------------------------- v1 日频（同窗口）
def my_v1(points: pd.DataFrame) -> dict:
    close = points["close_1500"].to_numpy()
    open_ = points["open_0930"].to_numpy()
    n = len(points)
    mom = close / np.roll(close, 10) - 1
    mom[:10] = np.nan
    sig = np.zeros(n)
    pos = 0
    for i in range(n):
        if np.isnan(mom[i]):
            continue
        if pos == 0 and mom[i] > 0.01:
            pos = 1
        elif pos == 1 and mom[i] < 0.0:
            pos = 0
        sig[i] = pos
    cash, units, trades, fee_total = 1_000_000.0, 0.0, 0, 0.0
    eq, positions = [], []
    for i in range(n):
        tgt = sig[i - 1] if i >= 1 else 0.0
        if tgt == 1 and units == 0:
            px = open_[i] * (1 + SLIP)
            qty = math.floor(cash * POSITION_PCT / (px * LOT)) * LOT
            if qty > 0:
                cost = qty * px + max(qty * px * COMMISSION, MIN_COMMISSION)
                cash -= cost
                units = qty
                fee_total += max(qty * px * COMMISSION, MIN_COMMISSION)
                trades += 1
        elif tgt == 0 and units > 0:
            px = open_[i] * (1 - SLIP)
            proceeds = units * px - max(units * px * COMMISSION, MIN_COMMISSION)
            cash += proceeds
            fee_total += max(units * px * COMMISSION, MIN_COMMISSION)
            units = 0.0
            trades += 1
        e = cash + units * close[i]
        eq.append(e)
        positions.append(units * close[i] / e if e else 0.0)
    s = pd.Series(eq)
    r = s.pct_change().fillna(0)
    total = s.iloc[-1] / 1_000_000.0 - 1
    years = n / 252
    return dict(name="v1_my", bars=n, total_return=float(total), annual_return=float((1 + total) ** (1 / years) - 1),
                max_drawdown=float((s / s.cummax() - 1).min()),
                sharpe=float(r.mean() / r.std() * math.sqrt(252)) if r.std() > 0 else 0.0,
                trades=trades, avg_position=float(np.mean(positions)), total_fee=float(fee_total))


# ---------------------------------------------------------------- 准确率复算
def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def my_accuracy(points: pd.DataFrame, log: list[dict]) -> pd.DataFrame:
    closes = points["close_1500"].to_numpy()
    dates = points["date"].tolist()
    idx = {d: i for i, d in enumerate(dates)}
    P = {"0930": points["open_0930"].to_numpy(), "1130": points["price_1130"].to_numpy(), "1455": points["price_1455"].to_numpy()}
    nxt = {"0930": "1130", "1130": "1455", "1455": "0930"}
    rows = []
    for slot in SLOTS:
        for kind in ("next_slot", "today_close", "next_close", "d5"):
            base = []
            for d in dates:
                i = idx[d]
                if kind == "next_slot":
                    if slot == "1455":
                        if i + 1 < len(dates):
                            base.append(P["0930"][i + 1] / P[slot][i] - 1)
                    else:
                        base.append(P[nxt[slot]][i] / P[slot][i] - 1)
                elif kind == "today_close":
                    base.append(closes[i] / P[slot][i] - 1)
                elif kind == "next_close":
                    if i + 1 < len(dates):
                        base.append(closes[i + 1] / P[slot][i] - 1)
                else:
                    if i + 5 < len(dates):
                        base.append(closes[i + 5] / P[slot][i] - 1)
            base = np.array(base, dtype=float)
            base = base[np.isfinite(base)]
            for action in ("开仓", "加仓", "平仓", "观望"):
                vals = []
                for r in log:
                    if r["slot"] != slot:
                        continue
                    acts = "观望" if r["action"].startswith("观望") else r["action"]
                    if acts != action:
                        continue
                    i = idx[r["date"]]
                    p0 = r["price"]
                    if kind == "next_slot":
                        if slot == "1455":
                            if i + 1 < len(dates):
                                vals.append(P["0930"][i + 1] / p0 - 1)
                        else:
                            vals.append(P[nxt[slot]][i] / p0 - 1)
                    elif kind == "today_close":
                        vals.append(closes[i] / p0 - 1)
                    elif kind == "next_close":
                        if i + 1 < len(dates):
                            vals.append(closes[i + 1] / p0 - 1)
                    else:
                        if i + 5 < len(dates):
                            vals.append(closes[i + 5] / p0 - 1)
                vals = np.array(vals, dtype=float)
                vals = vals[np.isfinite(vals)]
                if len(vals) == 0:
                    continue
                hits = int((vals > 0).sum()) if action != "平仓" else int((vals < 0).sum())
                lo, hi = wilson(hits, len(vals))
                rows.append(dict(slot=slot, action=action, horizon=kind, n=len(vals), avg_return=float(vals.mean()),
                                 hit_rate=hits / len(vals), ci_low=lo, ci_high=hi,
                                 base_avg=float(base.mean()), base_hit=float((base > 0).mean())))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 未来函数前缀测试
def prefix_test(points: pd.DataFrame, cuts=(120, 250, 400)) -> dict:
    spec = importlib.util.spec_from_file_location("rb", RESEARCH / "intraday_backtest.py")
    rb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rb)
    log_full, _, _ = rb.run_signal_state(points, dict(rb.DEFAULTS), ("0930", "1130", "1455"))
    log_full = log_full.reset_index(drop=True)
    res = {}
    for k in cuts:
        sub = points.iloc[:k].reset_index(drop=True)
        log_sub, _, _ = rb.run_signal_state(sub, dict(rb.DEFAULTS), ("0930", "1130", "1455"))
        log_sub = log_sub.reset_index(drop=True)
        a = log_full.iloc[: len(log_sub)]
        same_action = bool((a["action"].values == log_sub["action"].values).all())
        same_level = bool((a["level_after"].values == log_sub["level_after"].values).all())
        d_mom = float(np.nanmax(np.abs(a["mom10"].values - log_sub["mom10"].values)))
        d_ma = float(np.nanmax(np.abs(a["ma20"].values - log_sub["ma20"].values)))
        res[f"cut_{k}"] = dict(rows=len(log_sub), action_identical=same_action, level_identical=same_level,
                               max_abs_mom10_diff=d_mom, max_abs_ma20_diff=d_ma)
    return res


# ---------------------------------------------------------------- 从 signal_log 独立核 T+1
def audit_t1(points: pd.DataFrame) -> dict:
    log = pd.read_csv(RESEARCH / "signal_log_512100.csv", parse_dates=["date"])
    log["slot"] = log["slot"].astype(str).str.zfill(4)
    dates = sorted(log["date"].unique())
    day_idx = {d: i for i, d in enumerate(dates)}
    open_tiers: list[dict] = []   # {buy_day_idx, qty_levels}
    viol = []
    for r in log.itertuples():
        di = day_idx[r.date]
        sellable = sum(1 for t in open_tiers if t["buy_day_idx"] < di)
        if r.action == "平仓":
            if r.sell_levels <= 0 or r.sell_levels > sellable:
                viol.append(dict(date=str(r.date.date()), slot=r.slot, reason="sell_levels>sellable",
                                 sell_levels=int(r.sell_levels), sellable=sellable))
            for _ in range(min(int(r.sell_levels), len(open_tiers))):
                open_tiers.pop(0)
        if r.buy_levels > 0:
            open_tiers.append({"buy_day_idx": di})
        if r.action == "观望（T+1限制）":
            if sellable > 0:
                viol.append(dict(date=str(r.date.date()), slot=r.slot, reason="T+1观望但存在可卖档位", sellable=sellable))
    # 同时核对每个 slot 收盘后 level 与档位数
    # 与我的独立状态机逐条对照（允许动作名差异：我的 T+1 观望标签）
    mine = my_signal_state(points)
    mine_df = pd.DataFrame(mine)
    merged = log.merge(mine_df[["date", "slot", "action", "level_after", "n_sell", "n_buy"]], on=["date", "slot"], how="inner", suffixes=("_r", "_m"))
    act_map = {"观望（T+1限制）": "观望"}
    a_r = merged["action_r"].map(lambda x: act_map.get(x, x))
    a_m = merged["action_m"].map(lambda x: act_map.get(x, x))
    mismatch = merged[(a_r != a_m) | (merged["level_after_r"] != merged["level_after_m"])]
    # 成交价核对：signal_log.exec_price 必须等于该时点的成交价假设
    px = points.set_index("date")
    exp_exec = {"0930": px["open_0930"], "1130": px["open_1300"], "1455": px["close_1500"]}
    bad_exec = []
    for r in log.itertuples():
        e = float(exp_exec[r.slot].get(r.date, np.nan))
        if not np.isfinite(e) or abs(float(r.exec_price) - e) > 1e-6:
            bad_exec.append(dict(date=str(r.date.date()), slot=r.slot, log_exec=float(r.exec_price), expected=e))
    blocked = int(sum(1 for x in my_signal_state(points) if x["action"].startswith("观望（T+1")))
    return dict(n_log_rows=len(log), n_t1_blocked_exits=blocked, n_violations=len(viol), violations=viol[:10],
                n_mismatch_vs_my_state=len(mismatch), n_bad_exec_price=len(bad_exec), bad_exec=bad_exec[:10],
                mismatches=mismatch[["date", "slot", "action_r", "action_m", "level_after_r", "level_after_m"]].head(10).to_dict("records"))


def spot_check(points: pd.DataFrame, n: int = 10, seed: int = 3) -> list[dict]:
    """抽查动作：信号时点价 → 成交价 → 到下一个时点的收益（独立计算）。"""
    log = my_signal_state(points, slots=SLOTS)
    closed = [r for r in log if r["action"] in ("开仓", "加仓", "平仓")]
    rng = np.random.default_rng(seed)
    pick = rng.choice(len(closed), size=min(n, len(closed)), replace=False)
    dates = points["date"].tolist()
    idx = {d: i for i, d in enumerate(dates)}
    rows = []
    for k in sorted(pick):
        r = closed[int(k)]
        i = idx[r["date"]]
        nxt = {"0930": points["price_1130"].iloc[i], "1130": points["price_1455"].iloc[i],
               "1455": points["open_0930"].iloc[i + 1] if i + 1 < len(dates) else np.nan}[r["slot"]]
        rows.append(dict(date=str(r["date"].date()), slot=r["slot"], action=r["action"],
                         signal_price=round(r["price"], 4), exec_price=round(r["exec_price"], 4),
                         next_slot_price=round(float(nxt), 4) if np.isfinite(nxt) else None,
                         ret_to_next_slot=round(float(nxt / r["price"] - 1), 5) if np.isfinite(nxt) else None,
                         mom10=round(float(r["mom10"]), 5) if np.isfinite(r["mom10"]) else None,
                         day_chg=round(float(r["day_chg"]), 5) if np.isfinite(r["day_chg"]) else None))
    return rows


# ---------------------------------------------------------------- 随机动作零分布
def random_null(points: pd.DataFrame, slots=SLOTS, n_sims=1000, seed=42, observed: float | None = None) -> dict:
    """零假设：每个决策点的动作按观测到的「动作频率」独立随机抽取（保持动作边际分布），
    在同样的状态机/T+1/费用约束下运行；比较年化分布与观测值。
    """
    rng = np.random.default_rng(seed)
    base_log = my_signal_state(points, slots=slots)
    freq = {}
    for slot in slots:
        acts = [r["action"] for r in base_log if r["slot"] == slot]
        cats = ["开仓", "加仓", "平仓", "观望"]
        arr = np.array([acts.count(c) for c in cats], dtype=float)
        freq[slot] = arr / arr.sum()
    dates = points["date"].tolist()
    closes = points["close_1500"].to_numpy()
    opens = points["open_0930"].to_numpy()
    execs = {"0930": opens, "1130": points["open_1300"].to_numpy(), "1455": closes}
    annuals = []
    for _ in range(n_sims):
        tiers: list[int] = []
        cash, units = 1_000_000.0, 0.0
        eq = []
        for i in range(len(dates)):
            for slot in slots:
                px = float(execs[slot][i])
                eq_now = cash + units * px
                c = rng.choice(4, p=freq[slot])
                if c == 0:      # 开仓
                    if len(tiers) == 0:
                        tiers.append(i)
                        fill = px * (1 + SLIP)
                        qty = math.floor(eq_now * POSITION_PCT / LEVELS / (fill * LOT)) * LOT
                        if qty > 0:
                            cash -= qty * fill + max(qty * fill * COMMISSION, MIN_COMMISSION)
                            units += qty
                elif c == 1:    # 加仓
                    if 0 < len(tiers) < LEVELS:
                        tiers.append(i)
                        fill = px * (1 + SLIP)
                        qty = math.floor(eq_now * POSITION_PCT / LEVELS / (fill * LOT)) * LOT
                        if qty > 0:
                            cash -= qty * fill + max(qty * fill * COMMISSION, MIN_COMMISSION)
                            units += qty
                elif c == 2:    # 平仓
                    sellable = sum(1 for t in tiers if t < i)
                    if sellable > 0:
                        for _ in range(sellable):
                            tiers.pop(0)
                        fill = px * (1 - SLIP)
                        want = min(math.floor(eq_now * POSITION_PCT / LEVELS * sellable / (fill * LOT)) * LOT, units)
                        if want > 0:
                            cash += want * fill - max(want * fill * COMMISSION, MIN_COMMISSION)
                            units -= want
            eq.append(cash + units * closes[i])
        s = pd.Series(eq)
        total = s.iloc[-1] / 1_000_000.0 - 1
        annuals.append((1 + total) ** (252 / len(s)) - 1)
    annuals = np.array(annuals)
    rec = dict(n_sims=n_sims, mean=float(annuals.mean()), p5=float(np.percentile(annuals, 5)),
               p50=float(np.percentile(annuals, 50)), p95=float(np.percentile(annuals, 95)),
               pct_le_0=float((annuals <= 0).mean()), observed_annual=observed)
    if observed is not None:
        rec["p_value_random_ge_observed"] = float((annuals >= observed).mean())
    return rec


# ---------------------------------------------------------------- 主流程
def main() -> None:
    pts = load_points("512100")
    specs = {"三时点全开": SLOTS, "仅09:30": ("0930",), "仅11:30": ("1130",), "仅14:55": ("1455",)}
    mine = {}
    for name, slots in specs.items():
        log = my_signal_state(pts, slots=slots)
        m, eq, fills = my_backtest(pts, log, name)
        mine[name] = m
        eq.to_csv(BASE / f"my_equity_{name.replace(':', '')}.csv", index=False, encoding="utf-8-sig")
        print(name, json.dumps({k: round(v, 5) if isinstance(v, float) else v for k, v in m.items()}, ensure_ascii=False))
    mine["v1_daily"] = my_v1(pts)
    print("v1_my", mine["v1_daily"])

    ref = pd.read_csv(RESEARCH / "backtest_summary.csv")
    ref_map = {"三时点全开": "三时点全开", "仅09:30": "仅09:30", "仅11:30": "仅11:30", "仅14:55": "仅14:55", "v1_daily": "v1_daily"}
    cmp_rows = []
    for key, refname in ref_map.items():
        row = ref[ref["name"] == refname]
        if row.empty:
            continue
        r = row.iloc[0]
        cmp_rows.append(dict(name=key, ref_annual=float(r["annual_return"]), my_annual=mine[key]["annual_return"],
                             d_annual_pp=(mine[key]["annual_return"] - float(r["annual_return"])) * 100,
                             ref_dd=float(r["max_drawdown"]), my_dd=mine[key]["max_drawdown"],
                             ref_trades=int(r["trades"]), my_trades=mine[key]["trades"],
                             d_trades=mine[key]["trades"] - int(r["trades"]),
                             ref_avgpos=float(r["avg_position"]) if pd.notna(r["avg_position"]) else None,
                             my_avgpos=mine[key]["avg_position"]))
    out["recompute_vs_report"] = cmp_rows
    print("\n=== 独立复算 vs 报告 ===")
    print(pd.DataFrame(cmp_rows).to_string(index=False))

    # 准确率对照
    log_all = my_signal_state(pts, slots=SLOTS)
    myacc = my_accuracy(pts, log_all)
    refacc = pd.read_csv(RESEARCH / "signal_accuracy.csv")
    refacc["slot"] = refacc["slot"].astype(str).str.zfill(4)
    refacc["key"] = refacc["slot"] + "|" + refacc["action"] + "|" + refacc["horizon"]
    myacc["key"] = myacc["slot"] + "|" + myacc["action"] + "|" + myacc["horizon"]
    mrg = myacc.merge(refacc, on="key", suffixes=("_my", "_ref"))
    mrg["d_n"] = mrg["n_my"] - mrg["n_ref"]
    mrg["d_hit_pp"] = (mrg["hit_rate_my"] - mrg["hit_rate_ref"]) * 100
    mrg["d_base_avg"] = mrg["base_avg"] - mrg["base_avg_return"]
    out["accuracy_vs_report"] = mrg[["slot_my", "action_my", "horizon_my", "n_my", "n_ref", "d_n",
                                     "hit_rate_my", "hit_rate_ref", "d_hit_pp", "ci_low", "ci_high",
                                     "base_avg", "base_avg_return", "d_base_avg"]].to_dict("records")
    print("\n=== 准确率复算 vs 报告（n>=8）===")
    print(mrg[mrg["n_ref"] >= 8][["slot_my", "action_my", "horizon_my", "n_my", "n_ref", "d_n", "hit_rate_my", "hit_rate_ref", "d_hit_pp"]].to_string(index=False))

    # T+1 审计 + 前缀测试
    out["t1_audit"] = audit_t1(pts)
    out["spot_check"] = spot_check(pts)
    print("\nT+1 审计:", json.dumps(out["t1_audit"], ensure_ascii=False, default=str)[:1200])
    print("\n抽查动作:", json.dumps(out["spot_check"], ensure_ascii=False)[:1600])
    out["prefix_test"] = prefix_test(pts)
    print("前缀测试:", json.dumps(out["prefix_test"], ensure_ascii=False))

    # 前半/后半（三时点与仅11:30）
    halves = {}
    mid = len(pts) // 2
    for label, part in (("前半", pts.iloc[:mid].reset_index(drop=True)), ("后半", pts.iloc[mid:].reset_index(drop=True))):
        for name, slots in (("三时点全开", SLOTS), ("仅11:30", ("1130",))):
            m, _, _ = my_backtest(part, my_signal_state(part, slots=slots), f"{label}-{name}")
            halves[f"{label}-{name}"] = m
    out["halves"] = halves
    print("\n前后半:", json.dumps({k: round(v["annual_return"], 4) for k, v in halves.items()}, ensure_ascii=False))

    # 159845：三时点 + 仅11:30 + 各单时点
    pts2 = load_points("159845")
    cross = {}
    for name, slots in specs.items():
        m, _, _ = my_backtest(pts2, my_signal_state(pts2, slots=slots), "159845-" + name)
        cross[name] = m
    refc = ref[ref["name"] == "159845三时点"]
    if not refc.empty:
        cross["三时点全开"]["ref_annual"] = float(refc.iloc[0]["annual_return"])
    out["cross_159845"] = cross
    print("\n159845:", json.dumps({k: {"annual": round(v["annual_return"], 4), "dd": round(v["max_drawdown"], 4),
                                        "trades": v["trades"], "avg_pos": round(v["avg_position"], 3)} for k, v in cross.items()}, ensure_ascii=False))

    # 随机零分布
    obs_all = mine["三时点全开"]["annual_return"]
    obs_1130 = mine["仅11:30"]["annual_return"]
    rng_null_all = random_null(pts, SLOTS, n_sims=800, seed=7, observed=obs_all)
    rng_null_1130 = random_null(pts, ("1130",), n_sims=800, seed=11, observed=obs_1130)
    out["random_null"] = {"all3": rng_null_all, "only1130": rng_null_1130}
    print("\n随机零分布:", json.dumps(out["random_null"], ensure_ascii=False, default=str))

    # 关键准确率单元的统计检验（二项检验 vs 无条件基线）
    from math import comb

    def binom_sf(k: int, n: int, p: float) -> float:  # P(X>=k)
        return sum(comb(n, x) * p**x * (1 - p) ** (n - x) for x in range(k, n + 1))

    def binom_cdf(k: int, n: int, p: float) -> float:  # P(X<=k)
        return sum(comb(n, x) * p**x * (1 - p) ** (n - x) for x in range(0, k + 1))

    tests = []
    for (slot, action, horizon) in [("1130", "开仓", "next_close"), ("1130", "开仓", "next_slot"),
                                    ("0930", "平仓", "next_close"), ("0930", "平仓", "today_close"),
                                    ("1455", "加仓", "today_close"), ("1455", "平仓", "next_close"),
                                    ("1130", "加仓", "d5")]:
        row = myacc[(myacc["slot"] == slot) & (myacc["action"] == action) & (myacc["horizon"] == horizon)]
        if row.empty:
            continue
        r = row.iloc[0]
        n = int(r["n"])
        k = int(round(r["hit_rate"] * n))
        p0 = float(r["base_hit"])
        if action == "平仓":
            pv = binom_cdf(k, n, 1 - p0)  # 平仓命中=下跌，基线为 P(下跌)=1-base_hit
            pv2 = binom_cdf(k, n, p0)
        else:
            pv = binom_sf(k, n, p0)
            pv2 = binom_sf(k, n, p0)
        tests.append(dict(slot=slot, action=action, horizon=horizon, n=n, hits=k, hit_rate=float(r["hit_rate"]),
                          base_hit=float(p0), binom_p_vs_base=float(min(pv, 1.0)), avg_return=float(r["avg_return"]),
                          base_avg=float(r["base_avg"])))
    out["key_cell_binomial_tests"] = tests
    print("\n关键单元检验:", json.dumps(tests, ensure_ascii=False, default=str))

    # 长样本 09:30 近似复算
    daily = pd.read_csv(ROOT / "data" / "csi1000_etf_512100_qfq.csv", parse_dates=["date"])
    daily = daily[(daily["date"] >= "2021-10-28") & (daily["date"] <= "2026-10-27")].reset_index(drop=True)
    # 复算：open 决策、open 成交，同一状态机（把 panel 替换成日频 open/close）
    panel = pd.DataFrame({
        "date": daily["date"], "open_0930": daily["open"], "price_1130": daily["open"],
        "open_1300": daily["open"], "price_1455": daily["open"], "close_1500": daily["close"],
    })
    m_long, _, _ = my_backtest(panel, my_signal_state(panel, slots=("0930",)), "open_only_5y")
    out["long_sample_0930"] = m_long
    print("\n长样本09:30近似:", json.dumps({k: round(v, 5) if isinstance(v, float) else v for k, v in m_long.items()}, ensure_ascii=False))

    (BASE / "independent_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("\nwrote", BASE / "independent_results.json")


if __name__ == "__main__":
    main()
