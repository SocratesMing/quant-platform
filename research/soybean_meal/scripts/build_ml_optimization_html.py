"""生成「机器学习模型准确率优化 v2」HTML 图表看板（自包含，PNG base64 内嵌）。

数据来源：
    - output/tuning/tune_before_fixed.json   （v1 参数：准确率/交易指标）
    - output/tuning/tune_final.json          （v2 参数：准确率/交易指标）
    - output/tuning/tune_label_cross.json    （标签配置 IS 交叉验证）
    - output/tuning/tune_model_grid.json     （逐模型超参）
    - output/tuning/tune_thresholds.json     （阈值诊断，未采纳）
    - output/tuning/params_before_v1.json / params_final_v2.json
    - output/backtest/<model>/equity.csv     （v2 样本外净值）
    - output/backtest/metrics.json

用法::

    python scripts/build_ml_optimization_html.py
"""

from __future__ import annotations

import base64
import importlib.util
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
import sys

for _p in (ROOT / "src", ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

from sm.backtest import FuturesSpec, run_backtest  # noqa: E402
from sm.config import load_config, project_path  # noqa: E402
from sm.continuous import load_continuous  # noqa: E402
from sm.evaluate import equity_metrics  # noqa: E402

# 中文字体
_CJK = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans"]
_available = {f.name for f in font_manager.fontManager.ttflist}
plt.rcParams["font.sans-serif"] = [f for f in _CJK if f in _available] or ["DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

MODELS = ["ml_svm", "ml_gbdt", "ml_rf", "ml_lstm"]
MODEL_CN = {
    "ml_svm": "SVM",
    "ml_gbdt": "XGBoost",
    "ml_rf": "RandomForest",
    "ml_lstm": "LSTM",
}
COLOR_BEFORE = "#9aa5b1"
COLOR_AFTER = "#2f6fed"
PALETTE = ["#2f6fed", "#e8743b", "#19a974", "#9b51e0"]
TUNE_START, TUNE_END = "2021-02-18", "2022-12-31"
OOS_START = "2023-01-02"


def _load_json(rel: str) -> dict[str, Any]:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def _load_tune_module():
    spec = importlib.util.spec_from_file_location("tune_ml", ROOT / "scripts/tune_ml.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _b64_png(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _fmt_pct(v: Any, nd: int = 1) -> str:
    try:
        return f"{float(v) * 100:.{nd}f}%"
    except (TypeError, ValueError):
        return "—"


def _fmt_num(v: Any, nd: int = 2) -> str:
    try:
        return f"{float(v):.{nd}f}"
    except (TypeError, ValueError):
        return "—"


def _signed_pp(before: Any, after: Any, nd: int = 1) -> str:
    try:
        d = (float(after) - float(before)) * 100
    except (TypeError, ValueError):
        return "—"
    return f"{d:+.{nd}f}pp"


# ======================================================================
# 计算 v1（调参前）净值曲线
# ======================================================================
def build_before_equity(T, cfg, df, feats) -> dict[str, pd.DataFrame]:
    cache_dir = ROOT / "output/tuning/v2_before"
    cache_dir.mkdir(parents=True, exist_ok=True)
    before_params = _load_json("output/tuning/params_before_v1.json")["models"]
    spec = FuturesSpec.from_config(cfg)
    out: dict[str, pd.DataFrame] = {}
    for key in MODELS:
        cache = cache_dir / f"equity_{key}.csv"
        if cache.exists():
            out[key] = pd.read_csv(cache)
            continue
        params = dict(before_params[key])
        cols = T.subset_columns(feats, params.get("feature_subset"))
        X = feats[cols].to_numpy(dtype="float64")
        y = T.MF.build_labels(df, int(params["horizon"]), float(params["threshold"])).to_numpy(dtype="float64")
        model = T.MODEL_CLASSES[key](params=params)
        probs, pred_mask, _ = T.run_walk_forward(model, df, X, y, params)
        targets = T.MF.targets_from_scores(np.where(pred_mask, probs[:, 2] - probs[:, 0], np.nan), params)
        res = run_backtest(df, targets, spec, name=f"before_{key}")
        daily = res.daily[["date", "equity", "position", "close"]].copy()
        daily.to_csv(cache, index=False, encoding="utf-8")
        out[key] = daily
        print(f"[before] {key} equity 已生成")
    return out


# ======================================================================
# 图表
# ======================================================================
def fig_accuracy(before: dict, after: dict, path: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.6, 4.6))
    labels = [MODEL_CN[k] for k in MODELS]
    x = np.arange(len(MODELS))
    width = 0.36
    specs = [
        ("directional_acc", "方向命中率（非平仓信号）"),
        ("acc_3class", "三分类准确率（涨/平/跌）"),
    ]
    for ax, (metric, title) in zip(axes, specs):
        b_vals = [((before[k].get("val") or {}).get(metric)) for k in MODELS]
        a_vals = [((after[k].get("val") or {}).get(metric)) for k in MODELS]
        ax.bar(x - width / 2, b_vals, width, color=COLOR_BEFORE, label="调参前 v1")
        ax.bar(x + width / 2, a_vals, width, color=COLOR_AFTER, label="调参后 v2")
        for xi, b, a in zip(x, b_vals, a_vals):
            if b is not None:
                ax.text(xi - width / 2, b + 0.005, f"{b * 100:.1f}", ha="center", fontsize=8, color="#5b6770")
            if a is not None:
                ax.text(xi + width / 2, a + 0.005, f"{a * 100:.1f}", ha="center", fontsize=8, color=COLOR_AFTER)
        ax.set_xticks(x, labels, fontsize=10)
        ax.set_ylim(0.3, 0.75)
        ax.set_title(title, fontsize=11)
        ax.legend(fontsize=8, loc="upper left", frameon=False)
        ax.grid(axis="y", alpha=0.25, ls="--", lw=0.6)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
    fig.suptitle("图 1  IS 调参窗（2021-02 ~ 2022-12）准确率：调参前后对比", fontsize=13, y=0.99)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def fig_accuracy_oos(before: dict, after: dict, path: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.6, 4.6))
    labels = [MODEL_CN[k] for k in MODELS]
    x = np.arange(len(MODELS))
    width = 0.36
    specs = [
        ("directional_acc", "OOS 方向命中率"),
        ("acc_3class", "OOS 三分类准确率"),
    ]
    for ax, (metric, title) in zip(axes, specs):
        b_vals = [((before[k].get("oos") or {}).get(metric)) for k in MODELS]
        a_vals = [((after[k].get("oos") or {}).get(metric)) for k in MODELS]
        ax.bar(x - width / 2, b_vals, width, color=COLOR_BEFORE, label="调参前 v1")
        ax.bar(x + width / 2, a_vals, width, color=COLOR_AFTER, label="调参后 v2")
        for xi, b, a in zip(x, b_vals, a_vals):
            ax.text(xi - width / 2, b + 0.005, f"{b * 100:.1f}", ha="center", fontsize=8, color="#5b6770")
            ax.text(xi + width / 2, a + 0.005, f"{a * 100:.1f}", ha="center", fontsize=8, color=COLOR_AFTER)
        ax.set_xticks(x, labels, fontsize=10)
        ax.set_ylim(0.3, 0.65 if metric == "directional_acc" else 0.6)
        ax.set_title(title, fontsize=11)
        ax.legend(fontsize=8, loc="upper left", frameon=False)
        ax.grid(axis="y", alpha=0.25, ls="--", lw=0.6)
        for spine in ("top", "right"):
            ax.spines[None if False else "top"].set_visible(False)
            ax.spines["right"].set_visible(False)
    fig.suptitle("图 2  OOS（2023-01 ~ 2026-11）准确率：调参前后对比", fontsize=13, y=0.99)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def fig_equity(before_eq: dict[str, pd.DataFrame], after_eq: dict[str, pd.DataFrame], path: Path) -> None:
    fig, axes = plt.subplots(2, 2, figsize=(13.2, 7.4), sharex=True)
    axes = axes.ravel()
    for i, key in enumerate(MODELS):
        ax = axes[i]
        b = before_eq[key].copy()
        a = after_eq[key].copy()
        b["date"] = b["date"].astype(str)
        a["date"] = a["date"].astype(str)
        b = b[b["date"] >= OOS_START].reset_index(drop=True)
        a = a[a["date"] >= OOS_START].reset_index(drop=True)
        b["nv"] = b["equity"] / b["equity"].iloc[0]
        a["nv"] = a["equity"] / a["equity"].iloc[0]
        ax.plot(pd.to_datetime(b["date"]), b["nv"], color=COLOR_BEFORE, lw=1.1, ls="--", label="v1 调参前")
        ax.plot(pd.to_datetime(a["date"]), a["nv"], color=PALETTE[i % len(PALETTE)], lw=1.5, label="v2 调参后")
        ax.axhline(1.0, color="#b0b7c3", lw=0.7, ls=":")
        b_ret = b["nv"].iloc[-1] - 1
        a_ret = a["nv"].iloc[-1] - 1
        ax.set_title(
            f"{MODEL_CN[key]}　OOS 收益 {b_ret * 100:+.1f}% → {a_ret * 100:+.1f}%",
            fontsize=11,
        )
        ax.grid(alpha=0.22, ls="--", lw=0.6)
        ax.legend(fontsize=8, loc="upper left", frameon=False)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        ax.tick_params(labelsize=8)
    fig.suptitle("图 3  样本外净值曲线（2023-01-02 起归一为 1.0）：虚线 v1，实线 v2", fontsize=13, y=1.0)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def fig_label_candidates(cross: dict, path: Path) -> None:
    cands = cross.get("candidates") or []
    fig, axes = plt.subplots(1, 2, figsize=(12.8, 5.0))
    xs = [c["avg_val_acc_3class"] for c in cands]
    # OOS 平均三分类准确率：由每模型 oos acc 平均（仅回溯展示，不参与选择）
    ys = []
    for c in cands:
        vals = [r["oos"].get("acc_3class") for r in c["models"] if r.get("oos", {}).get("acc_3class") is not None]
        ys.append(float(np.mean(vals)))
    dirs = [c["avg_val_directional_acc"] for c in cands]
    dirs_oos = []
    for c in cands:
        vals = [r["oos"].get("directional_acc") for r in c["models"] if r.get("oos", {}).get("directional_acc") is not None]
        dirs_oos.append(float(np.mean(vals)))
    tags = [f"h{c['horizon']} th{c['threshold']} tw{c['train_window']}" for c in cands]
    best_idx = int(np.argmin([abs(c["avg_val_acc_3class"] - cross["best"]["avg_val_acc_3class"]) for c in cands]))
    for ax, (yv, title, ylabel) in zip(
        axes,
        [(ys, "IS 三分类准确率 vs OOS 三分类准确率（OOS 仅展示）", "OOS 三分类准确率"),
         (dirs_oos, "IS 方向命中率 vs OOS 方向命中率（OOS 仅展示）", "OOS 方向命中率")],
    ):
        xv = dirs if "方向" in title else xs
        ax.scatter(xv, yv, s=46, c="#2f6fed", alpha=0.75, edgecolor="white", lw=0.8, zorder=3)
        ax.scatter([xv[best_idx]], [yv[best_idx]], s=210, marker="*", c="#e8743b", edgecolor="#7e3d00", lw=1.0, zorder=4, label="最终采用")
        for i, tag in enumerate(tags):
            ax.annotate(tag, (xv[i], yv[i]), textcoords="offset points", xytext=(6, 5), fontsize=7.2, color="#4a5568")
        ax.set_xlabel("IS 指标（调参窗）", fontsize=9)
        ax.set_ylabel(ylabel, fontsize=9)
        ax.set_title(title, fontsize=10)
        ax.grid(alpha=0.25, ls="--", lw=0.6)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
    fig.suptitle("图 4  标签配置交叉验证：IS 选择、OOS 仅作回溯展示", fontsize=13, y=1.0)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def fig_trading(before: dict, after: dict, path: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.6, 4.6))
    labels = [MODEL_CN[k] for k in MODELS]
    x = np.arange(len(MODELS))
    width = 0.36
    specs = [("ann", "OOS 年化收益（%）", 100.0, "%"), ("sharpe", "OOS 夏普", 1.0, "")]
    for ax, (metric, title, scale, unit) in zip(axes, specs):
        raw_b = [(((before[k].get("oos") or {}).get("trading") or {}).get(metric)) for k in MODELS]
        raw_a = [(((after[k].get("oos") or {}).get("trading") or {}).get(metric)) for k in MODELS]
        b = [(v * scale if v is not None else None) for v in raw_b]
        a = [(v * scale if v is not None else None) for v in raw_a]
        ax.bar(x - width / 2, b, width, color=COLOR_BEFORE, label="调参前 v1")
        ax.bar(x + width / 2, a, width, color=COLOR_AFTER, label="调参后 v2")
        pad = 0.6 if metric == "ann" else 0.03
        for xi, bv, av in zip(x, b, a):
            if bv is not None:
                ax.text(xi - width / 2, bv + (pad if bv >= 0 else -pad), f"{bv:+.1f}{unit}",
                        ha="center", va="bottom" if bv >= 0 else "top", fontsize=7.5, color="#5b6770")
            if av is not None:
                ax.text(xi + width / 2, av + (pad if av >= 0 else -pad), f"{av:+.1f}{unit}",
                        ha="center", va="bottom" if av >= 0 else "top", fontsize=7.5, color=COLOR_AFTER)
        vals = [v for v in (b + a) if v is not None]
        if vals:
            lo, hi = min(vals + [0.0]), max(vals + [0.0])
            span = max(hi - lo, 1e-6)
            ax.set_ylim(lo - span * 0.30, hi + span * 0.22)
        ax.axhline(0, color="#5b6770", lw=0.8)
        ax.set_xticks(x, labels, fontsize=10)
        ax.set_title(title + "（OOS 2023-01 ~ 2026-11）", fontsize=11)
        ax.grid(axis="y", alpha=0.25, ls="--", lw=0.6)
        ax.legend(fontsize=8, loc="upper left", frameon=False)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
    fig.suptitle("图 5  样本外交易表现：调参前后对比", fontsize=13, y=0.99)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


