# -*- coding: utf-8 -*-
"""第二轮复验：Lead 对剩余 P2/P3 的 5 项修复快速确认（不重跑全部审计）。"""
import io
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
out = {}

# 1) P2-04 日报告警去重
for name in ["豆粕多模型信号日报_2026-11-05.md", "豆粕多模型信号日报_2026-11-06.md"]:
    md = io.open(ROOT / "output/reports" / name, encoding="utf-8").read()
    out.setdefault("report_warnings", {})[name] = {
        "volume_estimate_warning_count": md.count("盘中成交量为估算值"),
        "provisional_badge": ("🟡 盘中预览" in md),
        "close_badge": ("🟢 收盘信号" in md),
        "len": len(md),
    }
rep = io.open(ROOT / "src/sm/report.py", encoding="utf-8").read()
out["report_py_dedupe"] = "dict.fromkeys" in rep and "meta.warnings 与 data_quality.warnings" in rep

# 2) P2-05 README 合约数
readme = io.open(ROOT / "README.md", encoding="utf-8").read()
lines = readme.splitlines()
out["readme_contracts"] = {
    "has_52": "52 个合约缓存" in readme,
    "has_24_mains": "24 个先后担任主力" in readme,
    "has_m2701": "M2701" in readme,
    "stale_26": "26 个真实合约" in readme or "26 个合约" in readme,
    "line_74": lines[73][:120] if len(lines) > 73 else "",
    "line_81": lines[80][:120] if len(lines) > 80 else "",
    "line_160": lines[159][:120] if len(lines) > 159 else "",
}
# §8 文件表行
for i, l in enumerate(lines, 1):
    if "contracts" in l and "|" in l:
        out["readme_contracts"].setdefault("file_table_rows", []).append((i, l.strip()[:140]))

# 3) P2-06 README 测试数
out["readme_tests"] = {
    "has_77": "77 项" in readme,
    "breakdown_sum_ok": (18 + 4 + 28 + 15 + 12) == 77,
    "has_breakdown": "核心 18 + 综合 4 + 规则 28 + ML 15 + 报告 12" in readme,
    "dir_tree_77": "77 项测试" in readme,
    "stale_75": "**75 项**测试通过" in readme,
    "stale_80plus": "80+ 项测试" in readme,
}

# 4) P2-07 基准 IS/OOS 交易次数 + 脚注
out["readme_buyhold"] = {
    "is_zero_star": any("买入持有（基准）" in l and "0*" in l for l in lines),
    "oos_one_star": any("买入持有（基准）" in l and "1*" in l for l in lines),
    "footnote_exit_date": "按 `exit_date` 归属区间时 IS 内交易数为 0、OOS 为 1" in readme,
}

# 5) P3-03 backtest.py dead code
bt = io.open(ROOT / "src/sm/backtest.py", encoding="utf-8").read()
out["backtest_equity_fee_removed"] = "equity_fee" not in bt
# 行为不变快速检查：仅用 trend 模型重跑一次回测，与 output/backtest/trend/equity.csv 对比
from sm.config import load_config  # noqa: E402
from sm.continuous import load_continuous  # noqa: E402
from sm.backtest import FuturesSpec, run_backtest  # noqa: E402
from sm.models.registry import build_models  # noqa: E402

cfg = load_config()
df = load_continuous(ROOT / "data/raw/M_continuous.csv")
spec = FuturesSpec.from_config(cfg)
models, _ = build_models(cfg, include_ensemble=False)
targets = models["trend"].run(df)["target"]
r = run_backtest(df, targets, spec, name="trend")
old = pd.read_csv(ROOT / "output/backtest/trend/equity.csv", encoding="utf-8-sig")
out["backtest_behavior_after_deadcode"] = {
    "rows": int(len(r.daily)),
    "position_identical": bool(np.array_equal(r.daily["position"].to_numpy(int), old["position"].to_numpy(int))),
    "max_abs_equity_diff": float(np.max(np.abs(r.daily["equity"].to_numpy(float) - old["equity"].to_numpy(float)))),
}

# 6) 日报/信号产物未因 report.py 改动而漂移（latest.json 对比上一版快照，仅时间戳不同）
def strip_ts(o):
    if isinstance(o, dict):
        return {k: strip_ts(v) for k, v in o.items() if k != "generated_at"}
    if isinstance(o, list):
        return [strip_ts(v) for v in o]
    return o

snap = json.loads((ROOT / "verify/baseline/final/signals/latest.json").read_text(encoding="utf-8"))
now = json.loads((ROOT / "output/signals/latest.json").read_text(encoding="utf-8"))
out["latest_json_vs_prev_snapshot_equal_ex_ts"] = strip_ts(snap) == strip_ts(now)
out["latest_meta"] = {k: now["meta"][k] for k in ("signal_date", "generated_at", "provisional", "data_cutoff")}

# 7) P3-01 README 5m 覆盖/首日说明
out["readme_5m_note"] = {
    "covers_15_days": "5 分钟缓存只覆盖最近约 15 个交易日" in readme,
    "first_day_incomplete": "2026-10-16" in readme and "不完整" in readme,
}

print(json.dumps(out, ensure_ascii=False, indent=2))
(ROOT / "verify/output/round2_recheck.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
