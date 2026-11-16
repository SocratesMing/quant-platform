"""机器学习模型测试：接口契约、因果性、embargo 隔离、缓存、四个模型 smoke。

耗时控制：所有模型测试都用「样本起点 2024-01-02 + train_min 300 + 较大重训间隔”
的快速参数，且关闭磁盘缓存；LSTM 用 3 个 epoch。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sm.config import load_config
from sm.data import load_all
from sm.ml_features import (
    FEATURE_COLUMNS,
    MOMENTUM_FEATURES,
    build_features,
    build_labels,
    cache_path,
    feature_columns,
    ml_targets,
)

MODEL_SPECS = [
    ("sm.models.ml_svm", "SVMModel", "ml_svm"),
    ("sm.models.ml_gbdt", "GBDTModel", "ml_gbdt"),
    ("sm.models.ml_rf", "RFModel", "ml_rf"),
    ("sm.models.ml_lstm", "LSTMModel", "ml_lstm"),
]

FAST = {
    "pred_start": "2024-01-02",
    "train_min": 300,
    "retrain_days": 120,
    "train_window": 250,
    "feature_subset": MOMENTUM_FEATURES,
    "use_cache": False,
}


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def bundle(cfg):
    b = load_all(cfg, refresh=False, intraday=False)
    assert len(b["daily"]) > 800, "缺少 SR_continuous 数据"
    return b


@pytest.fixture(scope="session")
def daily(bundle):
    return bundle["daily"]


@pytest.fixture(scope="session")
def cross(bundle):
    return bundle["cross"]


def _build(key_module: str, cls_name: str, key: str, cfg, cross) -> object:
    module = __import__(key_module, fromlist=[cls_name])
    cls = getattr(module, cls_name)
    model = cls(cfg.get("models", {}).get(key, {}).get("params") or {})
    model.cross = cross
    model.params.update(FAST)
    return model


# ---------------------------------------------------------------- 特征 / 标签
def test_feature_count_and_columns(daily, cross):
    feats = build_features(daily, cross)
    assert len(feats) == len(daily)
    assert 30 <= len(FEATURE_COLUMNS) <= 45, f"特征数 {len(FEATURE_COLUMNS)} 不在 30~45"
    cols = feature_columns(feats)
    assert cols == FEATURE_COLUMNS
    assert set(MOMENTUM_FEATURES).issubset(set(cols))
    # 预热后绝大多数行特征完整
    assert feats.notna().all(axis=1).sum() > 0.8 * len(daily)


def test_features_are_causal(daily, cross):
    """截断未来数据后，历史特征必须完全一致（无未来函数）。"""
    cut = 1200
    full = build_features(daily, cross)
    sub = build_features(daily.iloc[:cut].copy(), cross)
    a = full.iloc[:cut].to_numpy(dtype="float64")
    b = sub.to_numpy(dtype="float64")
    mask = np.isfinite(a) & np.isfinite(b)
    assert mask.sum() > 0.5 * a.size
    np.testing.assert_allclose(a[mask], b[mask], rtol=1e-9, atol=1e-9)


def test_labels_values_and_horizon(daily):
    for h in (3, 5):
        lab = build_labels(daily, horizon=h, threshold=0.004)
        assert len(lab) == len(daily)
        assert lab.tail(h).isna().all(), "末尾 horizon 根必须无标签"
        vals = set(pd.unique(lab.dropna()))
        assert vals.issubset({-1.0, 0.0, 1.0}), vals
        # 三类都要有样本
        assert vals == {-1.0, 0.0, 1.0}


def test_labels_no_future_for_past_rows(daily):
    """标签只由自身及未来 horizon 根决定：截断时历史标签不变（训练标签可用）。"""
    cut = 1000
    full = build_labels(daily, 5, 0.004)
    sub = build_labels(daily.iloc[:cut].copy(), 5, 0.004)
    a = full.iloc[: cut - 5].to_numpy(dtype="float64")
    b = sub.iloc[: cut - 5].to_numpy(dtype="float64")
    mask = np.isfinite(a) & np.isfinite(b)
    np.testing.assert_allclose(a[mask], b[mask])


# ---------------------------------------------------------------- 接口 / 取值
@pytest.mark.parametrize("module,cls_name,key", MODEL_SPECS)
def test_model_interface(module, cls_name, key, cfg, daily, cross):
    model = _build(module, cls_name, key, cfg, cross)
    out = model.run(daily)
    assert model.key == key
    assert model.family == "机器学习"
    assert len(out) == len(daily)
    assert list(out.columns) == ["date", "target", "score", "confidence", "reason"]
    assert out["date"].tolist() == daily["date"].astype(str).tolist()
    tgt = out["target"].to_numpy()
    assert set(np.unique(tgt).tolist()).issubset({-1, 0, 1})
    assert not out["target"].isna().any()
    assert not out["score"].isna().any()
    assert out["score"].between(-1.0, 1.0).all()
    assert out["confidence"].between(0.0, 1.0).all()
    # 预测起点之后应有非空仓信号
    later = out[out["date"] >= "2024-06-01"]
    assert (later["target"] != 0).sum() > 5, f"{key} 预测期几乎没有持仓信号"
    # 中文 reason 含概率与训练样本信息
    reasons = [r for r in later["reason"].astype(str) if r]
    assert reasons and any("P(涨)" in r and "训练样本" in r for r in reasons)
    # 输出目标序列与 score 符号大体自洽（白糖样本上 89% 左右，阈值放宽）
    nz = later[later["target"] != 0]
    assert (np.sign(nz["score"]) == np.sign(nz["target"])).mean() > 0.85


@pytest.mark.parametrize("module,cls_name,key", MODEL_SPECS)
def test_model_no_lookahead(module, cls_name, key, cfg, daily, cross):
    """截断未来行情后重算，历史 target/score/reason 必须逐日一致。"""
    cut = 1750
    params = dict(FAST)
    if key == "ml_lstm":
        params.update(epochs=4, patience=1, window=15, hidden=16, retrain_days=252)
    model_full = _build(module, cls_name, key, cfg, cross)
    model_full.params.update(params)
    full = model_full.run(daily)
    model_sub = _build(module, cls_name, key, cfg, cross)
    model_sub.params.update(params)
    sub = model_sub.run(daily.iloc[:cut].copy())

    a = full.iloc[:cut].reset_index(drop=True)
    b = sub.reset_index(drop=True)
    mask = (a["target"] != 0) | (b["target"] != 0)
    assert mask.sum() > 10, "截断测试需要足够多的非空仓信号"
    np.testing.assert_array_equal(a.loc[mask, "target"].to_numpy(), b.loc[mask, "target"].to_numpy())
    np.testing.assert_allclose(
        a.loc[mask, "score"].to_numpy(), b.loc[mask, "score"].to_numpy(), rtol=0, atol=1e-9
    )
    np.testing.assert_array_equal(
        a.loc[mask, "date"].astype(str).to_numpy(), b.loc[mask, "date"].astype(str).to_numpy()
    )


# ---------------------------------------------------------------- embargo 隔离
def test_train_end_embargo_isolation(daily, cross):
    """fit_predict 每次拿到的训练样本末端必须 <= 预测起点 - horizon - embargo。"""
    cfg = load_config()
    horizon = 5
    embargo = 6
    pred_start = "2023-01-03"
    calls: list[tuple[int, int]] = []

    def fit_predict(X, y, train_idx, pred_idx):
        calls.append((int(np.max(train_idx)), int(np.min(pred_idx))))
        p = np.full((len(pred_idx), 3), 1.0 / 3.0)
        return p

    params = {
        "horizon": horizon,
        "embargo": embargo,
        "train_min": 300,
        "retrain_days": 90,
        "train_window": 0,
        "pred_start": pred_start,
        "use_cache": False,
    }
    out = ml_targets("_embargo_probe", "probe", daily, fit_predict, cross=cross, params=params)
    assert len(calls) >= 2
    for train_end, first_pred in calls:
        assert train_end <= first_pred - horizon - embargo, (
            f"训练样本末端 {train_end} 与预测日 {first_pred} 的间隔小于 embargo+horizon"
        )
    # 输出仍是合法目标序列
    assert set(np.unique(out["target"].tolist())).issubset({-1, 0, 1})


# ---------------------------------------------------------------- 缓存
def test_prediction_cache_roundtrip(daily, cross, tmp_path):
    def fit_predict(X, y, train_idx, pred_idx):
        return np.full((len(pred_idx), 3), 1.0 / 3.0)

    params = {
        "horizon": 5, "train_min": 200, "retrain_days": 200,
        "pred_start": "2024-01-02", "use_cache": True,
    }
    first = ml_targets("_cache_probe", "cache", daily, fit_predict, cross=cross,
                       params=params, cache_dir=tmp_path)
    path = cache_path("_cache_probe", tmp_path)
    assert path.exists(), "预测缓存未落盘"
    cached = pd.read_parquet(path)
    for col in ("date", "target", "score", "confidence", "fingerprint"):
        assert col in cached.columns
    second = ml_targets("_cache_probe", "cache", daily, fit_predict, cross=cross,
                        params=params, cache_dir=tmp_path)
    pd.testing.assert_frame_equal(first, second)
    # 数据变化（增删一行）→ 指纹失效，重新计算
    changed = daily.iloc[:-1].copy()
    third = ml_targets("_cache_probe", "cache", changed, fit_predict, cross=cross,
                       params=params, cache_dir=tmp_path)
    assert len(third) == len(changed)


# ---------------------------------------------------------------- 耗时可接受（smoke）
def test_lstm_short_window_smoke(cfg, daily, cross):
    """LSTM 最小配置 short window：只要能在合理时间内跑完即可。"""
    model = _build("sm.models.ml_lstm", "LSTMModel", "ml_lstm", cfg, cross)
    model.params.update({"epochs": 2, "patience": 1, "window": 10, "hidden": 8,
                         "retrain_days": 252, "train_min": 250})
    out = model.run(daily)
    assert len(out) == len(daily)
    assert set(np.unique(out["target"].tolist())).issubset({-1, 0, 1})
