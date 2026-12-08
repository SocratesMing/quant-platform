"""纳指隔夜反转 T+0 策略的选品与日内结构分析。

输出：
- results/nasdaq_analysis.json
- results/nasdaq_signal_quintiles.csv
- results/nasdaq_gap_ranks.csv
- results/nasdaq_universe.csv
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from backtest_nasdaq import CLEAN_DIR, RESULTS_DIR, UNIVERSE, build_panel, load_daily

START = pd.Timestamp("2024-11-20")


def universe_stats() -> list[dict[str, object]]:
    rows = []
    ixic = pd.read_parquet(CLEAN_DIR / "_IXIC_1d.parquet")
    ixic["time"] = pd.to_datetime(ixic["time"]).dt.normalize()
    ixic = ixic.set_index("time").sort_index()["close"].pct_change(fill_method=None).dropna().rename("ixic")
    ixic_frame = ixic.reset_index().rename(columns={"time": "ixic_date"}).sort_values("ixic_date")
    for item in UNIVERSE:
        daily = load_daily(item["symbol"])
        daily = daily[daily.index >= START]
        price = float(daily["close"].median())
        amount = daily["volume"].fillna(0) * daily["close"]
        daily_return = daily["close"].pct_change(fill_method=None).dropna()
        left = pd.DataFrame({"date": daily_return.index}).sort_values("date")
        previous = pd.merge_asof(
            left,
            ixic_frame,
            left_on="date",
            right_on="ixic_date",
            direction="backward",
            allow_exact_matches=False,
        ).set_index("date")["ixic"]
        joined = pd.DataFrame({"etf": daily_return, "prev_ixic": previous}).dropna()
        rows.append(
            {
                "symbol": item["symbol"],
                "name": item["name"],
                "exchange": item["exchange"],
                "median_price": round(price, 3),
                "median_daily_amount_m": round(float(amount.median()) / 1e6, 1),
                "median_daily_range_bp": round(
                    float(((daily["high"] - daily["low"]) / daily["close"]).median()) * 1e4, 0
                ),
                "tick_cost_bp": round(0.001 / price * 1e4 + 3, 1),
                "corr_prev_ixic": round(float(joined["etf"].corr(joined["prev_ixic"])), 3)
                if len(joined) > 30
                else None,
                "beta_prev_ixic": round(
                    float(joined["etf"].cov(joined["prev_ixic"]) / joined["prev_ixic"].var()), 3
                )
                if len(joined) > 30
                else None,
            }
        )
    return rows


def signal_quintiles(panel: pd.DataFrame) -> list[dict[str, object]]:
    rows = []
    for symbol, group in panel.groupby("symbol"):
        group = group.dropna(subset=["ixic", "open_to_close"]).copy()
        group["q"] = pd.qcut(group["ixic"], 5, labels=False, duplicates="drop")
        for q, bucket in group.groupby("q"):
            rows.append(
                {
                    "symbol": symbol,
                    "quintile": int(q) + 1,
                    "n": len(bucket),
                    "ixic_mean_bp": round(float(bucket["ixic"].mean()) * 1e4, 0),
                    "oc_mean_bp": round(float(bucket["open_to_close"].mean()) * 1e4, 1),
                    "win": round(float((bucket["open_to_close"] > 0).mean()), 3),
                    "t": round(
                        float(bucket["open_to_close"].mean() / (bucket["open_to_close"].std(ddof=1) / len(bucket) ** 0.5)),
                        2,
                    ),
                }
            )
    return rows


def gap_ranks(panel: pd.DataFrame) -> list[dict[str, object]]:
    subset = panel[(panel["ixic"] <= -0.001)].dropna(subset=["gap", "open_to_close"]).copy()
    subset["rank"] = subset.groupby("date")["gap"].rank(method="first")
    rows = []
    for rank, group in subset.groupby("rank"):
        net = group["open_to_close"] - group["cost"]
        rows.append(
            {
                "rank": int(rank),
                "n": len(group),
                "gap_mean_bp": round(float(group["gap"].mean()) * 1e4, 1),
                "oc_mean_bp": round(float(group["open_to_close"].mean()) * 1e4, 1),
                "net_mean_bp": round(float(net.mean()) * 1e4, 1),
                "win": round(float((net > 0).mean()), 3),
                "t": round(float(net.mean() / (net.std(ddof=1) / len(net) ** 0.5)), 2),
            }
        )
    return rows


def volume_effect(panel: pd.DataFrame) -> list[dict[str, object]]:
    subset = panel[(panel["ixic"] <= -0.001)].dropna(subset=["gap", "open_to_close", "prev_vol_ratio"]).copy()
    subset["rank"] = subset.groupby("date")["gap"].rank(method="first")
    selected = subset[subset["rank"] == 1].copy()
    median = float(selected["prev_vol_ratio"].median())
    selected["bucket"] = np.where(selected["prev_vol_ratio"] >= median, "high", "low")
    rows = []
    for bucket, group in selected.groupby("bucket"):
        net = group["open_to_close"] - group["cost"]
        rows.append(
            {
                "bucket": bucket,
                "n": len(group),
                "prev_vol_ratio_mean": round(float(group["prev_vol_ratio"].mean()), 2),
                "gap_mean_bp": round(float(group["gap"].mean()) * 1e4, 1),
                "net_mean_bp": round(float(net.mean()) * 1e4, 1),
                "win": round(float((net > 0).mean()), 3),
                "t": round(float(net.mean() / (net.std(ddof=1) / len(net) ** 0.5)), 2),
            }
        )
    return rows


def strategy_correlation() -> dict[str, object]:
    daily_path = RESULTS_DIR / "nasdaq_daily.csv"
    if not daily_path.exists():
        return {}
    strategy = pd.read_csv(daily_path, index_col=0)["return"]
    strategy.index = pd.to_datetime(strategy.index)
    hs300 = load_daily("000300")["close"].pct_change(fill_method=None)
    ixic = pd.read_parquet(CLEAN_DIR / "_IXIC_1d.parquet")
    ixic["time"] = pd.to_datetime(ixic["time"]).dt.normalize()
    ixic = ixic.set_index("time")["close"].pct_change(fill_method=None).dropna().rename("ixic")
    ixic_frame = ixic.reset_index().rename(columns={"time": "ixic_date"}).sort_values("ixic_date")
    left = pd.DataFrame({"date": strategy.index}).sort_values("date")
    previous = pd.merge_asof(
        left,
        ixic_frame,
        left_on="date",
        right_on="ixic_date",
        direction="backward",
        allow_exact_matches=False,
    ).set_index("date")["ixic"]
    joined = pd.DataFrame({"strategy": strategy, "hs300": hs300, "prev_ixic": previous}).dropna()
    if joined.empty:
        return {}
    return {
        "n": len(joined),
        "corr_hs300": round(float(joined["strategy"].corr(joined["hs300"])), 3),
        "beta_hs300": round(float(joined["strategy"].cov(joined["hs300"]) / joined["hs300"].var()), 3),
        "corr_prev_ixic": round(float(joined["strategy"].corr(joined["prev_ixic"])), 3),
        "beta_prev_ixic": round(float(joined["strategy"].cov(joined["prev_ixic"]) / joined["prev_ixic"].var()), 3),
    }


def main() -> None:
    panel = build_panel()
    panel = panel[panel["date"] >= START]
    universe = universe_stats()
    quintiles = signal_quintiles(panel)
    ranks = gap_ranks(panel)
    volume = volume_effect(panel)
    correlation = strategy_correlation()

    payload = {
        "generated_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(timespec="seconds"),
        "universe": universe,
        "signal_quintiles": quintiles,
        "gap_ranks": ranks,
        "volume_effect": volume,
        "strategy_correlation": correlation,
        "strategy": {
            "signal": "上一交易日 ^IXIC 收益 <= -0.1%",
            "selection": "5 只纳指 T+0 ETF 中当日开盘缺口最小（跌得最多）的一只",
            "entry": "09:30 开盘买入",
            "exit": "当日 15:00 收盘卖出，不隔夜",
            "cost": "tick 往返 + 佣金 1bp + 滑点 2bp",
        },
    }
    (RESULTS_DIR / "nasdaq_analysis.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    pd.DataFrame(universe).to_csv(RESULTS_DIR / "nasdaq_universe.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(quintiles).to_csv(RESULTS_DIR / "nasdaq_signal_quintiles.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(ranks).to_csv(RESULTS_DIR / "nasdaq_gap_ranks.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(volume).to_csv(RESULTS_DIR / "nasdaq_volume.csv", index=False, encoding="utf-8-sig")

    print("=== 5 只纳指 ETF ===")
    print(pd.DataFrame(universe).to_string(index=False))
    print("\n=== 纳指信号分位（开→收，bp） ===")
    print(pd.DataFrame(quintiles).to_string(index=False))
    print("\n=== 缺口排名（1=跌得最多） ===")
    print(pd.DataFrame(ranks).to_string(index=False))
    print("\n=== 前一日量能（选中标的） ===")
    print(pd.DataFrame(volume).to_string(index=False))
    print("\n=== 策略相关性 ===")
    print(pd.DataFrame([correlation]).to_string(index=False))


if __name__ == "__main__":
    main()
