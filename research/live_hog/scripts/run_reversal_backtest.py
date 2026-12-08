# -*- coding: utf-8 -*-
"""生猪反转趋势策略回测脚本（使用寻优后的参数）。

用法::

    python scripts/run_reversal_backtest.py
    python scripts/run_reversal_backtest.py --params output/optimization/best_params.json
    python scripts/run_reversal_backtest.py --start 2021-07-01 --end 2024-12-31
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lh.backtest import ContractSpec, run_backtest  # noqa: E402
from lh.continuous import load_continuous  # noqa: E402
from lh.receipts import load_receipts  # noqa: E402
from lh.reversal import ReversalParams, generate_reversal_signals  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="生猪反转趋势策略回测")
    ap.add_argument("--params", default="output/optimization/best_params.json")
    ap.add_argument("--start", default=None, help="回测起点，默认全样本")
    ap.add_argument("--end", default=None)
    ap.add_argument("--capital", type=float, default=250_000)
    ap.add_argument("--lots", type=int, default=1)
    ap.add_argument("--out", default="output/reversal")
    args = ap.parse_args()

    df = load_continuous(ROOT / "data" / "raw" / "LH_continuous.csv")
    receipts = load_receipts(ROOT / "data" / "raw" / "lh_receipts.csv")
    p = ReversalParams()
    if Path(args.params).exists():
        payload = json.loads(Path(args.params).read_text(encoding="utf-8"))
        raw = payload.get("best_params") or {}
        p = ReversalParams(**{k: v for k, v in raw.items() if k in ReversalParams().__dict__})
    print("参数：", json.dumps(p.to_dict(), ensure_ascii=False))

    signals = generate_reversal_signals(df, receipts, p)
    target = signals["target"].to_numpy()
    res = run_backtest(df, target, start_date=args.start, end_date=args.end,
                       initial_capital=args.capital, lots=args.lots, spec=ContractSpec())

    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    res.equity.to_csv(out / "equity.csv", index=False, encoding="utf-8")
    res.trades.to_csv(out / "trades.csv", index=False, encoding="utf-8")
    sig = df[["date", "close", "main_contract", "roll"]].copy()
    sig["target"] = target[: len(sig)]
    for col in ("score", "base_score", "receipt_score", "long_agree", "short_agree", "adx", "atr_pct"):
        sig[col] = signals[col].to_numpy()[: len(sig)]
    sig.to_csv(out / "signals.csv", index=False, encoding="utf-8")
    (out / "metrics.json").write_text(json.dumps(res.metrics, ensure_ascii=False, indent=2), encoding="utf-8")

    print("=" * 72)
    print(f"生猪反转趋势策略回测：{args.start or res.meta['start']} ~ {args.end or res.meta['end']}")
    print(json.dumps(res.metrics, ensure_ascii=False, indent=2))
    if len(res.trades):
        print("\n最近交易：")
        print(res.trades.tail(10).to_string(index=False))
    print(f"\n输出：{out}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
