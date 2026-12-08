"""生猪反转策略测试：信号完整性、无未来函数、回测记账恒等式、仓单对齐。"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from lh.backtest import ContractSpec, run_backtest  # noqa: E402
from lh.receipts import align_receipts, build_receipt_features, load_receipts  # noqa: E402
from lh.reversal import ReversalParams, generate_reversal_signals, latest_snapshot  # noqa: E402


def make_frame(n: int = 900, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2021-01-04", periods=n).strftime("%Y-%m-%d")
    ret = rng.normal(0.0005, 0.02, n)
    close = 20000 * np.exp(np.cumsum(ret))
    open_ = close * (1 + rng.normal(0, 0.004, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.006, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.006, n)))
    volume = rng.integers(50_000, 200_000, n).astype(float)
    hold = rng.integers(80_000, 200_000, n).astype(float)
    return pd.DataFrame({"date": dates, "open": open_, "high": high, "low": low, "close": close,
                         "volume": volume, "hold": hold, "settle": close,
                         "main_contract": "LH", "roll": 0})


def make_receipts(dates) -> pd.DataFrame:
    d = pd.to_datetime(pd.Series(dates))
    rng = np.random.default_rng(3)
    receipt = 500 + np.cumsum(rng.normal(0, 8, len(d))).round(0)
    out = pd.DataFrame({"date": d.dt.strftime("%Y-%m-%d"), "receipt": receipt})
    out["receipt_chg_5"] = out["receipt"].diff(5)
    out["receipt_chg_20"] = out["receipt"].diff(20)
    out["receipt_pct_120"] = out["receipt"].rolling(60, min_periods=30).apply(
        lambda a: float((a <= a[-1]).mean()), raw=True
    )
    return out


def test_signal_length_and_values() -> None:
    df = make_frame()
    rec = make_receipts(df["date"])
    out = generate_reversal_signals(df, rec, ReversalParams())
    assert len(out) == len(df)
    assert set(np.unique(out["target"])) <= {-1, 0, 1}
    assert out["score"].between(-1.0, 1.0).all()
    assert out["target"].notna().all()


def test_no_lookahead_truncation() -> None:
    df = make_frame()
    rec = make_receipts(df["date"])
    p = ReversalParams(confirm_days=2, entry_threshold=0.3)
    full = generate_reversal_signals(df, rec, p)
    cut = 650
    sub = generate_reversal_signals(df.iloc[:cut].copy(), rec, p)
    np.testing.assert_array_equal(sub["target"].to_numpy(), full["target"].to_numpy()[:cut])
    np.testing.assert_allclose(sub["score"].to_numpy(), full["score"].to_numpy()[:cut], atol=1e-12)


def test_receipt_future_data_does_not_leak() -> None:
    df = make_frame()
    rec = make_receipts(df["date"])
    p = ReversalParams()
    before = generate_reversal_signals(df, rec, p)
    future = rec.copy()
    row = future.iloc[-1].copy()
    row["date"] = (pd.Timestamp(df["date"].iloc[-1]) + pd.Timedelta(days=3)).strftime("%Y-%m-%d")
    row["receipt"] = row["receipt"] + 9999
    after = generate_reversal_signals(df, pd.concat([future, pd.DataFrame([row])], ignore_index=True), p)
    # 只加入未来仓单数据，历史信号不应改变
    np.testing.assert_array_equal(before["target"].to_numpy(), after["target"].to_numpy())
    np.testing.assert_allclose(before["score"].to_numpy(), after["score"].to_numpy(), atol=1e-12)


def test_latest_signal_always_available() -> None:
    df = make_frame()
    rec = make_receipts(df["date"])
    snap = latest_snapshot(df, rec, ReversalParams())
    assert snap["target"] in (-1, 0, 1)
    assert snap["action"] in {"open_long", "open_short", "close", "hold_long", "hold_short", "flat"}
    assert snap["date"] == str(df["date"].iloc[-1])
    assert np.isfinite(snap["score"])


def test_backtest_no_cost_identity() -> None:
    df = make_frame(120)
    targets = np.ones(len(df), dtype=int)
    spec = ContractSpec(fee_rate_side=0.0, fee_min_side=0.0, slippage_ticks=0.0, margin_rate=0.0)
    res = run_backtest(df, targets, initial_capital=1_000_000, lots=1, spec=spec)
    expected = (float(df["close"].iloc[-1]) - float(df["open"].iloc[1])) * spec.multiplier
    assert abs((float(res.equity["equity"].iloc[-1]) - 1_000_000) - expected) < 1e-6
    assert res.metrics["trades"] == 1


def test_receipt_alignment_lag() -> None:
    dates = pd.bdate_range("2024-01-01", periods=10).strftime("%Y-%m-%d")
    rec = make_receipts(dates)
    aligned = align_receipts(dates, rec, lag_days=1)
    # T 日使用 T-1 日仓单：第一日无数据，第二日应等于第一日仓单
    assert pd.isna(aligned["receipt"].iloc[0])
    assert aligned["receipt"].iloc[1] == rec["receipt"].iloc[0]
    feats = build_receipt_features(rec)
    assert len(feats) == len(rec)
