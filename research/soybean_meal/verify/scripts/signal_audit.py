# -*- coding: utf-8 -*-
"""信号语义审计：四类信号映射穷举 + latest.json/日期CSV/日报 Markdown 三方一致性。

输出 verify/output/signal_audit.json
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from sm.signals import action_from_positions, position_from_score, ACTION_CN  # noqa: E402

OUT = ROOT / "verify" / "output"
OUT.mkdir(parents=True, exist_ok=True)
FINAL = ROOT / "verify" / "baseline" / "final"
SIG = FINAL / "signals"
REP = FINAL / "reports"
BT = FINAL / "backtest"
README_PATH = FINAL / "README_final.md"

res: dict = {}


def rec(k, v):
    res[k] = v
    print(f"[{k}] {json.dumps(v, ensure_ascii=False, default=str)[:1100]}")


# ------------------------------------------------ A. 四类信号映射穷举
EXPECT = {
    (1, 1): "hold", (1, 0): "flat", (1, -1): "short",
    (0, 1): "long", (0, 0): "flat", (0, -1): "short",
    (-1, 1): "long", (-1, 0): "flat", (-1, -1): "hold",
}
enum = {}
for cur in (1, 0, -1):
    for tgt in (1, 0, -1):
        got = action_from_positions(cur, tgt).value
        enum[f"{cur}->{tgt}"] = {"got": got, "expected": EXPECT[(cur, tgt)], "ok": got == EXPECT[(cur, tgt)]}
rec("action_enumeration", enum)
rec("action_enumeration_all_ok", all(v["ok"] for v in enum.values()))
rec("action_cn_map", {a.value: a.cn for a in action_from_positions.__globals__["Action"]})
scores = [0.35, 0.3499, 0.0, -0.3499, -0.35, 1.0, -1.0]
rec("position_from_score_check", {str(s): position_from_score(s, 0.35) for s in scores})

# ------------------------------------------------ B. latest.json 结构
latest = json.loads((SIG / "latest.json").read_text(encoding="utf-8"))
meta = latest["meta"]
required_top = ["schema_version", "meta", "market", "signals", "composite", "history",
                "data_quality", "disclaimer"]
rec("latest_top_keys", {"present": list(latest.keys()), "missing": [k for k in required_top if k not in latest]})
required_sig = ["model_key", "display_name", "family", "signal_date", "generated_at",
                "current_position", "current_position_cn", "target_position", "target_position_cn",
                "action", "action_en", "action_cn", "score", "reason", "last_price",
                "data_cutoff", "provisional", "extras", "metrics"]
checks = []
for s in latest["signals"]:
    missing = [k for k in required_sig if k not in s]
    exp_action = action_from_positions(int(s["current_position"]), int(s["target_position"])).value
    checks.append({
        "model_key": s["model_key"],
        "missing_fields": missing,
        "action_consistent": s["action"] == exp_action,
        "action_cn_ok": s["action_cn"] == ACTION_CN[action_from_positions(
            int(s["current_position"]), int(s["target_position"]))],
        "score_in_range": -1.0001 <= float(s["score"]) <= 1.0001,
        "last_price_positive": float(s["last_price"]) > 0,
        "reason_nonempty": bool(str(s["reason"]).strip()),
        "pos_in_domain": int(s["current_position"]) in (-1, 0, 1) and int(s["target_position"]) in (-1, 0, 1),
        "has_metrics_keys": sorted((s.get("metrics") or {}).keys())[:3],
        "provisional": s.get("provisional"),
        "data_cutoff": s.get("data_cutoff"),
        "signal_date": s.get("signal_date"),
    })
rec("latest_signals", checks)
rec("latest_signal_count", len(latest["signals"]))
rec("latest_models", [s["model_key"] for s in latest["signals"]])
rec("latest_meta", {k: meta.get(k) for k in ["signal_date", "generated_at", "data_cutoff", "provisional",
                                             "data_mode", "model_count", "models_missing", "warnings"]})
rec("latest_data_quality", latest["data_quality"])

# ------------------------------------------------ C. 综合信号一致性
cfg_text = (ROOT / "config.yaml").read_text(encoding="utf-8")
comp = latest["composite"]
ens = next(s for s in latest["signals"] if s["model_key"] == "ensemble")
subs = {s["model_key"]: s for s in latest["signals"] if s["model_key"] != "ensemble"}
regime = str(comp.get("regime") or "")
weights_raw = {
    "trend": {"trend": 0.45, "swing": 0.40, "oscillation": 0.15},
    "range": {"trend": 0.15, "swing": 0.35, "oscillation": 0.50},
}
if regime in weights_raw:
    w = weights_raw[regime]
else:
    w = {k: 0.5 * 0.0 + 0.5 * 0.0 for k in ("trend", "swing", "oscillation")}
    tw = weights_raw["trend"]; rw = weights_raw["range"]
    w = {k: 0.5 * tw[k] + 0.5 * rw[k] for k in tw}
wsum = sum(w.values())
w = {k: v / wsum for k, v in w.items()}
manual_score = sum(w[k] * float(subs[k]["score"]) for k in w)
target_dir = int(comp["target_position"])
same_side = sum(1 for k in w if target_dir != 0 and int(subs[k]["target_position"]) == target_dir)
rec("composite_checks", {
    "regime": regime, "ensemble_regime": (ens.get("extras") or {}).get("regime"),
    "target_equals_ensemble_target": target_dir == int(ens["target_position"]),
    "score_equals_ensemble_score": abs(float(comp["weighted_score"]) - float(ens["score"])) < 1e-4,
    "manual_weighted_score": round(manual_score, 6),
    "same_direction_expected": same_side, "same_direction_got": comp["same_direction"],
    "model_count_got": comp["model_count"], "model_count_expected": len(w),
    "weighted_models_got": comp.get("weighted_models"),
    "threshold": comp.get("threshold"),
    "action_consistent": comp["action"] == action_from_positions(int(comp["current_position"]), target_dir).value,
    "comment_has_score": f"{float(comp['weighted_score']):+.2f}" in str(comp.get("comment")),
    "comment_has_same": f"{comp['same_direction']}/{comp['model_count']}" in str(comp.get("comment")),
    "components_count": len(comp.get("components") or []),
})

# ------------------------------------------------ D. history 一致性
hist = latest["history"]
hist_df = pd.DataFrame(hist)
rec("history_rows", len(hist))
rec("history_dates", sorted(hist_df["signal_date"].unique().tolist(), reverse=True))
rec("history_actions_count", hist_df["action_cn"].value_counts().to_dict())
# current == 上一交易日 target
rows = []
for key, g in hist_df.groupby("model_key"):
    g = g.sort_values("signal_date")
    for i in range(1, len(g)):
        rows.append({
            "model": key, "date": g["signal_date"].iloc[i],
            "current": int(g["current_position"].iloc[i]),
            "prev_target": int(g["target_position"].iloc[i - 1]),
            "ok": int(g["current_position"].iloc[i]) == int(g["target_position"].iloc[i - 1]),
        })
rec("history_current_vs_prev_target", {"checked": len(rows), "mismatch": int(sum(1 for r in rows if not r["ok"])),
                                       "bad": [r for r in rows if not r["ok"]][:5]})
# action 与 current/target 一致
bad_action = []
for r in hist:
    exp = action_from_positions(int(r["current_position"]), int(r["target_position"])).value
    if str(r["action"]) != exp:
        bad_action.append({"date": r["signal_date"], "model": r["model_key"],
                           "action": r["action"], "expected": exp})
rec("history_action_consistency", {"checked": len(hist), "mismatch": len(bad_action), "bad": bad_action[:5]})
# 最新一根 history 与 signals 一致
sig_date = meta["signal_date"]
last_rows = hist_df[hist_df["signal_date"] == sig_date]
mism = []
for _, r in last_rows.iterrows():
    s = next((x for x in latest["signals"] if x["model_key"] == r["model_key"]), None)
    if s is None:
        mism.append({"model": r["model_key"], "issue": "not in signals"})
    elif (int(r["target_position"]) != int(s["target_position"]) or int(r["current_position"]) != int(s["current_position"])
          or str(r["action"]) != str(s["action"]) or abs(float(r["score"]) - float(s["score"])) > 1e-6):
        mism.append({"model": r["model_key"], "history": r.to_dict(), "signal": {k: s[k] for k in ("current_position", "target_position", "action", "score")}})
rec("history_latest_vs_signals", {"rows": len(last_rows), "mismatch": len(mism), "detail": mism[:3]})

# ------------------------------------------------ E. 日报解析与比对
def parse_md_tables(text: str) -> list[list[list[str]]]:
    """返回每张 markdown 表格（行 × 单元格）。"""
    tables, cur = [], []
    for line in text.splitlines():
        if line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells):
                continue
            cur.append(cells)
        else:
            if len(cur) >= 2:
                tables.append(cur)
            cur = []
    if len(cur) >= 2:
        tables.append(cur)
    return tables


def table_by_header(tables, first_col_value: str):
    for t in tables:
        if t and t[0] and t[0][0] == first_col_value:
            return t
    return None


md06 = (REP / "豆粕多模型信号日报_2026-11-06.md").read_text(encoding="utf-8")
md05 = (REP / "豆粕多模型信号日报_2026-11-05.md").read_text(encoding="utf-8")
tables06 = parse_md_tables(md06)
tables05 = parse_md_tables(md05)
rec("md06_tables", [(t[0][0], len(t) - 1) for t in tables06])
rec("md06_badge", {"provisional_badge": "🟡 盘中预览" in md06, "cutoff_1130": "2026-11-06 11:30" in md06,
                   "close_badge": "🟢 收盘信号" in md06})
rec("md05_badge", {"close_badge": "🟢 收盘信号" in md05, "cutoff_1500": "2026-11-05 15:00" in md05,
                   "no_intraday": "🟡" not in md05})

# 主信号表 vs latest.json
t = table_by_header(tables06, "模型")
main_cmp = []
if t:
    body = t[1:]
    by_name = {s["display_name"]: s for s in latest["signals"]}
    pcn = {1: "多头", -1: "空头", 0: "空仓"}
    for row in body:
        name = row[0]
        s = by_name.get(name)
        if s is None:
            main_cmp.append({"report_name": name, "missing_in_json": True})
            continue
        main_cmp.append({
            "model": name,
            "cur_ok": row[2] == pcn[int(s["current_position"])],
            "tgt_ok": row[3] == pcn[int(s["target_position"])],
            "action_ok": row[4] == s["action_cn"],
            "score_ok": row[5].split("（")[0].strip() == f"{float(s['score']):+.2f}",
        })
rec("md06_main_table_vs_json", {"rows": len(main_cmp), "fails": [r for r in main_cmp if not all(v for k, v in r.items() if k.endswith("_ok"))],
                                "row_count": len(main_cmp)})
# 历史表 vs latest.history
t = table_by_header(tables06, "日期")
hist_cmp = []
if t:
    header = t[0]
    names = {s["display_name"]: s["model_key"] for s in latest["signals"]}
    date_to_rows = {}
    for r in hist:
        date_to_rows.setdefault(r["signal_date"], {})[r["model_key"]] = r
    for row in t[1:]:
        d = row[0]
        for j in range(1, len(header)):
            key = names.get(header[j])
            cell = row[j] if j < len(row) else ""
            h = date_to_rows.get(d, {}).get(key)
            if h is None:
                hist_cmp.append({"date": d, "model": key, "issue": "missing in json history"})
                continue
            target = int(h["target_position"])
            exp_cell = f"{h['action_cn']}（{target:+d}）" if target else "空仓信号（0）"
            if cell != exp_cell:
                hist_cmp.append({"date": d, "model": key, "report": cell, "json": exp_cell})
rec("md06_history_table_vs_json", {"cells": len(t[1:]) * (len(t[0]) - 1), "mismatch": len(hist_cmp), "detail": hist_cmp[:5]})

# 绩效表 vs metrics.json
metrics = json.loads((BT / "metrics.json").read_text(encoding="utf-8"))
t = table_by_header(tables06, "模型")
perf = None
for tb in tables06:
    if tb[0][:4] == ["模型", "类型", "样本外收益", "样本外年化"]:
        perf = tb
perf_cmp = []
rounding_notes = []
if perf:
    key_by_name = {s["display_name"]: s["model_key"] for s in latest["signals"]}
    for row in perf[1:]:
        key = key_by_name.get(row[0])
        m = metrics["models"][key]["periods"]["样本外"]
        # 日报的 metrics 来自 DailySignal.to_dict（round 4 位），再格式化；与 metrics.json 精确值可能有显示舍入差
        exact = f"{m['ret'] * 100:.1f}%"
        rounded = f"{round(m['ret'], 4) * 100:.1f}%"
        item = {
            "model": row[0],
            "ret_report": row[2], "ret_exact_fmt": exact, "ret_rounded4_fmt": rounded,
            "ret_ok": row[2] in (exact, rounded),
            "ret_rounding_display": row[2] != exact,
            "ann_ok": row[3] == f"{m['ann'] * 100:.1f}%",
            "mdd_ok": row[4] == f"{m['mdd'] * 100:.1f}%",
            "sharpe_ok": row[5] == f"{m['sharpe']:.2f}",
            "calmar_ok": row[6] == f"{m['calmar']:.2f}",
            "win_ok": row[7] == f"{m['win_rate'] * 100:.1f}%",
            "pf_ok": row[8] == f"{m['profit_factor']:.2f}",
            "trades_ok": row[9] == str(int(m["trades"])),
            "exposure_ok": row[10] == f"{m['exposure'] * 100:.1f}%",
        }
        perf_cmp.append(item)
        if item["ret_rounding_display"]:
            rounding_notes.append({"model": row[0], "report": row[2], "exact": exact,
                                   "true_ret": m["ret"]})
bad_perf = [r for r in perf_cmp if not all(v for k, v in r.items() if k.endswith("_ok"))]
rec("md06_performance_vs_metrics", {"rows": len(perf_cmp), "fails": bad_perf,
                                    "rounding_display_notes": rounding_notes})

# 11-05 收盘版：信号表 vs 2026-11-05.csv
sig05 = pd.read_csv(SIG / "2026-11-05.csv", encoding="utf-8-sig")
t = table_by_header(tables05, "模型")
cmp05 = []
if t:
    by_name = {r["display_name"]: r for _, r in sig05.iterrows()}
    pcn = {1: "多头", -1: "空头", 0: "空仓"}
    for row in t[1:]:
        r = by_name.get(row[0])
        if r is None:
            cmp05.append({"report_name": row[0], "missing_in_csv": True})
            continue
        cmp05.append({
            "model": row[0],
            "cur_ok": row[2] == pcn[int(r["current_position"])],
            "tgt_ok": row[3] == pcn[int(r["target_position"])],
            "action_ok": row[4] == r["action_cn"],
            "score_ok": row[5].split("（")[0].strip() == f"{float(r['score']):+.2f}",
            "provisional_ok": bool(r["provisional"]) is False,
        })
rec("md05_main_table_vs_csv", {"rows": len(cmp05),
                               "fails": [r for r in cmp05 if not all(v for k, v in r.items() if k.endswith("_ok"))]})

# ------------------------------------------------ F. 四类信号最近 10 日覆盖（README 声明）
all_actions = hist_df["action_cn"].unique().tolist()
# 同时检查两份日报的「最近 10 个交易日信号历史」表里出现的信号类型
md_actions = {}
for name, md, tables in (("2026-11-06", md06, tables06), ("2026-11-05", md05, tables05)):
    tb = table_by_header(tables, "日期")
    acts = set()
    if tb:
        for row in tb[1:]:
            for cell in row[1:]:
                for a in ("空仓信号", "做多信号", "做空信号", "持仓不动信号"):
                    if cell.startswith(a):
                        acts.add(a)
    md_actions[name] = sorted(acts)
rec("four_actions_in_history", {
    "latest_json_history_actions": all_actions, "latest_json_count": len(all_actions),
    "md_2026-11-06_actions": md_actions.get("2026-11-06"),
    "md_2026-11-05_actions": md_actions.get("2026-11-05"),
    "readme_claim": "四类信号在最近 10 个交易日历史中均有出现（做空信号 11-03、空仓信号 10-29 等）",
    "claim_ok": set(all_actions) >= {"空仓信号", "做多信号", "做空信号", "持仓不动信号"},
    "missing_actions": sorted({"空仓信号", "做多信号", "做空信号", "持仓不动信号"} - set(all_actions)),
})

# 全历史里四类信号是否出现（检查是否只是最近 10 日缺失）
hist_csv_all = pd.read_csv(SIG / "history.csv", encoding="utf-8-sig")
rec("all_history_csv_actions", hist_csv_all["action_cn"].value_counts().to_dict())

# ------------------------------------------------ G. 日报数据质量节
dq_section = md06.split("## 八、数据质量")[-1] if "## 八、数据质量" in md06 else ""
dq05_section = md05.split("## 八、数据质量")[-1] if "## 八、数据质量" in md05 else ""
rec("md06_data_quality_section", dq_section[:700])
rec("md06_warning_present", "盘中成交量为估算值" in md06 or "估算" in dq_section)
rec("md05_data_quality_section", dq05_section[:400])
rec("md_quality_notes", {
    "md06_claims_no_warning": "数据完整，无降级告警" in dq_section,
    "md06_has_volume_estimate_warning": "估算" in dq_section,
    "md05_claims_no_warning": "数据完整，无降级告警" in dq05_section,
    "md05_warnings": [w for w in (latest["meta"].get("warnings") or [])],
})

# ------------------------------------------------ H. CSV 完整性
cols_expected = ["signal_date", "generated_at", "model_key", "display_name", "family", "current_position",
                 "target_position", "action", "action_cn", "score", "confidence", "reason", "last_price",
                 "provisional", "data_cutoff", "oos_ann", "oos_mdd", "oos_sharpe", "oos_trades"]
for date in ("2026-11-05", "2026-11-06"):
    d = pd.read_csv(SIG / f"{date}.csv", encoding="utf-8-sig")
    rec(f"csv_{date}", {"rows": len(d), "cols_ok": list(d.columns) == cols_expected,
                        "models": d["model_key"].tolist(),
                        "nans": {c: int(d[c].isna().sum()) for c in d.columns if d[c].isna().any()}})
hist_csv = pd.read_csv(SIG / "history.csv", encoding="utf-8-sig")
rec("history_csv", {"rows": len(hist_csv), "dup_date_model": int(hist_csv.duplicated(subset=["signal_date", "model_key"]).sum()),
                    "dates": sorted(hist_csv["signal_date"].astype(str).unique().tolist()),
                    "models": sorted(hist_csv["model_key"].unique().tolist())})

# ------------------------------------------------ I. README §6 样例表 vs latest.json
readme = README_PATH.read_text(encoding="utf-8")
tables_readme = parse_md_tables(readme)
readme_cmp = None
for tb in tables_readme:
    if tb[0][:3] == ["模型", "类型", "上期持仓"] and any("持仓不动信号" in " ".join(r) for r in tb):
        by_name = {s["display_name"]: s for s in latest["signals"]}
        pcn = {1: "多头", -1: "空头", 0: "空仓"}
        rows = []
        for row in tb[1:]:
            name = row[0].replace("**", "").strip()
            s = by_name.get(name)
            if s is None:
                rows.append({"report": name, "missing": True})
                continue
            score_txt = row[5].replace("**", "").strip()
            rows.append({
                "model": name,
                "cur_ok": row[2] == pcn[int(s["current_position"])],
                "tgt_ok": row[3] == pcn[int(s["target_position"])],
                "action_ok": row[4].replace("**", "") == s["action_cn"],
                "score_ok": score_txt == f"{float(s['score']):+.2f}",
                "reason_prefix_ok": str(s["reason"]).startswith(row[6][:12]),
            })
        readme_cmp = {"rows": len(rows), "fails": [r for r in rows if not all(v for k, v in r.items() if k.endswith("_ok"))]}
        break
rec("readme_sample_table_vs_latest_json", readme_cmp)
rec("readme_provisional_claim", {"cutoff_1130": "数据截止 11:30" in readme, "2026-11-06": "2026-11-06" in readme})

# ------------------------------------------------ J. README §6 新增「四类信号历史举例」核对
# "趋势/波段 2026-08-26 做多、趋势 2026-11-03 做空、震荡 2026-06-10 做多"
from sm.config import load_config  # noqa: E402
from sm.continuous import load_continuous  # noqa: E402
from sm.models.registry import build_models  # noqa: E402

cfg = load_config()
daily = load_continuous(ROOT / "verify" / "baseline" / "M_continuous_snapshot.csv")
rule_models, _ = build_models(cfg, include_ensemble=False)
examples = {}
for key, date in (("trend", "2026-08-26"), ("swing", "2026-08-26"),
                  ("trend", "2026-11-03"), ("oscillation", "2026-06-10")):
    out = rule_models[key].run(daily)
    out["date"] = out["date"].astype(str)
    idx = out.index[out["date"] == date]
    if len(idx) == 0:
        examples[f"{key}@{date}"] = {"exists": False}
        continue
    i = int(idx[0])
    cur = int(out["target"].iloc[i - 1]) if i > 0 else 0
    tgt = int(out["target"].iloc[i])
    act = action_from_positions(cur, tgt)
    examples[f"{key}@{date}"] = {"exists": True, "current": cur, "target": tgt,
                                 "action": act.value, "action_cn": act.cn,
                                 "reason": str(out["reason"].iloc[i])}
rec("readme_four_action_examples", examples)
rec("readme_four_action_examples_ok", {
    "trend_2026-08-26_long": examples.get("trend@2026-08-26", {}).get("action") == "long",
    "swing_2026-08-26_long": examples.get("swing@2026-08-26", {}).get("action") == "long",
    "trend_2026-11-03_short": examples.get("trend@2026-11-03", {}).get("action") == "short",
    "oscillation_2026-06-10_long": examples.get("oscillation@2026-06-10", {}).get("action") == "long",
})
# 最近 10 日是否以「空仓/持仓不动」为主
recent = hist_df[hist_df["signal_date"].isin(sorted(hist_df["signal_date"].unique(), reverse=True)[:10])]
counts = recent["action_cn"].value_counts().to_dict()
rec("readme_recent10_mostly_flat_hold", {
    "counts": counts,
    "flat_hold": int(counts.get("空仓信号", 0) + counts.get("持仓不动信号", 0)),
    "total": int(len(recent)),
    "ok": (counts.get("空仓信号", 0) + counts.get("持仓不动信号", 0)) / max(len(recent), 1) >= 0.8,
})

# ------------------------------------------------ K. 其他 README 声明与显示舍入
md06_dup_warning = md06.count("盘中成交量为估算值")
rec("md06_duplicate_warning", {"count": md06_dup_warning, "duplicated": md06_dup_warning > 1})
ens_metrics = next(s["metrics"] for s in latest["signals"] if s["model_key"] == "ensemble")
ens_ref = metrics["models"]["ensemble"]["periods"]["样本外"]
report_ret_cell = None
for tb in tables06:
    if tb[0][:4] == ["模型", "类型", "样本外收益", "样本外年化"]:
        for row in tb[1:]:
            if row[0] == "综合信号":
                report_ret_cell = row[2]
rec("display_rounding_consistency", {
    "report_ensemble_oos_ret": report_ret_cell,
    "exact_fmt": f"{ens_ref['ret'] * 100:.1f}%",
    "signal_metrics_oos_ret": ens_metrics.get("oos_ret"),
    "consistent": report_ret_cell == f"{ens_ref['ret'] * 100:.1f}%",
})
rec("readme_stale_claims", {
    "test_count_claim_75": "**75 项**测试通过" in readme,
    "actual_tests": 77,
    "contracts_claim_26_m2709": "26 个真实合约" in readme and "M1905 ~ M2709" in readme,
    "actual_contract_files": 52,
    "actual_last_main_contract": "M2701",
})

res["all_structural_ok"] = (
    not res.get("latest_top_keys", {}).get("missing")
    and all(not c["missing_fields"] and c["action_consistent"] and c["score_in_range"] and c["reason_nonempty"]
            for c in checks)
)
(OUT / "signal_audit.json").write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
print("\n==== SUMMARY ====")
print("action enum all ok:", res["action_enumeration_all_ok"])
print("latest structural ok:", res["all_structural_ok"])
print("composite:", {k: v for k, v in res["composite_checks"].items() if k in
                     ("target_equals_ensemble_target", "score_equals_ensemble_score", "same_direction_expected",
                      "same_direction_got", "model_count_got", "action_consistent", "comment_has_score")})
print("md06 tables:", res["md06_tables"])
print("md06 main fails:", res["md06_main_table_vs_json"]["fails"])
print("md06 history mismatch:", res["md06_history_table_vs_json"]["mismatch"])
print("md06 perf fails:", res["md06_performance_vs_metrics"]["fails"])
print("md05 fails:", res["md05_main_table_vs_csv"]["fails"])
print("four actions:", res["four_actions_in_history"])
print("readme table:", res["readme_sample_table_vs_latest_json"])
print("readme four-action examples:", res["readme_four_action_examples_ok"])
print("recent10 mostly flat/hold:", res["readme_recent10_mostly_flat_hold"])
print("display rounding:", res["display_rounding_consistency"])
print("duplicate warning:", res["md06_duplicate_warning"])
print("written:", OUT / "signal_audit.json")
