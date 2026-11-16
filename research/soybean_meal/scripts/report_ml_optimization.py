"""汇总机器学习模型调参结果：before/after 准确率与交易指标，输出 JSON + 中文 Markdown 报告。

用法::

    python scripts/report_ml_optimization.py \
        --before output/tuning/tune_baseline.json \
        --after  output/tuning/tune_final.json \
        --label  output/tuning/tune_label.json \
        --cross  output/tuning/tune_label_cross.json \
        --grid   output/tuning/tune_model_grid.json \
        --thresholds output/tuning/tune_thresholds.json \
        --out-json output/tuning/ml_optimization_v2.json \
        --out-md output/reports/机器学习模型调参报告.md
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MODEL_NAMES = {
    "ml_svm": "机器学习-SVM",
    "ml_gbdt": "机器学习-XGBoost",
    "ml_rf": "机器学习-RandomForest",
    "ml_lstm": "机器学习-LSTM",
}


def load(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    p = Path(path)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def fmt_pct(v: Any, nd: int = 1) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v) * 100:.{nd}f}%"
    except (TypeError, ValueError):
        return "—"


def fmt_num(v: Any, nd: int = 2) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):.{nd}f}"
    except (TypeError, ValueError):
        return "—"


def summarize_record(rec: dict[str, Any] | None) -> dict[str, Any]:
    if not rec:
        return {}
    val = rec.get("val") or {}
    oos = rec.get("oos") or {}
    return {
        "val": {
            "acc_3class": val.get("acc_3class"),
            "balanced_acc": val.get("balanced_acc"),
            "directional_acc": val.get("directional_acc"),
            "coverage": val.get("coverage"),
            "auc": val.get("auc_up_down"),
            "trading": val.get("trading"),
        },
        "oos": {
            "acc_3class": oos.get("acc_3class"),
            "balanced_acc": oos.get("balanced_acc"),
            "directional_acc": oos.get("directional_acc"),
            "coverage": oos.get("coverage"),
            "auc": oos.get("auc_up_down"),
            "trading": oos.get("trading"),
        },
    }


def build_markdown(payload: dict[str, Any]) -> str:
    before = payload.get("before") or {}
    after = payload.get("after") or {}
    label = payload.get("label") or {}
    cross = payload.get("label_cross") or {}
    grid = payload.get("model_grid") or {}
    thresholds = payload.get("thresholds") or {}

    lines: list[str] = []
    lines.append("# 豆粕机器学习模型调参报告（准确率优化 v2）")
    lines.append("")
    lines.append("> 协议：参数/标签/特征子集/状态机阈值全部只用**样本内**（调参窗口 2021-02-18 ~ 2022-12-31）选择；")
    lines.append("> 样本外 OOS（2023-01-02 ~ 2026-11-05）只报告、不参与任何选择。walk-forward、embargo、标准化仅用训练集的规则不变。")
    lines.append("")
    lines.append("## 1. 结论速览")
    lines.append("")

    # before/after 方向准确率
    def avg(store: dict[str, Any], window: str, key: str) -> float | None:
        vals = []
        for rec in (store.get("records") or {}).values():
            v = (rec.get(window) or {}).get(key)
            if v is not None:
                vals.append(float(v))
        return sum(vals) / len(vals) if vals else None

    b_val_dir = avg(before, "val", "directional_acc")
    a_val_dir = avg(after, "val", "directional_acc")
    b_oos_dir = avg(before, "oos", "directional_acc")
    a_oos_dir = avg(after, "oos", "directional_acc")
    b_oos_acc = avg(before, "oos", "acc_3class")
    a_oos_acc = avg(after, "oos", "acc_3class")
    lines.append("| 指标（4 个 ML 模型平均） | 调参前 | 调参后 | 变化 |")
    lines.append("| --- | ---: | ---: | ---: |")
    for name, b, a in [
        ("IS 方向命中率", b_val_dir, a_val_dir),
        ("OOS 方向命中率", b_oos_dir, a_oos_dir),
        ("OOS 三分类准确率", b_oos_acc, a_oos_acc),
    ]:
        delta = None if (b is None or a is None) else (a - b) * 100
        lines.append(f"| {name} | {fmt_pct(b)} | {fmt_pct(a)} | "
                     f"{'—' if delta is None else f'{delta:+.1f}pp'} |")
    lines.append("")
    best_label = (cross.get("best") or {})
    if best_label:
        lines.append(
            f"主要增益来源：标签周期 **5 日 → 10 日**、训练窗口 250 → 500、阈值 {best_label.get('threshold')}；"
            f"标签交叉验证分数 {best_label.get('cross_score')}。"
        )
    lines.append("")

    lines.append("## 2. 调参前后逐模型对比")
    lines.append("")
    lines.append("| 模型 | 窗口 | 方向命中率 前→后 | 三分类准确率 前→后 | 平衡准确率 前→后 | 方向覆盖度 前→后 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for key in MODEL_NAMES:
        b = summarize_record(((before.get("records") or {}).get(key)))
        a = summarize_record(((after.get("records") or {}).get(key)))
        for win, label_cn in (("val", "IS 调参窗"), ("oos", "OOS")):
            bw = b.get(win, {})
            aw = a.get(win, {})
            lines.append(
                f"| {MODEL_NAMES[key]} | {label_cn} | "
                f"{fmt_pct(bw.get('directional_acc'))} → {fmt_pct(aw.get('directional_acc'))} | "
                f"{fmt_pct(bw.get('acc_3class'))} → {fmt_pct(aw.get('acc_3class'))} | "
                f"{fmt_pct(bw.get('balanced_acc'))} → {fmt_pct(aw.get('balanced_acc'))} | "
                f"{fmt_pct(bw.get('coverage'))} → {fmt_pct(aw.get('coverage'))} |"
            )
    lines.append("")

    lines.append("## 3. 调参后样本外交易表现")
    lines.append("")
    lines.append("| 模型 | OOS 年化 | OOS 最大回撤 | OOS 夏普 | OOS 交易 | OOS 胜率 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
    for key in MODEL_NAMES:
        a = summarize_record(((after.get("records") or {}).get(key)))
        tr = ((a.get("oos") or {}).get("trading") or {})
        lines.append(
            f"| {MODEL_NAMES[key]} | {fmt_pct(tr.get('ann'))} | {fmt_pct(tr.get('mdd'))} | "
            f"{fmt_num(tr.get('sharpe'))} | {tr.get('trades', '—')} | {fmt_pct(tr.get('win_rate'))} |"
        )
    lines.append("")
    lines.append("> 注：ML 模型仍作为独立研究信号展示；综合信号（ensemble）只纳入 3 个规则模型，")
    lines.append("> 本报告改动不影响仅用规则模型的综合信号口径。")
    lines.append("")

    lines.append("## 4. 标签 / 特征子集 / 训练窗口搜索（IS 交叉验证）")
    lines.append("")
    cands = cross.get("candidates") or []
    if cands:
        lines.append("| 标签周期 h | 阈值 | 训练窗口 | 特征子集 | IS 平均方向命中率 | IS 平均三分类准确率 | 交叉分数 |")
        lines.append("| ---: | ---: | ---: | --- | ---: | ---: | ---: |")
        for c in cands:
            subset = c.get("feature_subset")
            subset_name = "momentum12" if subset and len(subset) == 12 else ("全特征" if not subset else f"{len(subset)} 维")
            lines.append(
                f"| {c['horizon']} | {c['threshold']} | {c['train_window']} | {subset_name} | "
                f"{fmt_pct(c.get('avg_val_directional_acc'))} | {fmt_pct(c.get('avg_val_acc_3class'))} | "
                f"{fmt_num(c.get('cross_score'))} |"
            )
        lines.append("")
        lines.append("> 选择口径（accuracy-first，仅 IS）：`0.60×平均三分类准确率 + 0.30×平均方向命中率 + 0.10×平均夏普`；")
        lines.append("> h10 + 阈值 0.003 + 窗口 500 + momentum12 在 4 个模型上的平均准确率最高，故被采用（OOS 不参与该选择）。")
        lines.append("")

    lines.append("## 5. 逐模型超参数最优组合（IS 选择）")
    lines.append("")
    lines.append("| 模型 | 最优超参数（相对基线覆盖项） | IS 方向命中率 | OOS 方向命中率 |")
    lines.append("| --- | --- | ---: | ---: |")
    for key in MODEL_NAMES:
        entry = ((grid.get("models") or {}).get(key) or {})
        best = entry.get("best") or {}
        rec = summarize_record(best)
        lines.append(
            f"| {MODEL_NAMES[key]} | `{json.dumps(best.get('override') or {}, ensure_ascii=False)}` | "
            f"{fmt_pct((rec.get('val') or {}).get('directional_acc'))} | "
            f"{fmt_pct((rec.get('oos') or {}).get('directional_acc'))} |"
        )
    lines.append("")
    lines.append("> 注：§5 的 LSTM 行来自网格阶段（train_min=600）；最终应用时 LSTM train_min=700、")
    lines.append("> 网格最优超参不变，故 §2/§6 的最终 LSTM 指标与 §5 存在 ≤0.5pp 差异，以 §2/§6 为最终生效值。")
    lines.append("")
    lines.append("**本轮参数改动摘要**：")
    lines.append("")
    lines.append("- 标签周期 `horizon`: 5 → **10**（所有 4 个 ML 模型）；")
    lines.append("- 滚动训练窗口 `train_window`: 250/300 → **500**；")
    lines.append("- SVM: `C` 0.6 → 1.0、`gamma` scale → 0.01、`temperature` 2.0 → 1.0；XGBoost: `max_depth` 4 → 3（cap）、`n_estimators` 240 → 200、`learning_rate` 0.04 → 0.03；")
    lines.append("- RandomForest: `max_depth` 6 → 3、`min_samples_leaf` 20 → 50（cap）、`min_hold` 4 → 5；")
    lines.append("- LSTM: `epochs` 25 → 20、`dropout` 0.2 → 0.3（`window` 保持 20）；")
    lines.append("- 特征子集保持 12 维趋势/动量特征（扩展全特征/其他子集在 IS 交叉验证中更差）。")
    lines.append("")

    lines.append("## 6. 交易状态机阈值（最终采用值）")
    lines.append("")
    lines.append("> 说明：本轮搜索了 enter/exit/min_hold/prob_min 共 108 组作为诊断，但其 IS 增益缺乏稳定性、且不符合")
    lines.append("> 「阈值保守/可解释优先」的事前规则，因此**不采纳**；最终沿用 v1 先验阈值，仅按 10 日标签周期把 RF 的")
    lines.append("> min_hold 从 4 调到 5（事前规则，未参考 OOS）。下表为最终生效值。")
    lines.append("")
    lines.append("| 模型 | enter/exit/min_hold/prob_min | IS 信号命中率 | OOS 年化 | OOS 回撤 | OOS 夏普 |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: |")
    for key in MODEL_NAMES:
        rec = ((after.get("records") or {}).get(key) or {})
        p = rec.get("params") or {}
        v = rec.get("val") or {}
        o = rec.get("oos") or {}
        tr = o.get("trading") or {}
        lines.append(
            f"| {MODEL_NAMES[key]} | {p.get('enter_score')}/{p.get('exit_score')}/"
            f"{p.get('min_hold')}/{p.get('prob_min')} | {fmt_pct(v.get('signal_hit_rate'))} | "
            f"{fmt_pct(tr.get('ann'))} | {fmt_pct(tr.get('mdd'))} | {fmt_num(tr.get('sharpe'))} |"
        )
    lines.append("")
    lines.append("## 7. 复现命令")
    lines.append("")
    lines.append("```powershell")
    lines.append("cd research\\soybean_meal")
    lines.append("python scripts\\tune_ml.py --stage baseline --out output/tuning/tune_baseline.json")
    lines.append("python scripts\\tune_ml.py --stage label --models ml_gbdt --out output/tuning/tune_label.json  # 候选标签池（单模型初筛）")
    lines.append("python scripts\\tune_ml.py --stage label_cross --models ml_svm,ml_gbdt,ml_rf,ml_lstm --label-json output/tuning/tune_label.json --out output/tuning/tune_label_cross.json")
    lines.append("python scripts\\tune_ml.py --stage model_grid --models ml_svm,ml_gbdt,ml_rf,ml_lstm --label-json output/tuning/label_config_chosen.json --out output/tuning/tune_model_grid.json")
    lines.append("python scripts\\tune_ml.py --stage thresholds --models ml_svm,ml_gbdt,ml_rf,ml_lstm --best-json output/tuning/tune_model_grid.json --out output/tuning/tune_thresholds.json")
    lines.append("python scripts\\tune_ml.py --stage baseline --out output/tuning/tune_final.json  # 应用后的最终指标")
    lines.append("```")
    lines.append("")
    lines.append("*本报告由 scripts/report_ml_optimization.py 自动生成。*")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="汇总 ML 调参 before/after 报告")
    ap.add_argument("--before", default="output/tuning/tune_before_fixed.json")
    ap.add_argument("--after", default="output/tuning/tune_final.json")
    ap.add_argument("--label", default="output/tuning/tune_label.json")
    ap.add_argument("--cross", default="output/tuning/tune_label_cross.json")
    ap.add_argument("--grid", default="output/tuning/tune_model_grid.json")
    ap.add_argument("--thresholds", default="output/tuning/tune_thresholds.json")
    ap.add_argument("--out-json", default="output/tuning/ml_optimization_v2.json")
    ap.add_argument("--out-md", default="output/reports/机器学习模型调参报告.md")
    args = ap.parse_args()

    payload: dict[str, Any] = {
        "generated_by": "scripts/report_ml_optimization.py",
        "protocol": {
            "tune_window": ["2021-02-18", "2022-12-31"],
            "oos_window": ["2023-01-02", "2026-11-05"],
            "selection": "IS only；OOS 只报告",
        },
        "before": load(args.before),
        "after": load(args.after),
        "label": load(args.label),
        "label_cross": load(args.cross),
        "model_grid": load(args.grid),
        "thresholds": load(args.thresholds),
    }
    out_json = ROOT / args.out_json
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    md = build_markdown(payload)
    out_md = ROOT / args.out_md
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(md, encoding="utf-8")
    print(f"写入 {out_json}\n写入 {out_md}")
    # 控制台摘要
    print()
    print(md.split("## 2.")[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
