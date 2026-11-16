"""综合信号（ensemble）单元测试：行情状态识别、加权投票、四类信号输出。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sm.ensemble import EnsembleModel, RegimeDetector
from sm.models.base import BaseModel
from sm.signals import Action


def _synthetic(n=320, seed=3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 3000 + np.cumsum(rng.normal(0, 12, n))
    close = np.maximum(close, 2000)
    open_ = close + rng.normal(0, 4, n)
    high = np.maximum(open_, close) + np.abs(rng.normal(0, 4, n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0, 4, n))
    dates = pd.bdate_range("2023-01-02", periods=n).strftime("%Y-%m-%d").tolist()
    return pd.DataFrame(
        {"date": dates, "open": open_, "high": high, "low": low, "close": close,
         "volume": np.full(n, 1e5), "hold": np.full(n, 1e6)}
    )


class AlwaysLong(BaseModel):
    key = "always_long"
    display_name = "恒多"
    family = "测试"

    def targets(self, df: pd.DataFrame) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "date": df["date"],
                "target": np.ones(len(df), dtype=int),
                "score": np.full(len(df), 0.9),
                "reason": "测试恒多",
            }
        )


class AlwaysShort(BaseModel):
    key = "always_short"
    display_name = "恒空"
    family = "测试"

    def targets(self, df: pd.DataFrame) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "date": df["date"],
                "target": -np.ones(len(df), dtype=int),
                "score": np.full(len(df), -0.9),
                "reason": "测试恒空",
            }
        )


class SwitchByPrice(BaseModel):
    """收盘价高于 3000 做多，否则做空，用于验证状态切换。"""

    key = "switch"
    display_name = "价格开关"
    family = "测试"

    def targets(self, df: pd.DataFrame) -> pd.DataFrame:
        tgt = np.where(df["close"].to_numpy(float) > 3000, 1, -1).astype(int)
        return pd.DataFrame(
            {"date": df["date"], "target": tgt, "score": tgt.astype(float), "reason": "价格开关"}
        )


def test_regime_detector_frame():
    df = _synthetic()
    det = RegimeDetector()
    frame = det.frame(df)
    assert len(frame) == len(df)
    assert set(frame["regime"].unique()).issubset({"trend", "range", "neutral"})
    assert frame["adx"].iloc[-1] == frame["adx"].iloc[-1]  # 非 NaN
    latest = det.latest(df)
    assert latest["label"] in {"趋势", "震荡", "过渡"}
    assert latest["regime"] in {"trend", "range", "neutral"}


def test_ensemble_weights_and_targets():
    df = _synthetic()
    models = {"always_long": AlwaysLong(), "always_short": AlwaysShort()}
    ens = EnsembleModel(
        models=models,
        trend_weights={"always_long": 1.0, "always_short": 0.0},
        range_weights={"always_long": 0.0, "always_short": 1.0},
        params={"enter_threshold": 0.3, "min_agree": 1, "adx_trend": 23.0},
    )
    out = ens.run(df)
    assert len(out) == len(df)
    assert set(out["target"].unique()).issubset({-1, 0, 1})
    assert {"regime", "agree"}.issubset(out.columns)
    # 行情状态为趋势时应做多（恒多模型权重 1），震荡时应做空
    trend_mask = out["regime"] == "trend"
    range_mask = out["regime"] == "range"
    if trend_mask.sum() > 5:
        assert (out.loc[trend_mask, "target"] == 1).mean() > 0.9
    if range_mask.sum() > 5:
        assert (out.loc[range_mask, "target"] == -1).mean() > 0.9


def test_ensemble_min_agree_blocks_signal():
    df = _synthetic()
    models = {"always_long": AlwaysLong(), "always_short": AlwaysShort()}
    ens = EnsembleModel(
        models=models,
        trend_weights={"always_long": 0.5, "always_short": 0.5},
        range_weights={"always_long": 0.5, "always_short": 0.5},
        params={"enter_threshold": 0.0, "min_agree": 2, "adx_trend": 23.0},
    )
    out = ens.run(df)
    # 两个模型方向相反，永远无法满足「至少 2 个同向」
    assert (out["target"] == 0).all()


def test_ensemble_latest_signal_and_actions():
    df = _synthetic()
    models = {"switch": SwitchByPrice(), "always_long": AlwaysLong()}
    ens = EnsembleModel(
        models=models,
        trend_weights={"switch": 0.5, "always_long": 0.5},
        range_weights={"switch": 0.5, "always_long": 0.5},
        params={"enter_threshold": 0.2, "min_agree": 1, "adx_trend": 23.0},
    )
    sig = ens.latest_signal(df, generated_at="2026-01-01T14:45:00+08:00", provisional=True)
    assert sig.model_key == "ensemble"
    assert sig.action in set(Action)
    assert "regime" in sig.extras
    assert len(sig.extras["components"]) == 2
    d = sig.to_dict()
    assert d["action_cn"] in {"空仓信号", "做多信号", "做空信号", "持仓不动信号"}
    assert d["provisional"] is True
