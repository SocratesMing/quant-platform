"""机器学习模型参数/标签/特征子集搜索与准确率评估。

严格协议：
    - 只用样本内调参窗口（默认 2021-02-18 ~ 2022-12-31，即最早可 walk-forward 预测到 IS 末尾）
      做选择；
    - OOS（2023-01-02 ~ 最新）只记录、不参与任何选择；
    - walk-forward / embargo / 标准化「只用训练集」的规则直接复用模型实现。

阶段：
    baseline     当前生效参数下的基准准确率 / 交易指标（用于 before/after 对比）
    label        标签（horizon/threshold）+ 特征子集 + 训练窗口 的联合搜索（默认用 ml_gbdt 作代表）
    model_grid   选定标签配置后，逐模型超参数网格
    thresholds   选定模型参数后，交易状态机阈值（enter/exit/min_hold/force）网格

用法::

    python scripts/tune_ml.py --stage baseline
    python scripts/tune_ml.py --stage label --out output/tuning/tune_label.json
    python scripts/tune_ml.py --stage model_grid --models ml_svm,ml_rf --out output/tuning/tune_ml_svm_rf.json
    python scripts/tune_ml.py --stage thresholds --models ml_gbdt --out output/tuning/tune_thresholds.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from sm import ml_features as MF  # noqa: E402
from sm.backtest import FuturesSpec, run_backtest  # noqa: E402
from sm.config import load_config, project_path  # noqa: E402
from sm.continuous import load_continuous  # noqa: E402
from sm.evaluate import equity_metrics  # noqa: E402
from sm.models.ml_gbdt import GBDTModel  # noqa: E402
from sm.models.ml_lstm import LSTMModel  # noqa: E402
from sm.models.ml_rf import RFModel  # noqa: E402
from sm.models.ml_svm import SVMModel  # noqa: E402

MODEL_CLASSES = {
    "ml_svm": SVMModel,
    "ml_gbdt": GBDTModel,
    "ml_rf": RFModel,
    "ml_lstm": LSTMModel,
}

TUNE_START = "2021-02-18"   # 最早可预测日（train_min 600 + 5 日标签 + embargo 后）
TUNE_END = "2022-12-31"
OOS_START = "2023-01-02"

FEATURE_SUBSETS: dict[str, list[str] | None] = {
    "all45": None,
    "momentum12": list(MF.MOMENTUM_FEATURES),
    "trend16": list(MF.MOMENTUM_FEATURES) + ["atr_pct", "atr_rank_60", "er_20", "macd_hist"],
    "core8": ["ret_1", "ret_5", "ret_20", "ma20_dev", "ma60_dev", "atr_pct", "adx_14", "rsi_14"],
    "meanrev8": ["ret_1", "ret_5", "rsi_14", "boll_pct_b", "boll_bw", "close_loc",
                 "donch_pos_20", "ma20_dev"],
}


# ======================================================================
# 数据与特征
# ======================================================================
def load_data() -> tuple[dict[str, Any], pd.DataFrame, dict[str, pd.DataFrame]]:
    cfg = load_config()
    data = D_load(cfg)
    daily = data["daily"]
    cross = data.get("cross") or MF.load_cross()
    return cfg, daily, cross


def D_load(cfg: dict[str, Any]) -> dict[str, Any]:
    from sm import data as smdata

    return smdata.load_all(cfg, refresh=False, intraday=False)


def build_feature_matrix(df: pd.DataFrame, cross: dict[str, pd.DataFrame]) -> pd.DataFrame:
    feats = MF.build_features(df, cross)
    cols = MF.feature_columns(feats)
    return feats[cols]


def effective_params(cfg: dict[str, Any], key: str) -> dict[str, Any]:
    model = MODEL_CLASSES[key](params=cfg["models"][key]["params"])
    return dict(model.params)


def subset_columns(feats: pd.DataFrame, subset: list[str] | None) -> list[str]:
    """按生产代码的规范列顺序取特征（与 sm.ml_features.ml_targets 完全一致）。"""
    canon = MF.feature_columns(feats)
    if subset:
        keep = set(subset)
        cols = [c for c in canon if c in keep]
        if len(cols) >= 5:
            return cols
    return canon


# ======================================================================
# walk-forward（捕获概率，逻辑与 sm.ml_features._walk_forward 一致）
# ======================================================================
def run_walk_forward(
    model: Any,
    df: pd.DataFrame,
    X: np.ndarray,
    y: np.ndarray,
    params: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, int]:
    n = len(df)
    dates = df["date"].astype(str).to_numpy()
    horizon = int(params["horizon"])
    embargo = int(params["embargo"])
    train_min = int(params["train_min"])
    retrain = max(1, int(params["retrain_days"]))
    pred_start = str(params.get("pred_start") or "2021-01-04")
    feat_ok = np.isfinite(X).all(axis=1)
    usable = feat_ok & np.isfinite(y)
    probs_all = np.full((n, 3), np.nan, dtype="float64")
    pred_mask = np.zeros(n, dtype=bool)

    start_idx = int(np.searchsorted(dates, pred_start))
    first_t = None
    for t in range(max(0, start_idx), n):
        te = t - horizon - embargo
        if te < 0:
            continue
        if int(usable[: te + 1].sum()) >= train_min and bool(feat_ok[t]):
            first_t = t
            break
    if first_t is None:
        return probs_all, pred_mask, 0

    n_chunks = 0
    for t0 in range(first_t, n, retrain):
        t1 = min(t0 + retrain, n)
        te = t0 - horizon - embargo
        if te < 0:
            continue
        train_idx = np.where(usable[: te + 1])[0]
        # 首次可用样本门槛按累计样本判断（train_min）；滚动窗口只限制实际入模样本
        if len(train_idx) < train_min:
            continue
        tw = int(params.get("train_window", 0) or 0)
        if tw > 0 and len(train_idx) > tw:
            train_idx = train_idx[-tw:]
        if len(train_idx) == 0:
            continue
        pred_idx = np.array([t for t in range(t0, t1) if feat_ok[t]], dtype=int)
        if len(pred_idx) == 0:
            continue
        probs = np.asarray(model._fit_predict(X, y, train_idx, pred_idx), dtype="float64")
        if probs.shape != (len(pred_idx), 3):
            raise ValueError(f"概率形状异常 {probs.shape}")
        probs = np.nan_to_num(probs)
        probs_all[pred_idx] = probs
        pred_mask[pred_idx] = True
        n_chunks += 1
    return probs_all, pred_mask, n_chunks


# ======================================================================
# 指标
# ======================================================================
def classification_metrics(
    probs: np.ndarray, labels: np.ndarray, dates: np.ndarray, start: str, end: str
) -> dict[str, Any]:
    """三分类准确率 / 平衡准确率 / 方向命中率 / AUC（只看有预测且标签有效的行）。"""
    mask = (
        pred_ok(probs)
        & np.isfinite(labels)
        & (dates >= start)
        & (dates <= end)
    )
    if mask.sum() < 30:
        return {"n": int(mask.sum())}
    y = labels[mask].astype(int)
    p = probs[mask]
    pred = p.argmax(axis=1) - 1
    acc = float((pred == y).mean())
    recalls = [float((pred[y == c] == c).mean()) for c in (-1, 0, 1) if (y == c).sum() > 0]
    bal_acc = float(np.mean(recalls)) if recalls else 0.0
    # 方向命中率：只在「模型给出方向（argmax≠0）且真实标签有方向」时统计
    dm = (pred != 0) & (y != 0)
    dir_acc = float((pred[dm] == y[dm]).mean()) if dm.sum() >= 20 else float("nan")
    coverage = float((pred != 0).mean())
    flat_recall = float((pred[y == 0] == 0).mean()) if (y == 0).sum() > 0 else float("nan")
    # 二分类 AUC：P(up) / (P(up)+P(down)) 对 y=+1 vs y=-1
    up = p[:, 2]
    dn = p[:, 0]
    bin_mask = (y != 0) & ((up + dn) > 0)
    auc = float("nan")
    if bin_mask.sum() >= 30:
        score_up = (up[bin_mask] + 1e-9) / (up[bin_mask] + dn[bin_mask] + 2e-9)
        y_bin = (y[bin_mask] > 0).astype(int)
        auc = _auc(y_bin, score_up)
    counts = {str(c): int((y == c).sum()) for c in (-1, 0, 1)}
    return {
        "n": int(mask.sum()),
        "acc_3class": round(acc, 4),
        "balanced_acc": round(bal_acc, 4),
        "directional_acc": None if np.isnan(dir_acc) else round(dir_acc, 4),
        "coverage": round(coverage, 4),
        "flat_recall": None if np.isnan(flat_recall) else round(flat_recall, 4),
        "auc_up_down": None if np.isnan(auc) else round(auc, 4),
        "label_counts": counts,
    }


def pred_ok(probs: np.ndarray) -> np.ndarray:
    return np.isfinite(probs).all(axis=1)


def _auc(y: np.ndarray, score: np.ndarray) -> float:
    order = np.argsort(score)
    ranks = np.empty(len(score), dtype="float64")
    ranks[order] = np.arange(1, len(score) + 1)
    n_pos = int((y == 1).sum())
    n_neg = int((y == 0).sum())
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    return float((ranks[y == 1].sum() - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def trading_metrics(
    df: pd.DataFrame,
    probs: np.ndarray,
    params: dict[str, Any],
    windows: dict[str, tuple[str, str]],
    pred_mask: np.ndarray,
) -> dict[str, Any]:
    scores = np.where(pred_mask, probs[:, 2] - probs[:, 0], np.nan)
    prob_min = float(params.get("prob_min", 0.0) or 0.0)
    if prob_min > 0:
        mx = np.full(len(probs), np.nan)
        if pred_mask.any():
            mx[pred_mask] = np.nanmax(probs[pred_mask], axis=1)
        low_conf = pred_mask & (mx < prob_min)
        scores = np.where(low_conf, 0.0, scores)
    targets = MF.targets_from_scores(scores, params)
    spec = FuturesSpec.from_config(load_config())
    res = run_backtest(df, targets, spec, name="tune")
    out: dict[str, Any] = {"targets": targets}
    for name, (start, end) in windows.items():
        m = equity_metrics(res, start=start, end=end)
        out[name] = {
            "ann": round(float(m.get("ann", 0.0)), 4),
            "ret": round(float(m.get("ret", 0.0)), 4),
            "mdd": round(float(m.get("mdd", 0.0)), 4),
            "sharpe": round(float(m.get("sharpe", 0.0)), 4),
            "calmar": round(float(m.get("calmar", 0.0)), 4),
            "trades": int(m.get("trades", 0)),
            "win_rate": round(float(m.get("win_rate", 0.0)), 4),
            "profit_factor": round(float(m.get("profit_factor", 0.0)), 4),
        }
    return out


def eval_config(
    model: Any,
    df: pd.DataFrame,
    X: np.ndarray,
    y: np.ndarray,
    params: dict[str, Any],
    label_name: str,
) -> dict[str, Any]:
    t0 = time.time()
    probs, pred_mask, n_chunks = run_walk_forward(model, df, X, y, params)
    dates = df["date"].astype(str).to_numpy()
    labels = y
    val_m = classification_metrics(probs, labels, dates, TUNE_START, TUNE_END)
    oos_m = classification_metrics(probs, labels, dates, OOS_START, "2099-12-31")
    trading = trading_metrics(
        df, probs, params,
        {"val": (TUNE_START, TUNE_END), "oos": (OOS_START, "2099-12-31")},
        pred_mask,
    )
    elapsed = round(time.time() - t0, 1)
    # 交易信号命中率（target≠0 的交易日，其 10 日远期标签方向与持仓方向一致的比例）
    scores = np.where(pred_mask, probs[:, 2] - probs[:, 0], np.nan)
    prob_min = float(params.get("prob_min", 0.0) or 0.0)
    if prob_min > 0:
        mx = np.full(len(probs), np.nan)
        if pred_mask.any():
            mx[pred_mask] = np.nanmax(probs[pred_mask], axis=1)
        scores = np.where(pred_mask & (mx < prob_min), 0.0, scores)
    targets = MF.targets_from_scores(scores, params)
    val_m.update(signal_hit_metrics(targets, labels, dates, TUNE_START, TUNE_END))
    oos_m.update(signal_hit_metrics(targets, labels, dates, OOS_START, "2099-12-31"))
    return {
        "label_config": label_name,
        "params": {k: (list(v) if isinstance(v, (list, tuple)) else v)
                   for k, v in params.items() if k not in ("use_cache",)},
        "val": {**val_m, "trading": trading["val"]},
        "oos": {**oos_m, "trading": trading["oos"]},
        "n_chunks": n_chunks,
        "elapsed_sec": elapsed,
    }


def stage_label_cross(
    cfg: dict[str, Any],
    df: pd.DataFrame,
    feats: pd.DataFrame,
    models: list[str],
    label_json: str | Path,
    top_n: int = 6,
) -> dict[str, Any]:
    """用多个模型交叉验证 label 配置（仍只用 IS 选择，避免单一模型过拟合）。"""
    lj = json.loads(Path(label_json).read_text(encoding="utf-8"))
    candidates: list[dict[str, Any]] = []
    seen = set()
    for rec in lj.get("top10", []):
        p = rec["params"]
        key = (p["horizon"], p["threshold"], tuple(p.get("feature_subset") or []), p["train_window"])
        if key in seen:
            continue
        seen.add(key)
        candidates.append(p)
    candidates = candidates[: max(1, int(top_n))]
    out: dict[str, Any] = {"stage": "label_cross", "models": models, "candidates": []}
    for params_label in candidates:
        rows = []
        for key in models:
            params = effective_params(cfg, key)
            for k in ("horizon", "threshold", "train_window", "feature_subset"):
                params[k] = params_label[k]
            cols = subset_columns(feats, params.get("feature_subset"))
            X = feats[cols].to_numpy(dtype="float64")
            y = MF.build_labels(df, int(params["horizon"]), float(params["threshold"])).to_numpy(dtype="float64")
            model = MODEL_CLASSES[key](params=params)
            rec = eval_config(model, df, X, y, params, "candidate")
            rows.append({"model": key, "val": rec["val"], "oos": rec["oos"], "elapsed_sec": rec["elapsed_sec"]})
            print(f"[label_cross] {key} h{params['horizon']} th{params['threshold']} "
                  f"tw{params['train_window']} -> val dir={rec['val'].get('directional_acc')} "
                  f"acc={rec['val'].get('acc_3class')} | oos dir={rec['oos'].get('directional_acc')}")
        dir_vals = [r["val"].get("directional_acc") for r in rows
                    if r["val"].get("directional_acc") is not None]
        acc_vals = [r["val"].get("acc_3class") for r in rows if r["val"].get("acc_3class") is not None]
        sh_vals = [(r["val"].get("trading") or {}).get("sharpe") or 0.0 for r in rows]
        avg_dir = float(np.mean(dir_vals)) if dir_vals else 0.0
        avg_acc = float(np.mean(acc_vals)) if acc_vals else 0.0
        avg_sh = float(np.mean(sh_vals)) if sh_vals else 0.0
        summary = {
            "horizon": int(params_label["horizon"]),
            "threshold": float(params_label["threshold"]),
            "train_window": int(params_label["train_window"]),
            "feature_subset": params_label.get("feature_subset"),
            "avg_val_directional_acc": round(avg_dir, 4),
            "avg_val_acc_3class": round(avg_acc, 4),
            "avg_val_sharpe": round(avg_sh, 4),
            "cross_score": round(
                0.60 * (avg_acc - 0.35) * 5
                + 0.30 * (avg_dir - 0.5) * 10
                + 0.10 * avg_sh,
                4,
            ),
            "models": rows,
        }
        out["candidates"].append(summary)
        print(f"[label_cross] candidate h{summary['horizon']} th{summary['threshold']} "
              f"tw{summary['train_window']} -> cross_score={summary['cross_score']}")
    out["candidates"].sort(key=lambda r: r["cross_score"], reverse=True)
    out["best"] = out["candidates"][0] if out["candidates"] else None
    return out


def signal_hit_metrics(
    targets: np.ndarray, labels: np.ndarray, dates: np.ndarray, start: str, end: str
) -> dict[str, Any]:
    """交易信号命中率：target≠0 的交易日，其 10 日远期标签方向与持仓方向一致的比例。"""
    window = (dates >= start) & (dates <= end)
    if window.sum() == 0:
        return {"signal_hit_rate": None, "signal_coverage": 0.0, "signal_days": 0}
    t = targets[window]
    y = labels[window]
    active = (t != 0) & np.isfinite(y)
    coverage = float(active.mean())
    if active.sum() < 5:
        return {"signal_hit_rate": None, "signal_coverage": round(coverage, 4), "signal_days": int(active.sum())}
    hit = float((np.sign(t[active]) == np.sign(y[active])).mean())
    return {
        "signal_hit_rate": round(hit, 4),
        "signal_coverage": round(coverage, 4),
        "signal_days": int(active.sum()),
    }


# ======================================================================
# 选择标准
# ======================================================================
def select_score(rec: dict[str, Any]) -> float:
    """IS 内选择分数：方向命中率为主，兼顾三分类平衡准确率、覆盖度与交易夏普。"""
    v = rec["val"]
    dir_acc = v.get("directional_acc")
    bal = v.get("balanced_acc")
    cov = v.get("coverage") or 0.0
    sharpe = (v.get("trading") or {}).get("sharpe") or 0.0
    trades = (v.get("trading") or {}).get("trades") or 0
    if dir_acc is None or bal is None:
        return -9.0
    if cov < 0.15 or trades < 8:
        return -9.0
    return float(0.55 * (dir_acc - 0.5) * 10 + 0.25 * (bal - 0.33) * 5 + 0.20 * sharpe)


# ======================================================================
# 阶段实现
# ======================================================================
def stage_baseline(cfg: dict[str, Any], df: pd.DataFrame, feats: pd.DataFrame) -> dict[str, Any]:
    records = {}
    X_all = feats[MF.feature_columns(feats)].to_numpy(dtype="float64")
    for key in MODEL_CLASSES:
        params = effective_params(cfg, key)
        cols = subset_columns(feats, params.get("feature_subset"))
        X = feats[cols].to_numpy(dtype="float64")
        y = MF.build_labels(df, int(params["horizon"]), float(params["threshold"])).to_numpy(dtype="float64")
        model = MODEL_CLASSES[key](params=params)
        rec = eval_config(model, df, X, y, params, f"h{params['horizon']}_th{params['threshold']}")
        records[key] = rec
        print(f"[baseline] {key}: val acc={rec['val'].get('acc_3class')} dir={rec['val'].get('directional_acc')} "
              f"bal={rec['val'].get('balanced_acc')} | oos acc={rec['oos'].get('acc_3class')} "
              f"dir={rec['oos'].get('directional_acc')} sharpe={rec['oos'].get('trading',{}).get('sharpe')} "
              f"({rec['elapsed_sec']}s)")
    best = max(records.items(), key=lambda kv: select_score(kv[1]))[0] if records else None
    return {"stage": "baseline", "records": records, "best_model_by_val": best}


def stage_label(
    cfg: dict[str, Any],
    df: pd.DataFrame,
    feats: pd.DataFrame,
    representative: str = "ml_gbdt",
) -> dict[str, Any]:
    params0 = effective_params(cfg, representative)
    grid = []
    for horizon in (3, 5, 10):
        for threshold in (0.003, 0.004, 0.006, 0.008):
            for subset_name in ("momentum12", "trend16", "core8", "meanrev8", "all45"):
                for train_window in (250, 500):
                    param = dict(params0)
                    param.update({"horizon": horizon, "threshold": threshold,
                                  "train_window": train_window,
                                  "feature_subset": FEATURE_SUBSETS[subset_name]})
                    grid.append((subset_name, param))
    records: list[dict[str, Any]] = []
    seen = set()
    for subset_name, params in grid:
        cols = subset_columns(feats, params.get("feature_subset"))
        key = (params["horizon"], params["threshold"], subset_name, params["train_window"], tuple(cols))
        if key in seen:
            continue
        seen.add(key)
        X = feats[cols].to_numpy(dtype="float64")
        y = MF.build_labels(df, int(params["horizon"]), float(params["threshold"])).to_numpy(dtype="float64")
        model = MODEL_CLASSES[representative](params=params)
        rec = eval_config(model, df, X, y, params,
                          f"h{params['horizon']}_th{params['threshold']}_{subset_name}_tw{params['train_window']}")
        rec["subset"] = subset_name
        records.append(rec)
        print(f"[label] {rec['label_config']:<44} val acc={rec['val'].get('acc_3class')} "
              f"dir={rec['val'].get('directional_acc')} bal={rec['val'].get('balanced_acc')} "
              f"sh={rec['val'].get('trading',{}).get('sharpe')} | score={select_score(rec):.3f}")
    records.sort(key=select_score, reverse=True)
    return {"stage": "label", "representative": representative,
            "best": records[0] if records else None,
            "top10": records[:10], "all_count": len(records)}


def stage_model_grid(
    cfg: dict[str, Any],
    df: pd.DataFrame,
    feats: pd.DataFrame,
    models: list[str],
    label_config: dict[str, Any],
) -> dict[str, Any]:
    base_params = dict(label_config)
    out: dict[str, Any] = {"stage": "model_grid", "label_config": label_config, "models": {}}
    grids: dict[str, list[dict[str, Any]]] = {
        "ml_svm": [
            {"C": c, "gamma": g, "temperature": t, "class_weight": cw}
            for c in (0.5, 1.0) for g in ("scale", 0.01)
            for t in (1.0, 2.0) for cw in (None, "balanced")
        ],
        "ml_gbdt": [
            {"max_depth": d, "n_estimators": n, "learning_rate": lr, "min_child_weight": mcw}
            for d in (2, 3) for n in (150, 200) for lr in (0.03, 0.06) for mcw in (10.0, 20.0)
        ],
        "ml_rf": [
            {"max_depth": d, "min_samples_leaf": msl, "max_features": mf}
            for d in (3, 4) for msl in (50, 80, 120) for mf in ("sqrt", 0.3)
        ],
        # 12 组：window/hidden/dropout/lr 的代表性组合（hidden≤32、epochs≤25 为模型内上限）
        "ml_lstm": [
            {"window": w, "hidden": h, "dropout": dr, "lr": lr, "epochs": 20}
            for w, h, dr, lr in [
                (10, 16, 0.1, 1e-3), (10, 16, 0.3, 1e-3),
                (10, 32, 0.2, 1e-3), (10, 32, 0.3, 5e-4),
                (20, 16, 0.1, 1e-3), (20, 16, 0.3, 5e-4),
                (20, 32, 0.1, 1e-3), (20, 32, 0.3, 1e-3),
                (20, 32, 0.2, 5e-4), (20, 32, 0.2, 2e-3),
                (15, 24, 0.2, 1e-3), (25, 32, 0.2, 1e-3),
            ]
        ],
    }
    for key in models:
        if key not in grids:
            continue
        params0 = effective_params(cfg, key)
        params0.update({k: base_params[k] for k in
                        ("horizon", "threshold", "train_window", "feature_subset", "train_min")})
        cols = subset_columns(feats, params0.get("feature_subset"))
        X = feats[cols].to_numpy(dtype="float64")
        y = MF.build_labels(df, int(params0["horizon"]), float(params0["threshold"])).to_numpy(dtype="float64")
        records = []
        for override in grids[key]:
            params = {**params0, **override}
            model = MODEL_CLASSES[key](params=params)
            rec = eval_config(model, df, X, y, params, rec_short(override))
            rec["override"] = override
            records.append(rec)
            print(f"[grid:{key}] {override} -> val dir={rec['val'].get('directional_acc')} "
                  f"acc={rec['val'].get('acc_3class')} sh={rec['val'].get('trading',{}).get('sharpe')} "
                  f"score={select_score(rec):.3f} ({rec['elapsed_sec']}s)")
        records.sort(key=select_score, reverse=True)
        out["models"][key] = {
            "base_params": params0,
            "best": records[0] if records else None,
            "top5": records[:5],
            "all_count": len(records),
        }
        if records:
            b = records[0]
            print(f"[grid:{key}] BEST {b['override']} val dir={b['val'].get('directional_acc')} "
                  f"oos dir={b['oos'].get('directional_acc')} oos sharpe={b['oos'].get('trading',{}).get('sharpe')}")
    return out


def stage_thresholds(
    cfg: dict[str, Any],
    df: pd.DataFrame,
    feats: pd.DataFrame,
    models: list[str],
    best_params: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    out: dict[str, Any] = {"stage": "thresholds", "models": {}}
    for key in models:
        if key not in best_params:
            continue
        params0 = {**effective_params(cfg, key), **best_params[key]}
        cols = subset_columns(feats, params0.get("feature_subset"))
        X = feats[cols].to_numpy(dtype="float64")
        y = MF.build_labels(df, int(params0["horizon"]), float(params0["threshold"])).to_numpy(dtype="float64")
        model = MODEL_CLASSES[key](params=params0)
        probs, pred_mask, _ = run_walk_forward(model, df, X, y, params0)
        dates = df["date"].astype(str).to_numpy()
        records = []
        for enter in (0.12, 0.18, 0.25, 0.32):
            for exit_ in (0.03, 0.06, 0.10):
                for min_hold in (3, 5, 8):
                    for prob_min in (0.0, 0.36, 0.42):
                        params = {**params0, "enter_score": enter, "exit_score": exit_,
                                  "min_hold": min_hold, "prob_min": prob_min}
                        trading = trading_metrics(
                            df, probs, params,
                            {"val": (TUNE_START, TUNE_END), "oos": (OOS_START, "2099-12-31")},
                            pred_mask,
                        )
                        targets = trading.pop("targets")
                        v = trading["val"]
                        o = trading["oos"]
                        if v["trades"] < 8:
                            continue
                        v_hit = signal_hit_metrics(targets, y, dates, TUNE_START, TUNE_END)
                        o_hit = signal_hit_metrics(targets, y, dates, OOS_START, "2099-12-31")
                        # 以「交易信号命中率」为主目标（符合提升准确率），兼顾覆盖度与 IS 夏普
                        hit = v_hit["signal_hit_rate"]
                        if hit is None:
                            continue
                        cov = v_hit["signal_coverage"] or 0.0
                        score = (
                            0.70 * (hit - 0.5) * 10
                            + 0.20 * min(cov, 0.35)
                            + 0.10 * max(min(v["sharpe"], 1.5), -1.5)
                        )
                        records.append({
                            "params": {"enter_score": enter, "exit_score": exit_,
                                       "min_hold": min_hold, "prob_min": prob_min},
                            "val": {**v, **v_hit}, "oos": {**o, **o_hit},
                            "score": round(score, 4),
                        })
        records.sort(key=lambda r: r["score"], reverse=True)
        out["models"][key] = {"base_params": params0, "best": records[0] if records else None,
                              "top5": records[:5], "all_count": len(records)}
        if records:
            b = records[0]
            print(f"[threshold:{key}] BEST {b['params']} val sh={b['val']['sharpe']} "
                  f"oos sh={b['oos']['sharpe']} oos ann={b['oos']['ann']} trades={b['oos']['trades']}")
    return out


def stage_eval_params(
    cfg: dict[str, Any],
    df: pd.DataFrame,
    feats: pd.DataFrame,
    params_json: str | Path,
) -> dict[str, Any]:
    """按给定参数 JSON 评估模型（用于 before/after 对比；给定参数不参与选择）。"""
    raw = json.loads(Path(params_json).read_text(encoding="utf-8"))
    table: dict[str, Any] = raw.get("models") if isinstance(raw.get("models"), dict) else raw
    records: dict[str, Any] = {}
    for key in MODEL_CLASSES:
        if key not in table:
            continue
        params = {**effective_params(cfg, key), **dict(table[key])}
        cols = subset_columns(feats, params.get("feature_subset"))
        X = feats[cols].to_numpy(dtype="float64")
        y = MF.build_labels(df, int(params["horizon"]), float(params["threshold"])).to_numpy(dtype="float64")
        model = MODEL_CLASSES[key](params=params)
        rec = eval_config(model, df, X, y, params, f"h{params['horizon']}_tw{params.get('train_window')}")
        rec["params"] = dict(params)
        records[key] = rec
        print(f"[eval] {key}: val dir={rec['val'].get('directional_acc')} "
              f"acc={rec['val'].get('acc_3class')} | oos dir={rec['oos'].get('directional_acc')} "
              f"acc={rec['oos'].get('acc_3class')} sharpe={rec['oos'].get('trading',{}).get('sharpe')}")
    return {"stage": "eval_params", "records": records}


def rec_short(override: dict[str, Any]) -> str:
    return "_".join(f"{k}={v}" for k, v in override.items())


# ======================================================================
# CLI
# ======================================================================
def main() -> int:
    ap = argparse.ArgumentParser(description="ML 模型准确率与参数搜索")
    ap.add_argument("--stage", required=True,
                    choices=["baseline", "label", "label_cross", "model_grid", "thresholds", "eval_params"])
    ap.add_argument("--models", default="ml_svm,ml_gbdt,ml_rf,ml_lstm")
    ap.add_argument("--out", default=None)
    ap.add_argument("--label-json", default=None, help="label 阶段输出，供 label_cross/model_grid 复用")
    ap.add_argument("--best-json", default=None, help="model_grid 输出，供 thresholds 复用")
    ap.add_argument("--params-json", default=None, help="eval_params 阶段：逐模型参数 JSON")
    ap.add_argument("--top-n", type=int, default=6, help="label_cross 候选数量")
    args = ap.parse_args()
    models = [m.strip() for m in args.models.split(",") if m.strip()]

    cfg, df, cross = load_data()
    feats = build_feature_matrix(df, cross)
    print(f"数据 {df['date'].iloc[0]} ~ {df['date'].iloc[-1]} 行数 {len(df)}，特征 {feats.shape[1]}")

    if args.stage == "baseline":
        result = stage_baseline(cfg, df, feats)
    elif args.stage == "label":
        result = stage_label(cfg, df, feats, representative=models[0] if models else "ml_gbdt")
        result["representative"] = models[0] if models else "ml_gbdt"
    elif args.stage == "label_cross":
        if not args.label_json:
            raise SystemExit("label_cross 需要 --label-json")
        result = stage_label_cross(cfg, df, feats, models, args.label_json, top_n=args.top_n)
    elif args.stage == "eval_params":
        if not args.params_json:
            raise SystemExit("eval_params 需要 --params-json")
        result = stage_eval_params(cfg, df, feats, args.params_json)
    elif args.stage == "model_grid":
        if not args.label_json:
            raise SystemExit("model_grid 需要 --label-json")
        lj = json.loads(Path(args.label_json).read_text(encoding="utf-8"))
        label_config = dict(lj["best"]["params"])
        result = stage_model_grid(cfg, df, feats, models, label_config)
    else:
        if not args.best_json:
            raise SystemExit("thresholds 需要 --best-json")
        bj = json.loads(Path(args.best_json).read_text(encoding="utf-8"))
        best_params = {k: {**v["base_params"], **v["best"]["override"]}
                       for k, v in bj.get("models", {}).items() if v.get("best")}
        result = stage_thresholds(cfg, df, feats, models, best_params)

    out_path = Path(args.out) if args.out else ROOT / f"output/tuning/tune_{args.stage}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"\n结果写入 {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