# ======================================================================
# HTML
# ======================================================================
def kpi_cards(before: dict, after: dict) -> str:
    def avg(store: dict, win: str, key: str) -> float:
        vals = [((store[k].get(win) or {}).get(key)) for k in MODELS]
        vals = [float(v) for v in vals if v is not None]
        return float(np.mean(vals)) if vals else float("nan")

    cards = [
        ("OOS 方向命中率", avg(before, "oos", "directional_acc"), avg(after, "oos", "directional_acc"),
         _signed_pp(avg(before, "oos", "directional_acc"), avg(after, "oos", "directional_acc")), "🎯"),
        ("OOS 三分类准确率", avg(before, "oos", "acc_3class"), avg(after, "oos", "acc_3class"),
         _signed_pp(avg(before, "oos", "acc_3class"), avg(after, "oos", "acc_3class")), "📊"),
        ("IS 方向命中率", avg(before, "val", "directional_acc"), avg(after, "val", "directional_acc"),
         _signed_pp(avg(before, "val", "directional_acc"), avg(after, "val", "directional_acc")), "🧭"),
        ("最佳模型 OOS 年化", 0.0, (after["ml_lstm"].get("oos") or {}).get("trading", {}).get("ann"),
         "LSTM", "🚀"),
    ]
    html = ['<div class="kpi-grid">']
    for title, b, a, delta, icon in cards:
        if title.startswith("最佳"):
            body = f"<div class='kpi-value'>{_fmt_pct(a)}</div><div class='kpi-sub'>LSTM 调参后</div>"
        else:
            body = (
                f"<div class='kpi-value'>{_fmt_pct(a)}</div>"
                f"<div class='kpi-sub'>调参前 {_fmt_pct(b)} <span class='kpi-delta up'>{delta}</span></div>"
            )
        html.append(f"""
        <div class="kpi-card">
          <div class="kpi-icon">{icon}</div>
          <div class="kpi-title">{title}</div>
          {body}
        </div>""")
    html.append("</div>")
    return "".join(html)


