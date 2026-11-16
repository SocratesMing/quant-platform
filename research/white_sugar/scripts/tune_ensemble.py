# -*- coding: utf-8 -*-
"""在 IS 上确定综合信号（白糖）：IS 夏普筛选 + 阈值搜索。

协议（只用 IS 选择，OOS 仅报告）：
1. 用 ``output/tuning/rule_models.json`` 的最终参数构造 3 个规则模型；
2. **IS 夏普为正**的模型才有资格进入综合（避免把 IS 已失效的模型带进投票）；
3. 入选项等权；因仅剩 1 个模型时 ``min_agree`` 置 1；
4. 在 IS 上搜索 ``enter_threshold``（0.10~0.50），取 IS 夏普最高者；
5. OOS 只报告，不参与任何选择。

输出 ``output/tuning/ensemble_tuning.json``。

用法::

    python scripts/tune_ensemble.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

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
THRESHOLDS = (0.10, 0.20, 0.30, 0.35, 0.40, 0.50)


def main() -> int:
    ap = argparse.ArgumentParser(description="白糖综合信号 IS 标定（筛选 + 阈值）")
    ap.add_argument("--out", default="output/tuning/ensemble_tuning.json")
    args = ap.parse_args()

    cfg = load_config()
    daily = load_continuous(project_path(cfg["data"]["continuous_csv"]))
    spec = FuturesSpec.from_config(cfg)
    is_start, is_end = cfg["evaluation"]["start"], cfg["evaluation"]["is_end"]
    oos_start = cfg["evaluation"]["oos_start"]

    rule = json.loads((ROOT / "output" / "tuning" / "rule_models.json").read_text(encoding="utf-8"))
    comp: dict[str, dict] = {}
    screening = {}
    for key, cls in MODEL_CLASSES.items():
        params = rule["models"][key]["final_params"]
        model = cls(params=params)
        out = model.run(daily)
        res = run_backtest(daily, out["target"].to_numpy(), spec, name=key)
        is_m = equity_metrics(res, start=is_start, end=is_end)
        comp[key] = {"score": out["score"].to_numpy(float), "target": out["target"].to_numpy(int)}
        screening[key] = {
            "is_sharpe": float(is_m["sharpe"]),
            "is_ann": float(is_m["ann"]),
            "is_mdd": float(is_m["mdd"]),
            "is_trades": int(is_m["trades"]),
            "eligible": bool(float(is_m["sharpe"]) > 0),
        }

    eligible = [k for k, v in screening.items() if v["eligible"]]
    if not eligible:
        eligible = list(MODEL_CLASSES)
    weights = {k: (1.0 / len(eligible) if k in eligible else 0.0) for k in MODEL_CLASSES}
    min_agree = max(1, len(eligible))

    n = len(daily)
    s = np.zeros(n)
    for k in eligible:
        s += weights[k] * comp[k]["score"]
    # 一致性票数：入选项同向计数
    records = []
    best = None
    for th in THRESHOLDS:
        direction = np.where(s >= th, 1, np.where(s <= -th, -1, 0))
        target = np.zeros(n, dtype=int)
        for i in np.nonzero(direction)[0]:
            d = direction[i]
            if sum(1 for k in eligible if comp[k]["target"][i] == d) >= min_agree:
                target[i] = d
        res = run_backtest(daily, target, spec, name="ensemble")
        is_m = equity_metrics(res, start=is_start, end=is_end)
        oos_m = equity_metrics(res, start=oos_start, end=None)
        rec = {
            "enter_threshold": th,
            "is": {k: is_m[k] for k in ("ann", "mdd", "sharpe", "calmar", "win_rate", "profit_factor", "trades")},
            "oos": {k: oos_m[k] for k in ("ann", "mdd", "sharpe", "calmar", "win_rate", "profit_factor", "trades")},
        }
        records.append(rec)
        if best is None or (is_m["sharpe"], is_m["calmar"]) > (
                best["is"]["sharpe"], best["is"]["calmar"]):
            best = rec

    records.sort(key=lambda r: (r["is"]["sharpe"], r["is"]["calmar"]), reverse=True)
    out = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "symbol": str(cfg.get("symbol", "SR0")),
        "protocol": {
            "method": "IS Sharpe screening -> equal weights -> IS threshold search",
            "is": [is_start, is_end], "oos_start": oos_start,
            "threshold_grid": list(THRESHOLDS),
            "selection": "IS Sharpe primary, IS Calmar tie-break; OOS report-only",
        },
        "screening": screening,
        "weights": weights,
        "best": {
            "trend_weights": weights,
            "range_weights": weights,
            "enter_threshold": best["enter_threshold"],
            "min_agree": min_agree,
            "is": best["is"],
            "oos": best["oos"],
        },
        "candidates": records,
    }
    path = project_path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("screening:", {k: v["eligible"] for k, v in screening.items()})
    print(f"eligible={eligible} weights={weights} min_agree={min_agree}")
    print(f"best threshold={best['enter_threshold']} IS sharpe={best['is']['sharpe']:.3f} "
          f"ann={best['is']['ann']:.3f} mdd={best['is']['mdd']:.3f} | "
          f"OOS sharpe={best['oos']['sharpe']:.3f} ann={best['oos']['ann']:.3f} mdd={best['oos']['mdd']:.3f}")
    print(f"saved: {path}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
