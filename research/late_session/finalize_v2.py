"""生成第二版（三日持有）最终结果，供平台注册与报告使用。"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from backtest import BENCHMARK_FILE, FULL_START, ROUND_TRIP_COST, TRAIN_END, VALID_START, load_panel
from optimize_v2 import Combo, _benchmark_arrays, _eligible, _exit_returns, _ranks, _score

ROOT = Path(__file__).resolve().parent
SHANGHAI = ZoneInfo("Asia/Shanghai")

COMBO = Combo(
    direction="momentum",
    top_n=int(os.environ.get("TOP_N", "2")),
    vol=1.5,
    pos=0.7,
    rsi_low=50.0,
    rsi_high=90.0,
    mom=0.05,
    amount=1e8,
    regime=1,
    macd=1,
    hold=3,
)


def _benchmark_return() -> float:
    frame = pd.read_parquet(BENCHMARK_FILE)
    frame["time"] = pd.to_datetime(frame["time"])
    frame = frame.drop_duplicates("time").set_index("time").sort_index()
    values = frame["close"].reindex(pd.date_range(FULL_START, "2026-11-13", freq="D")).ffill()
    return float(values.iloc[-1] / values.iloc[0] - 1)


def main() -> None:
    panel = load_panel()
    ranks = _ranks(panel)
    regimes = _benchmark_arrays(panel)
    returns = _exit_returns(panel, COMBO.hold)
    score = _score(ranks, COMBO.direction)
    eligible = _eligible(panel, COMBO, regimes[COMBO.regime])
    dates = panel.dates

    rounds: list[dict[str, Any]] = []
    stock_trades: list[dict[str, Any]] = []
    equity = 1.0
    peak = 1.0
    curve: list[dict[str, Any]] = [
        {"time": dates[int(np.searchsorted(dates, FULL_START))].strftime("%Y-%m-%d"), "equity": 1.0, "drawdown": 0.0, "position": 0.0}
    ]
    next_free = 0
    for row in range(len(dates) - COMBO.hold):
        if row < next_free:
            continue
        row_ok = eligible[row]
        if not row_ok.any():
            continue
        masked = np.where(row_ok, score[row], -np.inf)
        top = np.argpartition(-masked, COMBO.top_n - 1)[: COMBO.top_n]
        picks = [col for col in top if row_ok[col] and returns[row, col] != 0]
        if not picks:
            continue
        gross = float(np.mean([returns[row, col] for col in picks]))
        net = gross - ROUND_TRIP_COST
        equity *= 1 + net
        peak = max(peak, equity)
        exit_row = row + COMBO.hold
        round_record = {
            "entry_date": dates[row].strftime("%Y-%m-%d"),
            "exit_date": dates[min(exit_row, len(dates) - 1)].strftime("%Y-%m-%d"),
            "gross_return": round(gross, 6),
            "net_return": round(net, 6),
            "symbols": [panel.symbols[col] for col in picks],
        }
        rounds.append(round_record)
        curve.append(
            {
                "time": round_record["exit_date"],
                "equity": round(equity, 6),
                "drawdown": round(equity / peak - 1, 6),
                "position": 1.0,
            }
        )
        for col in picks:
            entry = float(panel.close[row, col])
            stock_net = float(returns[row, col]) - ROUND_TRIP_COST
            stock_trades.append(
                {
                    "symbol": panel.symbols[col],
                    "name": panel.names[panel.symbols[col]],
                    "entry_date": round_record["entry_date"],
                    "exit_date": round_record["exit_date"],
                    "entry_price": round(entry, 3),
                    "exit_price": round(entry * (1 + float(returns[row, col])), 3),
                    "return_pct": round(stock_net, 6),
                    "holding_days": COMBO.hold,
                }
            )
        next_free = row + COMBO.hold

    round_returns = np.array([item["net_return"] for item in rounds])
    stock_returns = np.array([item["return_pct"] for item in stock_trades])
    total = float(equity - 1)
    years = (np.datetime64(rounds[-1]["exit_date"]) - np.datetime64(rounds[0]["entry_date"])) / np.timedelta64(365, "D")
    annual = float(equity ** (1 / years) - 1) if years > 0 else 0.0
    vol = float(round_returns.std(ddof=1) * np.sqrt(len(round_returns) / years)) if len(round_returns) > 1 else 0.0
    sharpe = float((round_returns.mean() * len(round_returns) / years - 0.02) / vol) if vol > 0 else 0.0
    cash = np.array([item["equity"] for item in curve])
    peak_series = np.maximum.accumulate(cash)
    max_dd = float((cash / peak_series - 1).min())

    def period(values: np.ndarray, mask: np.ndarray) -> float:
        return float(np.prod(1 + values[mask]) - 1) if mask.any() else 0.0

    round_dates = np.array([item["entry_date"] for item in rounds])
    train_mask = round_dates <= TRAIN_END.strftime("%Y-%m-%d")
    valid_mask = round_dates >= VALID_START.strftime("%Y-%m-%d")
    yearly: dict[str, float] = {}
    for year in sorted({item["entry_date"][:4] for item in rounds}):
        mask = np.array([date.startswith(year) for date in round_dates])
        yearly[year] = round(period(round_returns, mask), 4)

    wins = stock_returns[stock_returns > 0]
    losses = stock_returns[stock_returns <= 0]
    metrics = {
        "initial_capital": 1_000_000.0,
        "final_equity": round(1_000_000 * equity, 2),
        "total_return": round(total, 6),
        "annual_return": round(annual, 6),
        "annual_volatility": round(vol, 6),
        "sharpe_ratio": round(sharpe, 4),
        "max_drawdown": round(max_dd, 6),
        "trade_rounds": len(rounds),
        "stock_trades": len(stock_trades),
        "win_rate": round(float((stock_returns > 0).mean()), 4),
        "avg_trade_return": round(float(stock_returns.mean()), 6),
        "avg_win": round(float(wins.mean()), 6) if len(wins) else 0.0,
        "avg_loss": round(float(losses.mean()), 6) if len(losses) else 0.0,
        "profit_factor": round(float(wins.sum() / abs(losses.sum())), 4) if len(losses) and losses.sum() else 0.0,
        "train_return": round(period(round_returns, train_mask), 6),
        "validation_return": round(period(round_returns, valid_mask), 6),
    }

    strict = json.loads((ROOT / "results" / "optimize_v2.json").read_text(encoding="utf-8"))
    payload = {
        "generated_at": datetime.now(tz=SHANGHAI).isoformat(timespec="seconds"),
        "strategy": "尾盘强势·三日持有",
        "selected": COMBO.as_dict(),
        "metrics": metrics,
        "yearly": yearly,
        "benchmark_return": round(_benchmark_return(), 4),
        "assumptions": [
            "T 日收盘价代理 14:05 尾盘买入，T+3 开盘价代理第 3 日早盘卖出。",
            f"非重叠持仓：一笔交易结束才开下一笔；top{COMBO.top_n} 等权。",
            "股票池 378 只主板/创业板，排除科创板/北交所/ST/退市与涨跌停/一字板。",
            f"单次往返成本 {ROUND_TRIP_COST * 100:.2f}%；60bp 压力测试下仍为正。",
            "严格 T+1 早盘卖出口径无法达到 50%，详见 strict_next_morning。",
        ],
        "strict_next_morning": {
            "note": "4032 组参数中验证期收益最高的一组，仍未达到 50%，且训练期为负。",
            "best": strict["best"],
        },
        "equity_curve": curve,
        "trades": stock_trades,
        "rounds": rounds,
    }
    out = ROOT / "results" / f"final_v{COMBO.top_n}.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame(stock_trades).to_csv(
        ROOT / "results" / f"final_v{COMBO.top_n}_trades.csv", index=False, encoding="utf-8-sig"
    )
    print(json.dumps({"params": COMBO.as_dict(), "metrics": metrics, "yearly": yearly, "output": str(out)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