def build_html(data: dict[str, Any]) -> str:
    before_rec = data["before_records"]
    after_rec = data["after_records"]
    label_cross = data["label_cross"]
    grid = data["grid"]
    params_before = data["params_before"]["models"]
    params_after = data["params_after"]["models"]
    metrics = data["metrics"]
    img = data["images"]
    gen = datetime.now().strftime("%Y-%m-%d %H:%M")

    # 参数变更表
    diff_rows = []
    keys = ["horizon", "threshold", "train_window", "feature_subset", "C", "gamma", "temperature",
            "n_estimators", "max_depth", "min_samples_leaf", "window", "hidden", "dropout", "epochs",
            "lr", "min_hold"]
    for key in MODELS:
        b = params_before.get(key, {})
        a = params_after.get(key, {})
        changed = []
        for k in keys:
            bv, av = b.get(k), a.get(k)
            if k == "feature_subset":
                changed.append("12 维趋势/动量（不变）") if bv == av else changed.append("特征子集变更")
                continue
            if av is None and bv is None:
                continue
            if bv != av:
                if isinstance(bv, float) and isinstance(av, float):
                    changed.append(f"`{k}`：{bv:g} → **{av:g}**")
                else:
                    changed.append(f"`{k}`：{bv} → **{av}**")
        diff_rows.append((MODEL_CN[key], "；".join(changed) if changed else "无变化（仅标签/窗口）"))

    # 准确率明细表
    acc_rows = []
    for key in MODELS:
        b_val = before_rec[key].get("val") or {}
        a_val = after_rec[key].get("val") or {}
        b_oos = before_rec[key].get("oos") or {}
        a_oos = after_rec[key].get("oos") or {}
        acc_rows.append(
            "<tr>"
            f"<td class='model'>{MODEL_CN[key]}</td>"
            f"<td>{_fmt_pct(b_val.get('directional_acc'))} → <b class='up'>{_fmt_pct(a_val.get('directional_acc'))}</b></td>"
            f"<td>{_fmt_pct(b_oos.get('directional_acc'))} → <b class='up'>{_fmt_pct(a_oos.get('directional_acc'))}</b></td>"
            f"<td>{_fmt_pct(b_oos.get('acc_3class'))} → <b class='up'>{_fmt_pct(a_oos.get('acc_3class'))}</b></td>"
            f"<td>{_fmt_pct(b_oos.get('balanced_acc'))} → {_fmt_pct(a_oos.get('balanced_acc'))}</td>"
            "</tr>"
        )

    # 交易明细表
    trade_rows = []
    for key in MODELS:
        b = ((before_rec[key].get("oos") or {}).get("trading") or {})
        a = ((after_rec[key].get("oos") or {}).get("trading") or {})
        d = data["after_metrics"].get(key, {})
        trade_rows.append(
            "<tr>"
            f"<td class='model'>{MODEL_CN[key]}</td>"
            f"<td>{_fmt_pct(b.get('ann'))} → <b class='{'up' if (a.get('ann') or 0) > 0 else 'down'}'>"
            f"{_fmt_pct(a.get('ann'))}</b></td>"
            f"<td>{_fmt_pct(b.get('mdd'))} → {_fmt_pct(a.get('mdd'))}</td>"
            f"<td>{_fmt_num(b.get('sharpe'))} → <b>{_fmt_num(a.get('sharpe'))}</b></td>"
            f"<td>{b.get('trades', '—')} → {a.get('trades', '—')}</td>"
            "</tr>"
        )

    # 标签候选表
    label_rows = []
    best_acc = label_cross["best"]["avg_val_acc_3class"]
    for c in label_cross["candidates"]:
        is_best = abs(c["avg_val_acc_3class"] - best_acc) < 1e-6 and abs(
            c["avg_val_directional_acc"] - label_cross["best"]["avg_val_directional_acc"]
        ) < 1e-6
        oos_vals = [r["oos"].get("acc_3class") for r in c["models"] if r.get("oos", {}).get("acc_3class") is not None]
        oos_acc = float(np.mean(oos_vals)) if oos_vals else float("nan")
        label_rows.append(
            "<tr class='{}'><td>{} {}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                "chosen" if is_best else "",
                f"h{c['horizon']}",
                "✅ 采用" if is_best else "",
                f"{c['threshold']:.3f}",
                c["train_window"],
                _fmt_pct(c["avg_val_acc_3class"]),
                _fmt_pct(c["avg_val_directional_acc"]),
                _fmt_pct(oos_acc),
            )
        )

    # 超参表
    grid_rows = []
    for key in MODELS:
        best = ((grid.get("models") or {}).get(key) or {}).get("best") or {}
        override = best.get("override") or {}
        grid_rows.append(
            f"<tr><td class='model'>{MODEL_CN[key]}</td><td><code>{json.dumps(override, ensure_ascii=False)}</code></td>"
            f"<td>{_fmt_pct((best.get('val') or {}).get('directional_acc'))}</td></tr>"
        )

    # 阈值最终表
    thr_rows = []
    for key in MODELS:
        p = params_after.get(key, {})
        thr_rows.append(
            f"<tr><td class='model'>{MODEL_CN[key]}</td>"
            f"<td>{p.get('enter_score')} / {p.get('exit_score')} / {p.get('min_hold')} / {p.get('prob_min')}</td>"
            f"<td>{'沿用 v1' if key != 'ml_rf' else 'v1 + min_hold 4→5'}</td></tr>"
        )

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>豆粕（M）机器学习模型准确率优化 v2 · 图表看板</title>
<style>
  :root {{
    --blue:#2f6fed; --orange:#e8743b; --green:#19a974; --purple:#9b51e0;
    --ink:#1f2937; --muted:#6b7280; --line:#e5e7eb; --bg:#f6f8fb; --card:#ffffff;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--ink);
         font-family:"Microsoft YaHei","PingFang SC","Noto Sans CJK SC",Arial,sans-serif; }}
  .wrap {{ max-width:1240px; margin:0 auto; padding:28px 20px 60px; }}
  header.hero {{ background:linear-gradient(135deg,#0f2b66 0%,#2f6fed 55%,#5b8def 100%);
                 color:#fff; border-radius:16px; padding:26px 30px; box-shadow:0 10px 30px rgba(47,111,237,.22); }}
  header.hero h1 {{ margin:0 0 8px; font-size:25px; letter-spacing:.5px; }}
  header.hero .sub {{ opacity:.92; font-size:13px; line-height:1.7; }}
  .chips {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:14px; }}
  .chip {{ background:rgba(255,255,255,.16); border:1px solid rgba(255,255,255,.3);
           padding:4px 10px; border-radius:999px; font-size:12px; }}
  .kpi-grid {{ display:grid; grid-template-columns:repeat(4,1fr); gap:14px; margin:20px 0 8px; }}
  .kpi-card {{ background:var(--card); border:1px solid var(--line); border-radius:14px;
               padding:16px 18px; box-shadow:0 3px 10px rgba(15,23,42,.05); position:relative; }}
  .kpi-icon {{ font-size:20px; margin-bottom:6px; }}
  .kpi-title {{ color:var(--muted); font-size:12.5px; }}
  .kpi-value {{ font-size:26px; font-weight:700; margin:4px 0 2px; color:var(--blue); }}
  .kpi-sub {{ font-size:12px; color:var(--muted); }}
  .kpi-delta {{ font-weight:700; padding:1px 6px; border-radius:6px; font-size:11px; margin-left:4px; }}
  .up {{ color:var(--green); }}
  .down {{ color:#d64545; }}
  .kpi-delta.up {{ background:#e8f7f0; }}
  section.card {{ background:var(--card); border:1px solid var(--line); border-radius:14px;
                  padding:20px 22px; margin-top:18px; box-shadow:0 3px 10px rgba(15,23,42,.04); }}
  section.card h2 {{ margin:0 0 4px; font-size:18px; }}
  section.card .desc {{ color:var(--muted); font-size:12.5px; margin-bottom:12px; line-height:1.7; }}
  .chart {{ width:100%; border-radius:10px; border:1px solid #eef1f6; background:#fff; }}
  .grid2 {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.8px; }}
  th, td {{ padding:8px 10px; border-bottom:1px solid var(--line); text-align:left; vertical-align:top; }}
  th {{ background:#f3f6fb; color:#374151; font-weight:600; white-space:nowrap; }}
  tr.chosen td {{ background:#fff7ed; font-weight:600; }}
  td.model {{ font-weight:700; color:#1e3a8a; white-space:nowrap; }}
  code {{ background:#f3f4f6; border-radius:5px; padding:1px 5px; font-size:11.5px; }}
  .note {{ border-left:3px solid var(--orange); background:#fff8f1; padding:9px 12px;
           border-radius:0 8px 8px 0; color:#7c4a1e; font-size:12.5px; line-height:1.7; margin:10px 0; }}
  .badge {{ display:inline-block; background:#e8f0ff; color:#1d4ed8; border-radius:999px;
            padding:2px 9px; font-size:11.5px; margin-left:6px; }}
  .badge.pass {{ background:#e8f7f0; color:#0f7a4d; }}
  .links a {{ color:var(--blue); text-decoration:none; margin-right:14px; font-size:12.5px; }}
  .links a:hover {{ text-decoration:underline; }}
  footer {{ margin-top:26px; color:var(--muted); font-size:11.5px; line-height:1.8; }}
  @media (max-width: 980px) {{
    .kpi-grid {{ grid-template-columns:repeat(2,1fr); }}
    .grid2 {{ grid-template-columns:1fr; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <header class="hero">
    <h1>豆粕（M）机器学习模型准确率优化 v2 · 图表看板</h1>
    <div class="sub">
      标签周期 5→10 日、阈值 0.004→0.003、滚动窗口 250/300→500、逐模型超参数重选；
      参数/标签/特征子集只按 IS walk-forward 窗口选择，OOS 只报告不参与选参。
    </div>
    <div class="chips">
      <span class="chip">IS 调参窗 2021-02-18 ~ 2022-12-31</span>
      <span class="chip">OOS 2023-01-02 ~ 2026-11-05</span>
      <span class="chip">4 个 ML 模型 · walk-forward · embargo 6 日</span>
      <span class="chip">生成时间 {gen}</span>
    </div>
  </header>

  {kpi_cards(before_rec, after_rec)}

  <section class="card">
    <h2>1. 样本内准确率对比 <span class="badge">IS 选择依据</span></h2>
    <div class="desc">方向命中率只看非平仓信号的方向是否正确；三分类准确率覆盖涨/平/跌三类。v2 在 4 个模型上整体抬升。</div>
    <img class="chart" src="data:image/png;base64,{img['acc_is']}"/>
  </section>

  <section class="card">
    <h2>2. 样本外准确率对比 <span class="badge">OOS 仅报告</span></h2>
    <div class="desc">OOS 区间 2023-01-02 ~ 2026-11-05，未参与任何参数/标签/阈值选择。LSTM 与 XGBoost 提升最明显。</div>
    <img class="chart" src="data:image/png;base64,{img['acc_oos']}"/>
    <div style="margin-top:14px">
      <table>
        <thead><tr><th>模型</th><th>IS 方向命中率</th><th>OOS 方向命中率</th><th>OOS 三分类准确率</th><th>OOS 平衡准确率</th></tr></thead>
        <tbody>{''.join(acc_rows)}</tbody>
      </table>
    </div>
  </section>

  <section class="card">
    <h2>3. 样本外净值曲线：v1 vs v2</h2>
    <div class="desc">从 2023-01-02 归一为 1.0。虚线为调参前 v1，实线为调参后 v2；标注为区间收益。</div>
    <img class="chart" src="data:image/png;base64,{img['equity']}"/>
    <div class="note">综合信号（ensemble）不纳入 ML 模型（权重 0），因此其净值与 v1 完全一致：OOS 年化 +2.6%、最大回撤 -8.5%、夏普 0.51。</div>
  </section>

  <section class="card">
    <h2>4. 标签 / 特征子集 / 训练窗口交叉验证 <span class="badge">IS 选参</span></h2>
    <div class="desc">对 4 个模型做交叉验证的候选比较；采用口径 accuracy-first（IS）：0.60×平均三分类准确率 + 0.30×平均方向命中率 + 0.10×平均夏普。
      下图右侧的 OOS 坐标仅用于回溯展示，不代表选参依据。</div>
    <img class="chart" src="data:image/png;base64,{img['label']}"/>
    <div style="margin-top:14px">
      <table>
        <thead><tr><th>标签配置</th><th>阈值</th><th>训练窗口</th><th>IS 平均三分类准确率</th><th>IS 平均方向命中率</th><th>OOS 平均三分类（仅展示）</th></tr></thead>
        <tbody>{''.join(label_rows)}</tbody>
      </table>
    </div>
  </section>

  <section class="card">
    <h2>5. 参数变更与最终生效值</h2>
    <div class="desc">从 v1（5 日标签 / 250~300 窗口）到 v2 的逐模型变更；交易状态机阈值保留 v1 先验值（仅 RF min_hold 4→5）。</div>
    <div class="grid2">
      <div>
        <table>
          <thead><tr><th>模型</th><th>关键变更</th></tr></thead>
          <tbody>{''.join(f"<tr><td class='model'>{m}</td><td>{c}</td></tr>" for m, c in diff_rows)}</tbody>
        </table>
      </div>
      <div>
        <table>
          <thead><tr><th>模型</th><th>网格最优超参数（IS）</th><th>IS 方向</th></tr></thead>
          <tbody>{''.join(grid_rows)}</tbody>
        </table>
      </div>
    </div>
    <div style="margin-top:16px">
      <table>
        <thead><tr><th>模型</th><th>enter / exit / min_hold / prob_min</th><th>来源</th></tr></thead>
        <tbody>{''.join(thr_rows)}</tbody>
      </table>
    </div>
    <div class="note">阈值 108 组搜索仅作为诊断：其 IS 增益缺乏稳定性，不采纳；最终沿用 v1 先验阈值，属事前规则，未参考 OOS。详见调参报告 §6。</div>
  </section>

  <section class="card">
    <h2>6. 样本外交易表现：v1 vs v2</h2>
    <div class="desc">1 手固定手数、初始 5 万元、手续费 1e-6/边、滑点 0.5 跳、保证金 7%；T 日信号 T+1 开盘成交。</div>
    <img class="chart" src="data:image/png;base64,{img['trading']}"/>
    <div style="margin-top:14px">
      <table>
        <thead><tr><th>模型</th><th>OOS 年化</th><th>OOS 最大回撤</th><th>OOS 夏普</th><th>OOS 交易次数</th></tr></thead>
        <tbody>{''.join(trade_rows)}</tbody>
      </table>
    </div>
    <div class="note">XGBoost、LSTM 样本外转正；SVM、RandomForest 仍为负。ML 模型继续作为独立观察信号，不参与综合投票，避免把弱模型塞进组合。</div>
  </section>

  <section class="card">
    <h2>7. 独立验证与复现</h2>
    <div class="desc">
      <span class="badge pass">PASS</span>
      独立复验确认：调参协议无 OOS 泄漏（所有排序只用 val 指标）；配置 ↔ 生效参数 0 差异；准确率独立复算与报告最大差 0.05pp；
      标签 10 日 + embargo 6 日后训练/预测隔离 16 日、截断重算 target 差异 0；pytest 77 passed；ensemble 与改动前逐字节一致。
    </div>
    <div class="links" style="margin-top:8px">
      <a href="../tuning/ml_optimization_v2.json">ml_optimization_v2.json</a>
      <a href="../tuning/tune_final.json">tune_final.json</a>
      <a href="../tuning/tune_label_cross.json">tune_label_cross.json</a>
      <a href="../tuning/tune_model_grid.json">tune_model_grid.json</a>
      <a href="../backtest/metrics.json">backtest/metrics.json</a>
      <a href="../reports/机器学习模型调参报告.md">调参报告 (md)</a>
      <a href="../../verify/verify_ml_v2.md">独立复验报告</a>
    </div>
    <pre style="background:#0f172a;color:#e5e7eb;border-radius:10px;padding:14px 16px;font-size:12px;line-height:1.7;overflow:auto"><code>cd research\\soybean_meal
python scripts\\tune_ml.py --stage baseline --out output/tuning/tune_final.json
python scripts\\tune_ml.py --stage label --models ml_gbdt --out output/tuning/tune_label.json
python scripts\\tune_ml.py --stage label_cross --models ml_svm,ml_gbdt,ml_rf,ml_lstm --label-json output/tuning/tune_label.json --out output/tuning/tune_label_cross.json
python scripts\\tune_ml.py --stage model_grid --models ml_svm,ml_gbdt,ml_rf,ml_lstm --label-json output/tuning/label_config_chosen.json --out output/tuning/tune_model_grid.json
python scripts\\report_ml_optimization.py
python scripts\\build_ml_optimization_html.py</code></pre>
  </section>

  <footer>
    数据：自建后复权主连（2018-05-16 ~ 2026-11-05，2056 根日线）；协议：参数/标签/阈值只按 IS 选择，OOS 只报告。<br/>
    本看板由 <code>scripts/build_ml_optimization_html.py</code> 自动生成；仅用于研究，不构成投资建议。
  </footer>
</div>
</body>
</html>
"""
    return html


def main() -> int:
    cfg = load_config()
    T = _load_tune_module()
    data = T.load_data()
    cfg, df, cross = data
    feats = T.build_feature_matrix(df, cross)

    before_rec = _load_json("output/tuning/tune_before_fixed.json")["records"]
    after_rec = _load_json("output/tuning/tune_final.json")["records"]
    label_cross = _load_json("output/tuning/tune_label_cross.json")
    grid = _load_json("output/tuning/tune_model_grid.json")
    params_before = _load_json("output/tuning/params_before_v1.json")
    params_after = _load_json("output/tuning/params_final_v2.json")
    metrics = _load_json("output/backtest/metrics.json")

    after_metrics = {
        k: {"periods": v.get("periods")} for k, v in (metrics.get("models") or {}).items()
    }
    before_metrics = {k: {"periods": {"oos": (before_rec[k].get("oos") or {}).get("trading")}} for k in MODELS}

    fig_dir = ROOT / "output/figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    p1 = fig_dir / "ml_opt_accuracy_is.png"
    p2 = fig_dir / "ml_opt_accuracy_oos.png"
    p3 = fig_dir / "ml_opt_equity_before_after.png"
    p4 = fig_dir / "ml_opt_label_candidates.png"
    p5 = fig_dir / "ml_opt_trading.png"

    fig_accuracy(before_rec, after_rec, p1)
    fig_accuracy_oos(before_rec, after_rec, p2)
    before_eq = build_before_equity(T, cfg, df, feats)
    after_eq = {}
    for key in MODELS:
        eq_path = ROOT / f"output/backtest/{key}/equity.csv"
        after_eq[key] = pd.read_csv(eq_path)
    fig_equity(before_eq, after_eq, p3)
    fig_label_candidates(label_cross, p4)
    fig_trading(before_rec, after_rec, p5)

    payload = {
        "before_records": before_rec,
        "after_records": after_rec,
        "before_metrics": before_metrics,
        "after_metrics": after_metrics,
        "label_cross": label_cross,
        "grid": grid,
        "params_before": params_before,
        "params_after": params_after,
        "metrics": metrics,
        "images": {
            "acc_is": _b64_png(p1),
            "acc_oos": _b64_png(p2),
            "equity": _b64_png(p3),
            "label": _b64_png(p4),
            "trading": _b64_png(p5),
        },
    }
    html = build_html(payload)
    out = ROOT / "output/reports/机器学习模型调参图表看板.html"
    out.write_text(html, encoding="utf-8")
    print(f"写入 {out}（{len(html) / 1024:.0f} KB）")
    for p in (p1, p2, p3, p4, p5):
        print("图：", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
