# -*- coding: utf-8 -*-
"""生猪反转趋势策略：样本内（IS）参数寻优 + 样本外（OOS）报告。

协议
----
- 只在 IS（默认 2021-07-01 ~ 2024-12-31）上选择参数，OOS（2025-01-01 ~ 最新）只报告；
- 为防止过拟合，IS 再切成前后两段（2021-07~2023-06、2023-07~2024-12），
  排序分数 = IS 夏普 + 0.5 × min(前段夏普, 后段夏普)，同时要求 IS 交易次数 ≥12、
  IS 最大回撤不超过 35%；
- 随机搜索固定种子，结果可复现；仓单权重也在候选内，可自动判断仓单因子的增量。

用法::

    python scripts/optimize_reversal.py --n 1500
    python scripts/optimize_reversal.py --n 300 --seed 7 --out output/optimization
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lh.backtest import ContractSpec, run_backtest  # noqa: E402
from lh.continuous import load_continuous  # noqa: E402
from lh.receipts import load_receipts  # noqa: E402
from lh.reversal import ReversalParams, generate_reversal_signals  # noqa: E402

MACD_CHOICES = [(8, 21, 5), (12, 26, 9), (16, 34, 9)]


def sample_params(rng: random.Random) -> ReversalParams:
    ema_fast = rng.choice([10, 15, 20, 30, 40])
    ema_slow = rng.choice([40, 60, 90, 120, 150])
    if ema_slow <= ema_fast:
        ema_slow = ema_fast + 20
    macd = rng.choice(MACD_CHOICES)
    entry = rng.choice([0.20, 0.25, 0.30, 0.35, 0.40, 0.50])
    exit_ = rng.choice([0.0, 0.05, 0.10, 0.15, 0.20, 0.30])
    if exit_ >= entry:
        exit_ = max(0.0, round(entry - 0.10, 2))
    return ReversalParams(
        ema_fast=ema_fast,
        ema_slow=ema_slow,
        macd_fast=macd[0],
        macd_slow=macd[1],
        macd_signal=macd[2],
        adx_min=rng.choice([0.0, 10.0, 12.0, 15.0, 18.0, 22.0]),
        don_n=rng.choice([10, 20, 30, 55]),
        slope_n=rng.choice([10, 20, 30, 45]),
        entry_threshold=entry,
        exit_threshold=exit_,
        min_agree=rng.choice([2, 3, 4]),
        confirm_days=rng.choice([1, 2, 3]),
        atr_stop=rng.choice([2.5, 3.0, 3.5, 4.0, 5.0, 6.0]),
        ma_filter_n=rng.choice([0, 120, 200]),
        receipt_weight=rng.choice([0.0, 0.10, 0.20, 0.30]),
        receipt_gate=rng.choice([0.3, 0.5, 0.7]),
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="生猪反转策略 IS 寻优")
    ap.add_argument("--n", type=int, default=1500, help="随机搜索次数")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--capital", type=float, default=250_000.0)
    ap.add_argument("--is-start", default="2021-07-01")
    ap.add_argument("--is-end", default="2024-12-31")
    ap.add_argument("--split", default="2023-06-30", help="IS 前后两段的分界")
    ap.add_argument("--oos-start", default="2025-01-01")
    ap.add_argument("--end", default=None, help="数据截止，默认最新")
    ap.add_argument("--out", default="output/optimization")
    args = ap.parse_args()

    df = load_continuous(ROOT / "data" / "raw" / "LH_continuous.csv")
    if df.empty:
        raise SystemExit("连续合约为空，请先运行 scripts/build_continuous.py")
    receipts = load_receipts(ROOT / "data" / "raw" / "lh_receipts.csv")
    end = args.end or str(df["date"].iloc[-1])
    spec = ContractSpec()

    rng = random.Random(args.seed)
    rows: list[dict] = []
    seen: set[tuple] = set()
    total = int(args.n)
    for t in range(total):
        p = sample_params(rng)
        key = tuple(sorted((k, v) for k, v in p.to_dict().items() if k != "weights"))
        if key in seen:
            continue
        seen.add(key)
        signals = generate_reversal_signals(df, receipts, p)["target"].to_numpy()
        is_m = run_backtest(df, signals, start_date=args.is_start, end_date=args.is_end,
                            initial_capital=args.capital, lots=1, spec=spec).metrics
        if is_m["trades"] < 12 or is_m["max_drawdown"] < -0.35:
            continue
        a = run_backtest(df, signals, start_date=args.is_start, end_date=args.split,
                         initial_capital=args.capital, lots=1, spec=spec).metrics
        b = run_backtest(df, signals, start_date="2023-07-01", end_date=args.is_end,
                         initial_capital=args.capital, lots=1, spec=spec).metrics
        oos = run_backtest(df, signals, start_date=args.oos_start, end_date=end,
                           initial_capital=args.capital, lots=1, spec=spec).metrics
        robust = float(is_m["sharpe"]) + 0.5 * min(float(a["sharpe"]), float(b["sharpe"]))
        row = {
            **{k: v for k, v in p.to_dict().items() if k != "weights"},
            "is_total_return": is_m["total_return"],
            "is_cagr": is_m["cagr"],
            "is_mdd": is_m["max_drawdown"],
            "is_sharpe": is_m["sharpe"],
            "is_calmar": is_m["calmar"],
            "is_trades": is_m["trades"],
            "is_win_rate": is_m["win_rate"],
            "sub1_sharpe": a["sharpe"],
            "sub1_trades": a["trades"],
            "sub2_sharpe": b["sharpe"],
            "sub2_trades": b["trades"],
            "robust_score": round(robust, 4),
            "oos_total_return": oos["total_return"],
            "oos_cagr": oos["cagr"],
            "oos_mdd": oos["max_drawdown"],
            "oos_sharpe": oos["sharpe"],
            "oos_trades": oos["trades"],
            "oos_win_rate": oos["win_rate"],
        }
        rows.append(row)
        if (t + 1) % 100 == 0:
            best = max(rows, key=lambda r: r["robust_score"]) if rows else None
            print(f"  {t + 1}/{total} 有效 {len(rows)}，当前最佳 robust={best['robust_score']:.2f}" if best else f"  {t + 1}/{total}")

    if not rows:
        raise SystemExit("没有满足约束的候选参数")
    table = pd.DataFrame(rows).sort_values("robust_score", ascending=False).reset_index(drop=True)
    out_dir = ROOT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    table.to_csv(out_dir / "reversal_search.csv", index=False, encoding="utf-8")
    # robust_score 前 1% 视为并列，用 IS Sharpe / IS 回撤做 tie-break（仍只用 IS，不碰 OOS）
    band = table[table["robust_score"] >= table["robust_score"].iloc[0] - 0.01]
    band = band.sort_values(["is_sharpe", "is_mdd"], ascending=[False, False])
    best_row = band.iloc[0].to_dict()

    param_names = list(ReversalParams().__dict__.keys())
    best_params = {k: best_row[k] for k in param_names if k in best_row and k != "weights"}
    best_params["weights"] = ReversalParams().weights
    cast = {}
    int_fields = {"ema_fast", "ema_slow", "macd_fast", "macd_slow", "macd_signal", "adx_n",
                  "don_n", "slope_n", "min_agree", "confirm_days", "atr_n", "ma_filter_n", "receipt_lag"}
    for k, v in best_params.items():
        if k == "weights":
            cast[k] = v
        elif k in int_fields:
            cast[k] = int(v)
        else:
            cast[k] = float(v)
    best = ReversalParams(**cast)

    sig = generate_reversal_signals(df, receipts, best)["target"].to_numpy()
    is_m = run_backtest(df, sig, start_date=args.is_start, end_date=args.is_end,
                        initial_capital=args.capital, lots=1, spec=spec).metrics
    oos_m = run_backtest(df, sig, start_date=args.oos_start, end_date=end,
                         initial_capital=args.capital, lots=1, spec=spec).metrics

    # 仓单消融：同一组参数把仓单权重设为 0
    p_no_rec = ReversalParams(**{**best_params, "receipt_weight": 0.0})
    sig_no = generate_reversal_signals(df, receipts, p_no_rec)["target"].to_numpy()
    is_no = run_backtest(df, sig_no, start_date=args.is_start, end_date=args.is_end,
                         initial_capital=args.capital, lots=1, spec=spec).metrics
    oos_no = run_backtest(df, sig_no, start_date=args.oos_start, end_date=end,
                          initial_capital=args.capital, lots=1, spec=spec).metrics

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "protocol": {
            "is": [args.is_start, args.is_end],
            "split": args.split,
            "oos": [args.oos_start, end],
            "capital": args.capital,
            "lots": 1,
            "contract_spec": spec.__dict__,
            "n_candidates": total,
            "valid_candidates": int(len(table)),
            "seed": args.seed,
            "selection": "IS Sharpe + 0.5*min(sub1 Sharpe, sub2 Sharpe); tie-break within 0.01 by IS Sharpe then IS MDD; OOS report-only",
            "constraints": "IS trades>=12, IS MDD>=-35%",
        },
        "best_params": best.to_dict(),
        "is": is_m,
        "oos": oos_m,
        "receipt_ablation": {
            "with_receipt": {"is": is_m, "oos": oos_m},
            "without_receipt": {"is": is_no, "oos": oos_no},
            "note": "同参数下把仓单权重设为 0，用于衡量仓单因子的增量",
        },
        "top10": table.head(10).to_dict(orient="records"),
        "generated_signals": {
            "rows": int(len(sig)),
            "last_date": str(df["date"].iloc[-1]),
            "last_target": int(sig[-1]),
        },
    }
    (out_dir / "best_params.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                                              encoding="utf-8")
    print("\n最佳参数：")
    print(json.dumps(best.to_dict(), ensure_ascii=False, indent=2))
    print(f"IS : 收益 {is_m['total_return']:.2%} | 回撤 {is_m['max_drawdown']:.2%} | Sharpe {is_m['sharpe']} | 交易 {is_m['trades']}")
    print(f"OOS: 收益 {oos_m['total_return']:.2%} | 回撤 {oos_m['max_drawdown']:.2%} | Sharpe {oos_m['sharpe']} | 交易 {oos_m['trades']}")
    print(f"仓单消融 IS Sharpe {is_m['sharpe']} → {is_no['sharpe']}；OOS Sharpe {oos_m['sharpe']} → {oos_no['sharpe']}")
    print(f"输出：{out_dir / 'best_params.json'}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
