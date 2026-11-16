# -*- coding: utf-8 -*-
"""在样本内（IS）上重新标定规则模型参数——白糖专用。

协议
----
- 只用 IS（evaluation.start ~ is_end）的指标做选择，OOS 只在选定后报告（不参与选参）。
- 选择准则：IS 夏普优先，卡玛作为次级排序；要求 IS 交易次数 >= 10、最大回撤不超过 35%。
- 随机搜索（固定种子，可复现）；每个模型独立搜索。

用法::

    python scripts/tune_rule.py --n 240
    python scripts/tune_rule.py --n 240 --out output/tuning/rule_models.json

输出 ``output/tuning/rule_models.json``，结构与豆粕项目一致（tests/test_rule_models.py 使用）。
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sm.backtest import FuturesSpec, run_backtest  # noqa: E402
from sm.config import load_config, project_path  # noqa: E402
from sm.continuous import load_continuous  # noqa: E402
from sm.evaluate import equity_metrics  # noqa: E402
from sm.models.oscillation import OscillationModel  # noqa: E402
from sm.models.swing import SwingModel  # noqa: E402
from sm.models.trend import TrendModel  # noqa: E402

MODEL_CLASSES = {"trend": TrendModel, "swing": SwingModel, "oscillation": OscillationModel}

GRIDS: dict[str, dict[str, list]] = {
    "trend": {
        "ema_fast": [10, 20, 30, 40],
        "ema_slow": [60, 90, 120, 150],
        "adx_min": [18.0, 20.0, 25.0, 30.0, 35.0],
        "chand_mult": [2.0, 2.5, 3.0, 3.5, 4.0, 5.0],
        "slope_n": [20, 30, 45, 60],
        "min_hold": [0, 3, 8],
    },
    "swing": {
        "entry": [20, 30, 40, 50],
        "exit": [8, 12, 16, 20],
        "atr_stop": [2.0, 2.5, 3.0, 4.0],
        "max_hold": [20, 30, 40, 60],
        "trend_ma": [60, 90, 120],
        "adx_min": [15.0, 20.0, 25.0],
    },
    "oscillation": {
        "boll_n": [15, 20, 25, 30],
        "boll_k": [1.5, 1.8, 2.0, 2.2, 2.5],
        "rsi_n": [10, 14, 21],
        "rsi_low": [30.0, 35.0, 40.0, 45.0],
        "rsi_high": [55.0, 60.0, 65.0, 70.0],
        "adx_max": [20.0, 25.0, 30.0],
        "atr_stop": [2.0, 2.5, 3.0],
        "max_hold": [3, 5, 8],
    },
}

MIN_TRADES = 10
MAX_MDD = -0.35


def _sample(rng: random.Random, key: str) -> dict:
    return {k: rng.choice(v) for k, v in GRIDS[key].items()}


def _score(m: dict) -> tuple[float, float]:
    return (float(m["sharpe"]), float(m["calmar"]))


def main() -> int:
    ap = argparse.ArgumentParser(description="白糖规则模型 IS 标定")
    ap.add_argument("--n", type=int, default=240, help="每个模型的随机搜索次数")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="output/tuning/rule_models.json")
    ap.add_argument("--only", default="trend,swing,oscillation")
    args = ap.parse_args()

    cfg = load_config()
    daily = load_continuous(project_path(cfg["data"]["continuous_csv"]))
    if len(daily) < 800:
        raise SystemExit(f"行情数据不足：{len(daily)} 行")
    spec = FuturesSpec.from_config(cfg)
    is_start, is_end = cfg["evaluation"]["start"], cfg["evaluation"]["is_end"]
    oos_start = cfg["evaluation"]["oos_start"]
    models = [m.strip() for m in args.only.split(",") if m.strip()]

    rng = random.Random(args.seed)
    out: dict = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "symbol": str(cfg.get("symbol", "SR0")),
        "protocol": {
            "selection": "IS Sharpe primary, IS Calmar tie-break; OOS report-only",
            "is": [is_start, is_end],
            "oos_start": oos_start,
            "min_trades": MIN_TRADES,
            "max_mdd": MAX_MDD,
            "n_random": args.n,
            "seed": args.seed,
        },
        "models": {},
    }

    for key in models:
        cls = MODEL_CLASSES[key]
        tried: list[dict] = []
        seen: set[tuple] = set()
        for _ in range(args.n):
            params = _sample(rng, key)
            sig = tuple(sorted(params.items()))
            if sig in seen:
                continue
            seen.add(sig)
            model = cls(params=params)
            try:
                res = run_backtest(daily, model.run(daily)["target"].to_numpy(), spec, name=key)
            except Exception as exc:  # noqa: BLE001
                print(f"[{key}] skip {params}: {exc}")
                continue
            m = equity_metrics(res, start=is_start, end=is_end)
            if m["trades"] < MIN_TRADES or float(m["mdd"]) < MAX_MDD:
                continue
            tried.append({"params": params, "is": m})
        if not tried:
            print(f"[{key}] 没有可行参数")
            continue
        tried.sort(key=lambda r: _score(r["is"]), reverse=True)
        best = tried[0]
        # OOS 仅报告
        best_model = cls(params=best["params"])
        best_res = run_backtest(daily, best_model.run(daily)["target"].to_numpy(), spec, name=key)
        oos = equity_metrics(best_res, start=oos_start, end=None)
        top = []
        for rec in tried[:5]:
            top.append({
                "params": rec["params"],
                "is": {k: rec["is"][k] for k in
                       ("ann", "mdd", "sharpe", "calmar", "win_rate", "profit_factor", "trades")},
                "oos": {k: oos[k] for k in
                        ("ann", "mdd", "sharpe", "calmar", "win_rate", "profit_factor", "trades")},
            })
        out["models"][key] = {
            "final_params": best["params"],
            "is": {k: best["is"][k] for k in
                   ("ann", "mdd", "sharpe", "calmar", "win_rate", "profit_factor", "trades")},
            "oos": {k: oos[k] for k in
                    ("ann", "mdd", "sharpe", "calmar", "win_rate", "profit_factor", "trades")},
            "top": top,
            "evaluated": len(tried),
            "grid_size": 1,
            "selection": "IS Sharpe",
        }
        print(f"[{key}] best={best['params']} | IS sharpe={best['is']['sharpe']:.3f} "
              f"ann={best['is']['ann']:.3f} mdd={best['is']['mdd']:.3f} trades={best['is']['trades']} "
              f"| OOS sharpe={oos['sharpe']:.3f} ann={oos['ann']:.3f}")

    path = project_path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved: {path}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
