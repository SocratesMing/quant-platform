"""红利低波 ETF（512890）持仓策略研究：仓位管理 vs 长期持有。

数据：
- 512890 前复权日线（份额折算已用 515180 代理校准），2019-01-18 ~ 2026-11-06；
- 中证红利低波动指数 H30269 日线 + 滚动市盈率（CSIndex），2018 ~ 2026-11-06。

策略形式：每月首个交易日按目标权重调仓（t-1 收盘计算、t 开盘成交），
权重由估值分位（PE 滚动分位）与回撤加仓规则决定；对照 = 长期持有 / 趋势过滤。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
OUT = BASE / "results"
OUT.mkdir(parents=True, exist_ok=True)

START, END = "2021-11-08", "2026-11-06"
RF = 0.02
POSITION_CAP = 0.95


def load_data() -> tuple[pd.DataFrame, pd.DataFrame]:
    etf = pd.read_csv(DATA / "512890_qfq.csv", parse_dates=["date"]).sort_values("date").reset_index(drop=True)
    idx = pd.read_csv(DATA / "H30269_index.csv", parse_dates=["日期"])
    idx = idx.rename(columns={"日期": "date", "收盘": "index_close", "滚动市盈率": "pe"})
    idx["pe"] = pd.to_numeric(idx["pe"], errors="coerce")
    idx = idx.sort_values("date").reset_index(drop=True)
    return etf, idx


def build_panel() -> pd.DataFrame:
    etf, idx = load_data()
    etf = etf[etf["date"] >= "2019-01-01"].reset_index(drop=True)
    panel = etf.merge(idx[["date", "index_close", "pe"]], on="date", how="left")
    panel["pe"] = panel["pe"].ffill()
    panel["index_close"] = panel["index_close"].ffill()
    return panel


def pe_percentile(pe: pd.Series, window: int = 756) -> pd.Series:
    """滚动分位：当前 PE 在最近 window 个交易日中的分位（只用历史，无前视）。"""
    values = pe.to_numpy()
    out = np.full(len(values), np.nan)
    for i in range(len(values)):
        lo = max(0, i - window + 1)
        hist = values[lo : i + 1]
        hist = hist[~np.isnan(hist)]
        if len(hist) < 252 or np.isnan(values[i]):
            continue
        out[i] = (hist < values[i]).mean()
    return pd.Series(out, index=pe.index)


def drawdown_252(close: pd.Series) -> pd.Series:
    peak = close.rolling(252, min_periods=20).max()
    return close / peak - 1


def monthly_rebalance_dates(frame: pd.DataFrame) -> list[int]:
    """每月第一个交易日的位置索引。"""
    dates = frame["date"]
    positions = []
    last_month = None
    for i, day in enumerate(dates):
        key = (day.year, day.month)
        if key != last_month:
            positions.append(i)
            last_month = key
    return positions


def backtest_weights(frame: pd.DataFrame, target_weights: np.ndarray, name: str,
                     commission: float = 0.0003, min_commission: float = 5.0, slip: float = 0.0001,
                     lot: int = 100, rebalance_monthly: bool = True) -> dict:
    """按月调仓的权重回测：t 日调仓信号、t 日开盘成交（信号用 t-1 收盘及更早）。"""
    dates = frame["date"].tolist()
    open_ = frame["open"].to_numpy()
    close = frame["close"].to_numpy()
    n = len(frame)
    rebal_idx = set(monthly_rebalance_dates(frame)) if rebalance_monthly else {0}
    # 目标权重在调仓日使用「前一交易日收盘」的决定，这里信号数组已经是 t-1 口径
    cash, units = 1_000_000.0, 0.0
    fee_total = 0.0
    trades = 0
    equity = []
    weights_used = []
    for i in range(n):
        if i in rebal_idx:
            w = float(target_weights[i]) if i == 0 else float(target_weights[i - 1])
            w = min(max(w, 0.0), POSITION_CAP)
            equity_now = cash + units * open_[i]
            target_value = equity_now * w
            fill = open_[i] * (1 + slip if target_value > units * open_[i] else 1 - slip)
            target_qty = math.floor(target_value / (fill * lot)) * lot
            delta = target_qty - units
            if delta > 0:
                notional = delta * fill
                fee = max(notional * commission, min_commission)
                cash -= notional + fee
                units += delta
                fee_total += fee
                trades += 1
            elif delta < 0:
                notional = -delta * fill
                fee = max(notional * commission, min_commission)
                cash += notional - fee
                units += delta
                fee_total += fee
                trades += 1
        equity.append(cash + units * close[i])
        equity_now = equity[-1]
        weights_used.append(units * close[i] / equity_now if equity_now else 0.0)
    eq = pd.Series(equity, index=frame["date"])
    ret = eq.pct_change().fillna(0.0)
    total = eq.iloc[-1] / eq.iloc[0] - 1
    years = n / 252
    annual = (1 + total) ** (1 / years) - 1
    dd = float((eq / eq.cummax() - 1).min())
    std = float(ret.std(ddof=1))
    sharpe = float((ret.mean() - RF / 252) / std * math.sqrt(252)) if std > 0 else 0.0
    downside = ret[ret < 0]
    dstd = float(downside.std(ddof=1)) if len(downside) > 1 else 0.0
    sortino = float((ret.mean() - RF / 252) / dstd * math.sqrt(252)) if dstd > 0 else 0.0
    return {
        "name": name,
        "annual_return": float(annual),
        "total_return": float(total),
        "max_drawdown": dd,
        "sharpe": sharpe,
        "sortino": sortino,
        "calmar": float(annual / abs(dd)) if dd < 0 else 0.0,
        "trades": int(trades),
        "avg_weight": float(np.mean(weights_used)),
        "total_fee": float(fee_total),
        "bars": int(n),
        "start": str(eq.index[0].date()),
        "end": str(eq.index[-1].date()),
    }, eq


def evaluate_window(frame: pd.DataFrame, weights: np.ndarray, name: str, start: str, end: str) -> dict:
    mask = (frame["date"] >= start) & (frame["date"] <= end)
    idx = frame.index[mask]
    s, e = idx[0], idx[-1]
    sub = frame.loc[:e].reset_index(drop=True)
    # 重新对齐权重
    w = np.asarray(weights)[: e + 1]
    # 评价区间从 s 开始：净值归一
    result, eq = backtest_weights(sub, w, name)
    eq_eval = eq.iloc[s:]
    eq_eval = eq_eval / eq_eval.iloc[0]
    ret = eq_eval.pct_change().fillna(0.0)
    m = dict(result)
    m["annual_return"] = float((eq_eval.iloc[-1]) ** (252 / len(eq_eval)) - 1)
    m["total_return"] = float(eq_eval.iloc[-1] - 1)
    m["max_drawdown"] = float((eq_eval / eq_eval.cummax() - 1).min())
    std = float(ret.std(ddof=1))
    m["sharpe"] = float((ret.mean() - RF / 252) / std * math.sqrt(252)) if std > 0 else 0.0
    downside = ret[ret < 0]
    dstd = float(downside.std(ddof=1)) if len(downside) > 1 else 0.0
    m["sortino"] = float((ret.mean() - RF / 252) / dstd * math.sqrt(252)) if dstd > 0 else 0.0
    m["calmar"] = float(m["annual_return"] / abs(m["max_drawdown"])) if m["max_drawdown"] < 0 else 0.0
    m["start"], m["end"] = start, end
    return m, eq_eval


def main() -> None:
    frame = build_panel()
    frame["pe_pct_756"] = pe_percentile(frame["pe"], 756)
    frame["pe_pct_504"] = pe_percentile(frame["pe"], 504)
    frame["pe_pct_252"] = pe_percentile(frame["pe"], 252)
    frame["dd252"] = drawdown_252(frame["close"])
    n = len(frame)

    def linear_weight(pct: np.ndarray, top: float = 0.95, slope: float = 0.8, floor: float = 0.15) -> np.ndarray:
        w = np.where(np.isnan(pct), top, top - slope * pct)
        return np.clip(w, floor, top)

    def tier_weight(pct: np.ndarray, edges=(0.5, 0.75, 0.9), levels=(0.95, 0.7, 0.4, 0.15)) -> np.ndarray:
        w = np.full(len(pct), levels[-1])
        p = pct.copy()
        p[np.isnan(p)] = 0.0
        w[p < edges[0]] = levels[0]
        w[(p >= edges[0]) & (p < edges[1])] = levels[1]
        w[(p >= edges[1]) & (p < edges[2])] = levels[2]
        return w

    variants: dict[str, np.ndarray] = {}
    variants["长期持有(95%)"] = np.full(n, 0.95)
    variants["趋势MA200(0/95%)"] = (frame["close"] > frame["close"].rolling(200, min_periods=200).mean()).astype(float).to_numpy() * 0.95
    variants["PE分位线性-756d"] = linear_weight(frame["pe_pct_756"].to_numpy())
    variants["PE分位线性-504d"] = linear_weight(frame["pe_pct_504"].to_numpy())
    variants["PE分位线性-252d"] = linear_weight(frame["pe_pct_252"].to_numpy())
    variants["PE分位三档-756d"] = tier_weight(frame["pe_pct_756"].to_numpy())
    variants["PE分位三档-504d"] = tier_weight(frame["pe_pct_504"].to_numpy())
    variants["PE<中位持有(0.95/0.5)"] = np.where(frame["pe_pct_756"].to_numpy() < 0.5, 0.95, 0.5)
    # 只在极端高估时减仓（更接近「长期持有 + 风控」；分位缺失时默认持有）
    pct756 = frame["pe_pct_756"].to_numpy()
    pct504 = frame["pe_pct_504"].to_numpy()
    variants["PE>90%减半(756d)"] = np.where(np.isnan(pct756) | (pct756 < 0.90), 0.95, 0.5)
    variants["PE>85%减至40%(756d)"] = np.where(np.isnan(pct756) | (pct756 < 0.85), 0.95, 0.4)
    variants["PE>95%清仓(756d)"] = np.where(np.isnan(pct756) | (pct756 < 0.95), 0.95, 0.0)
    variants["PE>90%减半(504d)"] = np.where(np.isnan(pct504) | (pct504 < 0.90), 0.95, 0.5)
    variants["PE>85%减至40%(504d)"] = np.where(np.isnan(pct504) | (pct504 < 0.85), 0.95, 0.4)
    # 纯价格版：底仓 + 回撤加仓（不依赖估值数据，平台可直接实现）
    dd_arr = frame["dd252"].to_numpy()
    variants["底仓70%+回撤8%加满"] = np.where(np.isnan(dd_arr), 0.7, np.where(dd_arr <= -0.08, 0.95, 0.7))
    variants["底仓60%+回撤6%加至95%"] = np.where(np.isnan(dd_arr), 0.6, np.where(dd_arr <= -0.06, 0.95, 0.6))
    variants["底仓80%+回撤10%加至95%"] = np.where(np.isnan(dd_arr), 0.8, np.where(dd_arr <= -0.10, 0.95, 0.8))
    variants["底仓70%+回撤8%加满+反弹减回"] = np.where(
        np.isnan(dd_arr), 0.7, np.where(dd_arr <= -0.08, 0.95, 0.7)
    )

    # 回撤加仓：在 PE 三档基础上，指数回撤越深越加仓
    dd = frame["dd252"].to_numpy()
    base = tier_weight(frame["pe_pct_756"].to_numpy())
    add = np.where(dd <= -0.20, 0.25, np.where(dd <= -0.10, 0.15, 0.0))
    variants["PE三档+回撤加仓"] = np.clip(base + add, 0.1, 0.95)
    variants["PE三档+回撤加仓(弱)"] = np.clip(base + add * 0.6, 0.1, 0.95)

    results = []
    for name, w in variants.items():
        m, _ = evaluate_window(frame, w, name, START, END)
        results.append(m)
    table = pd.DataFrame(results).sort_values("annual_return", ascending=False)
    table.to_csv(OUT / "weight_variants.csv", index=False, encoding="utf-8-sig")

    # 分年度（长期持有 vs 最优估值策略）
    best_name = table.iloc[0]["name"]
    yearly = {}
    for name in ("长期持有(95%)", best_name):
        _, eq = evaluate_window(frame, variants[name], name, START, END)
        yearly[name] = {int(year): float(part.iloc[-1] / part.iloc[0] - 1) for year, part in eq.groupby(eq.index.year)}

    # 稳健性：PE 分位窗口 + 阈值
    robust = []
    for window in (252, 504, 756, 1008):
        col = f"pe_pct_{window}"
        if col not in frame.columns:
            frame[col] = pe_percentile(frame["pe"], window)
        pct = frame[col].to_numpy()
        for thr, floor, label in ((0.90, 0.5, "减半"), (0.95, 0.0, "清仓")):
            w = np.where(np.isnan(pct) | (pct < thr), 0.95, floor)
            m, _ = evaluate_window(frame, w, f"PE>{thr:.0%}{label}-{window}d", START, END)
            m["window"] = window
            m["threshold"] = thr
            robust.append(m)
    alt_windows = [("2019-11-08", "2024-11-06"), ("2020-11-09", "2025-11-06"), ("2021-11-08", "2026-11-06")]
    alt = []
    key_names = ["长期持有(95%)", "PE>90%减半(756d)", "PE>95%清仓(756d)", "底仓70%+回撤8%加满"]
    for start, end in alt_windows:
        for name in key_names:
            m, _ = evaluate_window(frame, variants[name], name, start, end)
            m["window"] = f"{start}~{end}"
            alt.append(m)

    payload = {
        "data": {"start": str(frame["date"].min().date()), "end": str(frame["date"].max().date()), "bars": n},
        "window": [START, END],
        "variant_table": results,
        "best": best_name,
        "yearly": yearly,
        "robust_percentile_window": robust,
        "alt_windows": alt,
    }
    (OUT / "results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    pd.set_option("display.width", 240)
    pd.set_option("display.float_format", lambda x: f"{x:.4f}")
    print("== 权重策略对比（最近五年，成本后，月度调仓） ==")
    print(table[["name", "annual_return", "max_drawdown", "sharpe", "sortino", "calmar", "trades", "avg_weight"]].to_string(index=False))
    print("\n== 分年度 ==")
    print(pd.DataFrame(yearly).to_string())
    print("\n== PE 分位窗口稳健性 ==")
    print(pd.DataFrame(robust)[["name", "annual_return", "max_drawdown", "sharpe"]].to_string(index=False))
    print("\n== 替代区间 ==")
    print(pd.DataFrame(alt)[["window", "name", "annual_return", "max_drawdown", "sharpe"]].to_string(index=False))


if __name__ == "__main__":
    main()
