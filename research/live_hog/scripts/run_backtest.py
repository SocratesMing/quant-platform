"""生猪多模型策略：最近两年回测。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lh.backtest import ContractSpec, run_backtest  # noqa: E402
from lh.continuous import load_continuous  # noqa: E402
from lh.strategy import Params, generate_signals  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2024-11-19")
    parser.add_argument("--end", default="2026-11-19")
    parser.add_argument("--capital", type=float, default=250_000)
    parser.add_argument("--lots", type=int, default=1)
    parser.add_argument("--threshold", type=float, default=None)
    parser.add_argument("--min-agree", type=int, default=None)
    parser.add_argument("--out", default="output/backtest")
    args = parser.parse_args()

    df = load_continuous(ROOT / "data" / "raw" / "LH_continuous.csv")
    if df.empty:
        raise SystemExit("连续合约为空，请先运行 scripts/build_continuous.py")
    params = Params()
    if args.threshold is not None:
        params.enter_threshold = args.threshold
    if args.min_agree is not None:
        params.min_agree = args.min_agree

    targets, sub_targets, scores = generate_signals(df, params)
    result = run_backtest(
        df,
        targets,
        start_date=args.start,
        end_date=args.end,
        initial_capital=args.capital,
        lots=args.lots,
        spec=ContractSpec(),
        params={"enter_threshold": params.enter_threshold, "min_agree": params.min_agree},
    )

    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    result.equity.to_csv(out / "equity.csv", index=False, encoding="utf-8")
    result.trades.to_csv(out / "trades.csv", index=False, encoding="utf-8")
    sig = df[["date", "close", "main_contract", "roll"]].copy()
    sig["target"] = targets[: len(sig)]
    for name, values in sub_targets.items():
        sig[f"{name}_target"] = values[: len(sig)]
    sig.to_csv(out / "signals.csv", index=False, encoding="utf-8")
    (out / "metrics.json").write_text(
        json.dumps(result.metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("=" * 64)
    print("生猪 LH 多模型策略回测", args.start, "~", args.end)
    print(json.dumps(result.metrics, ensure_ascii=False, indent=2))
    if not result.trades.empty:
        print("\n最近交易：")
        print(result.trades.tail(12).to_string(index=False))
    print("\n年度收益：")
    eq = result.equity.copy()
    eq["date"] = pd.to_datetime(eq["date"])
    yearly = eq.set_index("date")["equity"].resample("YE").last()
    yearly = yearly / yearly.shift(1).fillna(args.capital) - 1
    print((yearly * 100).round(2).to_string())
    print(f"\n输出目录：{out}")


if __name__ == "__main__":
    main()
