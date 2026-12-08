"""T+0 纳指 ETF 隔夜反转 + 横截面缺口选择回测。

策略
----
1. 信号时点：A 股 09:30 开盘前，已知上一交易日纳斯达克综合指数（^IXIC）收益；
2. 若 ^IXIC 上一交易日收益 <= 阈值（默认 -0.1%），在 5 只纳指 T+0 ETF 中
   选择当日开盘缺口（open / prev_close - 1）最小的一只；
3. 09:30 开盘买入，当日 15:00 收盘卖出，不持有隔夜；
4. 成本：1 个最小变动价位（0.001 元）的往返价差 + 佣金 1bp + 滑点 2bp。

5 只标的：159509、513100、513300、159941、159632。
数据：Yahoo Finance 日线（2024-11-20 → 2026-11-19），60 分钟线校验异常日。
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
CLEAN_DIR = ROOT / "data" / "clean"
RESULTS_DIR = ROOT / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

START = pd.Timestamp("2024-11-20")
SPLIT = pd.Timestamp("2025-11-20")
UNIVERSE = [
    {"symbol": "159509", "name": "纳指科技ETF", "exchange": "SZ"},
    {"symbol": "513100", "name": "纳指ETF", "exchange": "SH"},
    {"symbol": "513300", "name": "纳斯达克100ETF", "exchange": "SH"},
    {"symbol": "159941", "name": "纳指ETF", "exchange": "SZ"},
    {"symbol": "159632", "name": "纳斯达克ETF", "exchange": "SZ"},
]
DEFAULT_PARAMS: dict[str, Any] = {
    "ixic_threshold": -0.001,
    "gap_max": None,
    "vol_min": 0.0,
    "stop_loss": 0.0,
    "take_profit": 0.0,
    "tick_size": 0.001,
    "commission_bps": 0.5,
    "slippage_bps": 1.0,
    "initial_capital": 1_000_000.0,
}


@dataclass(frozen=True)
class Trade:
    date: pd.Timestamp
    symbol: str
    name: str
    gap: float
    entry: float
    exit: float
    gross_return: float
    net_return: float
    cost: float
    exit_reason: str


def load_daily(symbol: str) -> pd.DataFrame:
    daily = pd.read_parquet(CLEAN_DIR / f"{symbol}_1d.parquet")
    daily["time"] = pd.to_datetime(daily["time"]).dt.normalize()
    daily = daily.set_index("time").sort_index()
    intraday = pd.read_parquet(CLEAN_DIR / f"{symbol}_60m.parquet")
    intraday["time"] = pd.to_datetime(intraday["time"])
    intraday = intraday.set_index("time").sort_index()
    agg = intraday.groupby(intraday.index.normalize()).agg(
        open_m=("open", "first"),
        high_m=("high", "max"),
        low_m=("low", "min"),
        close_m=("close", "last"),
    )
    joined = daily.join(agg, how="outer")
    bad = (
        joined["close"].isna()
        | joined["close_m"].isna()
        | (joined["volume"].fillna(0) <= 0)
        | ((joined["close_m"] / joined["close"] - 1).abs() > 0.03)
    )
    for column in ("open", "high", "low", "close"):
        joined[column] = joined[column].where(~bad, joined[f"{column}_m"])
    return joined[["open", "high", "low", "close", "volume", "amount"]]


def ixic_returns() -> pd.Series:
    frame = pd.read_parquet(CLEAN_DIR / "_IXIC_1d.parquet")
    frame["time"] = pd.to_datetime(frame["time"]).dt.normalize()
    frame = frame.set_index("time").sort_index()
    return frame["close"].pct_change(fill_method=None).dropna().rename("ixic")


def trading_calendar() -> pd.DatetimeIndex:
    dates = set()
    for item in UNIVERSE:
        dates.update(load_daily(item["symbol"]).index)
    return pd.DatetimeIndex(sorted(dates))


def build_panel() -> pd.DataFrame:
    """每个交易日 × 每只 ETF 的开盘缺口、成本、当日开收盘。"""
    frames = []
    for item in UNIVERSE:
        daily = load_daily(item["symbol"])
        frame = pd.DataFrame(
            {
                "date": daily.index,
                "symbol": item["symbol"],
                "name": item["name"],
                "open": daily["open"].to_numpy(),
                "high": daily["high"].to_numpy(),
                "low": daily["low"].to_numpy(),
                "close": daily["close"].to_numpy(),
                "volume": daily["volume"].to_numpy(),
            }
        )
        frame["prev_close"] = frame["close"].shift(1)
        frame["gap"] = frame["open"] / frame["prev_close"] - 1
        frame["prev_volume"] = frame["volume"].shift(1)
        frame["prev_vol_ratio"] = frame["prev_volume"] / frame["prev_volume"].rolling(20).median()
        price = float(daily["close"].median())
        frame["cost"] = 0.001 / price + (0.5 * 2 + 1.0 * 2) / 1e4
        frames.append(frame)
    panel = pd.concat(frames, ignore_index=True).dropna(subset=["open", "close", "gap"])
    panel["open_to_close"] = panel["close"] / panel["open"] - 1
    ixic = ixic_returns()
    left = pd.DataFrame({"date": panel["date"].drop_duplicates().sort_values()})
    right = ixic.reset_index().rename(columns={"time": "ixic_date"}).sort_values("ixic_date")
    merged = pd.merge_asof(
        left, right, left_on="date", right_on="ixic_date", direction="backward", allow_exact_matches=False
    ).set_index("date")["ixic"]
    panel = panel.merge(merged.rename("ixic"), left_on="date", right_index=True, how="left")
    return panel.sort_values(["date", "gap"])


def execute(
    panel: pd.DataFrame,
    params: dict[str, Any],
    cost_multiplier: float = 1.0,
    gap_floor: float | None = None,
) -> list[Trade]:
    trades: list[Trade] = []
    for date, group in panel.groupby("date"):
        if group["ixic"].isna().all():
            continue
        ixic = float(group["ixic"].iloc[0])
        if not np.isfinite(ixic) or ixic > params["ixic_threshold"]:
            continue
        candidates = group.dropna(subset=["gap", "open", "close"])
        if params.get("gap_max") is not None:
            candidates = candidates[candidates["gap"] <= params["gap_max"]]
        if gap_floor is not None:
            candidates = candidates[candidates["gap"] >= gap_floor]
        if params.get("vol_min"):
            candidates = candidates[candidates["prev_vol_ratio"] >= params["vol_min"]]
        if candidates.empty:
            continue
        row = candidates.sort_values("gap").iloc[0]
        entry = float(row["open"])
        if entry <= 0:
            continue
        # 可选盘中止损/止盈：用当日 60 分钟 bars 的高低价，先止损后止盈（保守）。
        exit_price = float(row["close"])
        reason = "close"
        if params["stop_loss"] > 0 or params["take_profit"] > 0:
            bars = load_daily(row["symbol"])
            # 用 60 分钟 bar 的 high/low 近似当日路径；这里仅用日线高低，作为压力测试。
            stop_price = entry * (1 - params["stop_loss"]) if params["stop_loss"] > 0 else None
            target_price = entry * (1 + params["take_profit"]) if params["take_profit"] > 0 else None
            if stop_price is not None and float(row["low"]) <= stop_price:
                exit_price = min(entry, stop_price)
                reason = "stop_loss"
            elif target_price is not None and float(row["high"]) >= target_price:
                exit_price = max(entry, target_price)
                reason = "take_profit"
        gross = exit_price / entry - 1
        cost = float(row["cost"]) * cost_multiplier
        trades.append(
            Trade(
                date=date,
                symbol=str(row["symbol"]),
                name=str(row["name"]),
                gap=float(row["gap"]),
                entry=entry,
                exit=exit_price,
                gross_return=float(gross),
                net_return=float(gross - cost),
                cost=cost,
                exit_reason=reason,
            )
        )
    return trades


def metrics(
    calendar: pd.DatetimeIndex,
    trades: list[Trade],
    initial: float,
    benchmark: pd.Series,
) -> tuple[dict[str, Any], pd.Series, pd.Series]:
    daily = pd.Series(0.0, index=calendar)
    exposure = pd.Series(0.0, index=calendar)
    for trade in trades:
        daily.loc[trade.date] = trade.net_return
        exposure.loc[trade.date] = 1.0
    equity = initial * (1 + daily).cumprod()
    total = float(equity.iloc[-1] / initial - 1)
    years = max(len(calendar) / 252, 1e-9)
    annual = float((1 + total) ** (1 / years) - 1)
    vol = float(daily.std(ddof=1) * math.sqrt(252))
    sharpe = float(daily.mean() / daily.std(ddof=1) * math.sqrt(252)) if daily.std(ddof=1) > 0 else 0.0
    downside = daily[daily < 0]
    sortino = float(daily.mean() / downside.std(ddof=1) * math.sqrt(252)) if len(downside) > 1 else 0.0
    drawdown = equity / equity.cummax() - 1
    max_dd = float(drawdown.min())
    calmar = float(annual / abs(max_dd)) if max_dd < 0 else 0.0
    nets = np.array([trade.net_return for trade in trades])
    wins = nets[nets > 0]
    losses = nets[nets < 0]
    benchmark_return = float(benchmark.iloc[-1] / benchmark.iloc[0] - 1) if len(benchmark) > 1 else 0.0
    metrics_dict = {
        "initial_capital": round(initial, 2),
        "final_equity": round(float(equity.iloc[-1]), 2),
        "total_return": round(total, 6),
        "annual_return": round(annual, 6),
        "benchmark_return": round(benchmark_return, 6),
        "excess_return": round(total - benchmark_return, 6),
        "annual_volatility": round(vol, 6),
        "sharpe_ratio": round(sharpe, 4),
        "sortino_ratio": round(sortino, 4),
        "calmar_ratio": round(calmar, 4),
        "max_drawdown": round(max_dd, 6),
        "max_drawdown_duration": int(_longest_drawdown(drawdown)),
        "win_rate": round(float((nets > 0).mean()), 4),
        "profit_factor": round(float(wins.sum() / abs(losses.sum())), 4) if len(losses) and losses.sum() != 0 else 0.0,
        "trade_count": len(trades),
        "avg_win": round(float(wins.mean()), 6) if len(wins) else 0.0,
        "avg_loss": round(float(losses.mean()), 6) if len(losses) else 0.0,
        "avg_holding_bars": 5.0,
        "turnover": round(len(trades) / years, 2),
        "total_commission": round(float(sum(trade.cost * initial for trade in trades)), 2),
        "avg_trade_return": round(float(nets.mean()), 6) if len(nets) else 0.0,
        "exposure": round(float(exposure.mean()), 3),
    }
    return metrics_dict, equity, drawdown


def _longest_drawdown(drawdown: pd.Series) -> int:
    longest = current = 0
    for value in drawdown:
        if value < 0:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def benchmark_curve() -> pd.Series:
    daily = load_daily("000300")
    close = daily["close"].dropna()
    return close


def run(
    params: dict[str, Any],
    cost_multiplier: float = 1.0,
    universe: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    panel = build_panel()
    if universe:
        symbols = {item["symbol"] for item in universe}
        panel = panel[panel["symbol"].isin(symbols)]
    panel = panel[panel["date"] >= START]
    trades = execute(panel, params, cost_multiplier)
    calendar = trading_calendar()
    calendar = calendar[calendar >= START]
    bench = benchmark_curve().reindex(calendar).ffill().bfill()
    metrics_dict, equity, drawdown = metrics(calendar, trades, params["initial_capital"], bench)
    result: dict[str, Any] = {
        "params": {**params, "cost_multiplier": cost_multiplier},
        "window": [str(calendar.min().date()), str(calendar.max().date())],
        "universe": universe or UNIVERSE,
        "metrics": metrics_dict,
        "per_symbol": {},
        "yearly": {},
        "phases": {},
    }
    daily = pd.Series(0.0, index=calendar)
    for trade in trades:
        daily.loc[trade.date] = trade.net_return
    for year, group in daily.groupby(daily.index.year):
        result["yearly"][str(year)] = round(float((1 + group).prod() - 1), 4)
    for label, mask in (
        ("train", daily.index < SPLIT),
        ("validation", daily.index >= SPLIT),
    ):
        subset = [trade for trade in trades if (trade.date < SPLIT) == (label == "train")]
        sub_daily = daily[mask]
        sub_equity = (1 + sub_daily).cumprod() * params["initial_capital"]
        sub_bench = bench[mask]
        sub_metrics, _, _ = metrics(
            daily.index[mask], subset, params["initial_capital"], sub_bench
        )
        result["phases"][label] = sub_metrics
    for item in (universe or UNIVERSE):
        subset = [trade for trade in trades if trade.symbol == item["symbol"]]
        nets = np.array([trade.net_return for trade in subset])
        result["per_symbol"][item["symbol"]] = {
            "name": item["name"],
            "trades": len(subset),
            "avg_net_bp": round(float(nets.mean()) * 1e4, 1) if len(nets) else 0.0,
            "win_rate": round(float((nets > 0).mean()), 3) if len(nets) else 0.0,
            "compound": round(float(np.prod(1 + nets) - 1), 3) if len(nets) else 0.0,
            "avg_cost_bp": round(float(np.mean([trade.cost for trade in subset])) * 1e4, 1) if subset else 0.0,
        }
    result["equity_curve"] = [
        {
            "time": f"{date.strftime('%Y-%m-%d')}T15:00",
            "equity": round(float(value), 2),
            "benchmark": round(float(bench.loc[date] / bench.iloc[0] * params["initial_capital"]), 2),
            "drawdown": round(float(drawdown.loc[date]), 6),
            "position": 1 if date in {trade.date for trade in trades} else 0,
        }
        for date, value in equity.items()
    ]
    result["trades"] = [
        {
            "date": str(trade.date.date()),
            "symbol": trade.symbol,
            "name": trade.name,
            "gap": round(trade.gap, 6),
            "entry_price": round(trade.entry, 4),
            "exit_price": round(trade.exit, 4),
            "gross_return": round(trade.gross_return, 6),
            "net_return": round(trade.net_return, 6),
            "cost_bp": round(trade.cost * 1e4, 1),
            "exit_reason": trade.exit_reason,
        }
        for trade in sorted(trades, key=lambda item: item.date)
    ]
    result["_daily"] = daily
    result["_equity"] = equity
    return result


def sensitivity(base: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for threshold in (-0.0005, -0.001, -0.002, -0.003, -0.005):
        params = {**base, "ixic_threshold": threshold}
        result = run(params)
        rows.append(
            {
                "kind": "threshold",
                "value": threshold,
                "total": result["metrics"]["total_return"],
                "train": result["phases"]["train"]["total_return"],
                "val": result["phases"]["validation"]["total_return"],
                "sharpe": result["metrics"]["sharpe_ratio"],
                "dd": result["metrics"]["max_drawdown"],
                "trades": result["metrics"]["trade_count"],
            }
        )
    for gap_max in (None, 0.0, -0.002, -0.005):
        params = {**base, "gap_max": gap_max}
        result = run(params)
        rows.append(
            {
                "kind": "gap_max",
                "value": gap_max,
                "total": result["metrics"]["total_return"],
                "train": result["phases"]["train"]["total_return"],
                "val": result["phases"]["validation"]["total_return"],
                "sharpe": result["metrics"]["sharpe_ratio"],
                "dd": result["metrics"]["max_drawdown"],
                "trades": result["metrics"]["trade_count"],
            }
        )
    for multiplier in (1.0, 1.5, 2.0):
        result = run(base, cost_multiplier=multiplier)
        rows.append(
            {
                "kind": "cost",
                "value": multiplier,
                "total": result["metrics"]["total_return"],
                "train": result["phases"]["train"]["total_return"],
                "val": result["phases"]["validation"]["total_return"],
                "sharpe": result["metrics"]["sharpe_ratio"],
                "dd": result["metrics"]["max_drawdown"],
                "trades": result["metrics"]["trade_count"],
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sensitivity", action="store_true")
    args = parser.parse_args()

    params = dict(DEFAULT_PARAMS)
    result = run(params)
    daily = result.pop("_daily")
    equity = result.pop("_equity")
    payload = {
        "generated_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(timespec="seconds"),
        "strategy": "纳指隔夜反转 + 5 只 T+0 纳指 ETF 缺口选择",
        **result,
    }
    if args.sensitivity:
        payload["sensitivity"] = sensitivity(params)
    (RESULTS_DIR / "nasdaq_gap.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    pd.DataFrame(payload["equity_curve"]).to_csv(RESULTS_DIR / "nasdaq_equity.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(payload["trades"]).to_csv(RESULTS_DIR / "nasdaq_trades.csv", index=False, encoding="utf-8-sig")
    daily.rename("return").to_csv(RESULTS_DIR / "nasdaq_daily.csv", encoding="utf-8-sig")
    print(json.dumps({k: payload[k] for k in ("window", "metrics", "phases", "per_symbol", "yearly")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
