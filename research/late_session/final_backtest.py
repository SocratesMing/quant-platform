"""在因子扫描结论上落地 3 个可解释规则，做训练/验证/全样本对照。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from backtest import (
    FULL_START,
    ROUND_TRIP_COST,
    TRAIN_END,
    VALID_START,
    Panel,
    _metrics,
    _pick_and_returns,
    _slice,
    _trade_stats,
    load_panel,
)

ROOT = Path(__file__).resolve().parent
SHANGHAI = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class Rule:
    key: str
    name: str
    top_n: int
    vol_min: float
    vol_max: float
    pos_min: float
    pos_max: float
    rsi_min: float
    rsi_max: float
    mom_min: float
    mom_max: float
    ma20_min: float
    ma20_max: float
    atr_min: float
    atr_max: float
    amount_min: float
    trend: str
    score: str
    market_filter: bool
    min_score: float = -9.0


RULES = (
    Rule(
        key="low_vol_reversal",
        name="低波动反转：缩量回踩、低 ATR",
        top_n=3,
        vol_min=0.0,
        vol_max=1.0,
        pos_min=0.0,
        pos_max=0.5,
        rsi_min=30.0,
        rsi_max=55.0,
        mom_min=-0.08,
        mom_max=0.02,
        ma20_min=-0.08,
        ma20_max=0.01,
        atr_min=0.008,
        atr_max=0.035,
        amount_min=5e7,
        trend="none",
        score="quiet",
        market_filter=True,
    ),
    Rule(
        key="mild_volume_reversal",
        name="温和放量回踩：中量比、低收盘位置",
        top_n=3,
        vol_min=0.8,
        vol_max=1.4,
        pos_min=0.2,
        pos_max=0.55,
        rsi_min=38.0,
        rsi_max=62.0,
        mom_min=-0.04,
        mom_max=0.04,
        ma20_min=-0.05,
        ma20_max=0.03,
        atr_min=0.008,
        atr_max=0.04,
        amount_min=5e7,
        trend="none",
        score="balance",
        market_filter=True,
    ),
    Rule(
        key="strong_close_momentum",
        name="强势尾盘动量：放量、高收盘位置",
        top_n=3,
        vol_min=1.2,
        vol_max=9.0,
        pos_min=0.65,
        pos_max=1.0,
        rsi_min=50.0,
        rsi_max=82.0,
        mom_min=0.0,
        mom_max=0.12,
        ma20_min=0.0,
        ma20_max=0.5,
        atr_min=0.015,
        atr_max=0.09,
        amount_min=5e7,
        trend="ma",
        score="momentum",
        market_filter=True,
    ),
)


def _rank(panel: Panel, key: str) -> np.ndarray:
    return pd.DataFrame(panel.indicators[key]).rank(axis=1, pct=True).to_numpy()


def _score(panel: Panel, rule: Rule) -> np.ndarray:
    vol = _rank(panel, "vol_ratio")
    pos = _rank(panel, "close_pos")
    mom = _rank(panel, "mom5")
    rsi = _rank(panel, "rsi6")
    trend = _rank(panel, "ma20_dev")
    atr = _rank(panel, "atr_pct")
    if rule.score == "momentum":
        return 0.30 * vol + 0.25 * pos + 0.15 * mom + 0.15 * trend + 0.10 * rsi - 0.05 * atr
    if rule.score == "quiet":
        return -0.55 * atr - 0.25 * pos - 0.10 * vol + 0.10 * rsi
    return 0.25 * vol - 0.35 * pos - 0.25 * atr + 0.10 * mom + 0.05 * rsi


def _eligible(panel: Panel, rule: Rule) -> np.ndarray:
    ind = panel.indicators
    mask = (
        panel.has_bar
        & (panel.close > 0)
        & (panel.volume > 0)
        & (panel.amount >= rule.amount_min)
        & ind["not_limit"]
        & (ind["vol_ratio"] >= rule.vol_min)
        & (ind["vol_ratio"] <= rule.vol_max)
        & (ind["close_pos"] >= rule.pos_min)
        & (ind["close_pos"] <= rule.pos_max)
        & (ind["rsi6"] >= rule.rsi_min)
        & (ind["rsi6"] <= rule.rsi_max)
        & (ind["mom5"] >= rule.mom_min)
        & (ind["mom5"] <= rule.mom_max)
        & (ind["ma20_dev"] >= rule.ma20_min)
        & (ind["ma20_dev"] <= rule.ma20_max)
        & (ind["atr_pct"] >= rule.atr_min)
        & (ind["atr_pct"] <= rule.atr_max)
    )
    if rule.trend == "ma":
        mask &= ind["trend_a"]
    mask[:60, :] = False
    if rule.market_filter:
        mask &= panel.benchmark_ok[:, None]
    return mask


def evaluate(panel: Panel, rule: Rule) -> dict[str, Any]:
    score = _score(panel, rule)
    eligible = _eligible(panel, rule)
    daily, picks = _pick_and_returns(score, eligible, panel.trade_return, rule.top_n, rule.min_score)
    daily = daily[:-1]
    picks = picks[:-1]
    dates = panel.dates
    start_row = int(np.searchsorted(dates, FULL_START))
    return {
        "key": rule.key,
        "name": rule.name,
        "rule": rule.__dict__,
        "train": _metrics(_slice(dates, daily, FULL_START, TRAIN_END)),
        "validation": _metrics(_slice(dates, daily, VALID_START, dates[-1])),
        "full": _metrics(_slice(dates, daily, FULL_START, dates[-1])),
        "trade_stats": _trade_stats(
            panel.trade_return[start_row:-1], picks[start_row:], dates[start_row:-1]
        ),
        "_daily": daily,
        "_picks": picks,
    }


def curve_and_trades(panel: Panel, result: dict[str, Any]) -> tuple[list[dict], list[dict]]:
    dates = panel.dates
    start_row = int(np.searchsorted(dates, FULL_START))
    daily = result.pop("_daily")[start_row:]
    picks = result.pop("_picks")[start_row:]
    equity = np.cumprod(1 + daily)
    curve: list[dict[str, Any]] = []
    peak = 0.0
    for day, value in zip(dates[start_row:-1], equity, strict=False):
        peak = max(peak, float(value))
        curve.append(
            {
                "time": day.strftime("%Y-%m-%d"),
                "equity": round(float(value), 6),
                "drawdown": round(float(value / peak - 1) if peak > 0 else 0.0, 6),
                "position": 1.0 if picks[len(curve)].sum() > 0 else 0.0,
            }
        )
    trades: list[dict[str, Any]] = []
    rows, cols = np.nonzero(picks)
    for row, col in zip(rows, cols, strict=False):
        g = row + start_row
        entry = float(panel.close[g, col])
        gross = float(panel.trade_return[g, col])
        if entry <= 0 or gross == 0:
            continue
        trades.append(
            {
                "symbol": panel.symbols[col],
                "name": panel.names[panel.symbols[col]],
                "entry_date": dates[g].strftime("%Y-%m-%d"),
                "exit_date": dates[g + 1].strftime("%Y-%m-%d"),
                "entry_price": round(entry, 3),
                "exit_price": round(entry * (1 + gross), 3),
                "return_pct": round(gross - ROUND_TRIP_COST, 6),
                "holding_days": 1,
            }
        )
    trades.sort(key=lambda item: item["entry_date"])
    return curve, trades


def main() -> None:
    panel = load_panel()
    results = [evaluate(panel, rule) for rule in RULES]
    best = max(
        results,
        key=lambda item: (
            item["validation"].get("total_return", -9),
            item["validation"].get("sharpe", -9),
        ),
    )
    curve, trades = curve_and_trades(panel, best)
    for item in results:
        item.pop("_daily", None)
        item.pop("_picks", None)

    frame = pd.DataFrame(
        [
            {
                "rule": item["key"],
                "name": item["name"],
                "train_return": item["train"]["total_return"],
                "train_sharpe": item["train"]["sharpe"],
                "valid_return": item["validation"]["total_return"],
                "valid_sharpe": item["validation"]["sharpe"],
                "full_return": item["full"]["total_return"],
                "full_sharpe": item["full"]["sharpe"],
                "full_maxdd": item["full"]["max_drawdown"],
                "trades": item["trade_stats"].get("trades", 0),
                "win_rate": item["trade_stats"].get("win_rate", 0),
                "avg_trade_bp": round(item["trade_stats"].get("avg_trade_return", 0) * 1e4, 2),
            }
            for item in results
        ]
    )
    print(frame.to_string(index=False))

    payload = {
        "generated_at": datetime.now(tz=SHANGHAI).isoformat(timespec="seconds"),
        "universe": {
            "symbols": len(panel.symbols),
            "start": panel.dates[60].strftime("%Y-%m-%d"),
            "end": panel.dates[-1].strftime("%Y-%m-%d"),
        },
        "assumptions": [
            "T 日收盘价代理 14:05 尾盘买入价，T+1 开盘价代理 10:00 早盘卖出价。",
            "前复权日线；排除 ST/退市、科创板、北交所、涨停/跌停/一字板。",
            f"单次往返成本 {ROUND_TRIP_COST * 100:.2f}%。",
        ],
        "selected": best["key"],
        "variants": results,
        "equity_curve": curve,
        "trades": trades,
    }
    out = ROOT / "results" / "final_results.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame(trades).to_csv(ROOT / "results" / "final_trades.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(curve).to_csv(ROOT / "results" / "final_equity.csv", index=False, encoding="utf-8-sig")
    print(f"\n选中 {best['key']}，结果写入 {out}")


if __name__ == "__main__":
    main()
