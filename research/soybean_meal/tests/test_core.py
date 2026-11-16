"""核心框架单元测试：指标无未来函数、信号语义、回测记账、数据质量。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sm import data as D
from sm import indicators as I
from sm.backtest import FuturesSpec, run_backtest
from sm.config import load_config, project_path
from sm.continuous import load_continuous
from sm.signals import (
    Action,
    action_from_positions,
    position_from_score,
    validate_target_series,
)


# ---------------------------------------------------------------- 公共数据
@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def daily(cfg):
    df = load_continuous(project_path(cfg["data"]["continuous_csv"]))
    if len(df) == 0:
        df = D.load_daily_csv(project_path(cfg["data"]["daily_csv"]))
    assert len(df) > 300, "缺少行情数据，请先运行 scripts/refresh_data.py 或 build_continuous.py"
    return df


# ---------------------------------------------------------------- 信号语义
def test_action_mapping_all_combinations():
    expected = {
        (0, 0): Action.FLAT,
        (0, 1): Action.LONG,
        (0, -1): Action.SHORT,
        (1, 1): Action.HOLD,
        (1, 0): Action.FLAT,
        (1, -1): Action.SHORT,
        (-1, -1): Action.HOLD,
        (-1, 0): Action.FLAT,
        (-1, 1): Action.LONG,
    }
    for (cur, tgt), action in expected.items():
        assert action_from_positions(cur, tgt) == action, (cur, tgt)


def test_action_cn_labels():
    assert Action.FLAT.cn == "空仓信号"
    assert Action.LONG.cn == "做多信号"
    assert Action.SHORT.cn == "做空信号"
    assert Action.HOLD.cn == "持仓不动信号"


def test_position_from_score():
    assert position_from_score(0.5, 0.35) == 1
    assert position_from_score(-0.5, 0.35) == -1
    assert position_from_score(0.1, 0.35) == 0


def test_validate_target_series():
    validate_target_series(np.array([0, 1, -1, 0]), 4)
    with pytest.raises(ValueError):
        validate_target_series(np.array([0, 2]), 2)
    with pytest.raises(ValueError):
        validate_target_series(np.array([0, np.nan]), 2)
    with pytest.raises(ValueError):
        validate_target_series(np.array([0, 1]), 3)


# ---------------------------------------------------------------- 指标无未来函数
@pytest.mark.parametrize("cut", [260, 400, 800, 1500])
def test_indicators_no_lookahead(daily, cut):
    """截断后的历史指标必须与全量计算结果完全一致。"""
    full = daily
    sub = daily.iloc[:cut].copy()
    cols = {}
    for name, fn in {
        "atr": lambda d: I.atr(d.high, d.low, d.close, 14),
        "adx": lambda d: I.adx(d.high, d.low, d.close, 14)[0],
        "rsi": lambda d: I.rsi(d.close, 14),
        "ema": lambda d: I.ema(d.close, 20),
        "boll_mid": lambda d: I.boll(d.close, 20, 2.0)[0],
        "donchian_up": lambda d: I.donchian(d.high, d.low, 20)[0],
        "chand_long": lambda d: I.chandelier(d.high, d.low, d.close, 22, 3.0)[0],
    }.items():
        a = fn(full)[:cut]
        b = fn(sub)
        cols[name] = (a, b)
    for name, (a, b) in cols.items():
        mask = ~(np.isnan(a) & np.isnan(b))
        np.testing.assert_allclose(a[mask], b[mask], rtol=1e-9, atol=1e-9,
                                   err_msg=f"{name} 在未来数据变化后不一致（疑似未来函数）")


def test_indicators_ranges(daily):
    rsi = I.rsi(daily.close, 14)
    valid = rsi[~np.isnan(rsi)]
    assert ((valid >= 0) & (valid <= 100)).all()
    adx, pdi, mdi = I.adx(daily.high, daily.low, daily.close, 14)
    v = adx[~np.isnan(adx)]
    assert ((v >= 0) & (v <= 100)).all()
    assert ((pdi[~np.isnan(pdi)] >= 0) & (pdi[~np.isnan(pdi)] <= 100)).all()


# ---------------------------------------------------------------- 回测记账
def _synthetic(n=120):
    rng = np.random.default_rng(7)
    close = 3000 + np.cumsum(rng.normal(0, 8, n))
    close = np.maximum(close, 2000)
    open_ = close + rng.normal(0, 3, n)
    high = np.maximum(open_, close) + np.abs(rng.normal(0, 3, n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0, 3, n))
    dates = pd.bdate_range("2024-01-02", periods=n).strftime("%Y-%m-%d").tolist()
    return pd.DataFrame({"date": dates, "open": open_, "high": high, "low": low,
                         "close": close, "volume": 1e5, "hold": 1e6})


def test_backtest_flat_target_keeps_capital():
    df = _synthetic()
    spec = FuturesSpec(capital=50000.0, lots=1)
    res = run_backtest(df, np.zeros(len(df), dtype=int), spec)
    assert len(res.trades) == 0
    assert np.allclose(res.daily["equity"].to_numpy(), 50000.0)
    assert res.daily["position"].abs().sum() == 0


def test_backtest_long_trade_accounting():
    df = _synthetic(60)
    spec = FuturesSpec(capital=100000.0, lots=1, fee_rate_side=0.0, fee_fixed_side=0.0,
                       slippage_ticks=0.0, margin_rate=0.07)
    target = np.ones(len(df), dtype=int)
    res = run_backtest(df, target, spec)
    assert len(res.trades) == 1
    trade = res.trades.iloc[0]
    # T+1 开盘入场，最后一根收盘强制平仓
    assert trade["entry_date"] == df["date"].iloc[1]
    assert trade["exit_date"] == df["date"].iloc[-1]
    expected = (df["close"].iloc[-1] - df["open"].iloc[1]) * 10.0
    # 交易记录按分取整（报告口径），容差取 0.01
    assert trade["pnl"] == pytest.approx(expected, abs=0.01)
    assert res.daily["equity"].iloc[-1] == pytest.approx(100000.0 + expected, abs=0.01)


def test_backtest_fees_and_slippage():
    df = _synthetic(40)
    spec = FuturesSpec(capital=100000.0, lots=1, fee_rate_side=1e-6, slippage_ticks=0.5,
                       tick_size=1.0, margin_rate=0.07)
    res = run_backtest(df, np.ones(len(df), dtype=int), spec)
    trade = res.trades.iloc[0]
    assert trade["fees"] > 0
    assert trade["entry_price"] > df["open"].iloc[1]  # 买单滑点
    assert trade["exit_price"] < df["close"].iloc[-1]  # 卖单滑点
    assert trade["pnl"] < trade["gross_pnl"]


def test_backtest_target_delay():
    """target[t] 只能在 t+1 开盘执行：第 0 天不交易。"""
    df = _synthetic(30)
    target = np.zeros(len(df), dtype=int)
    target[5:10] = 1
    target[10:] = 0
    spec = FuturesSpec(capital=100000.0, margin_rate=0.07)
    res = run_backtest(df, target, spec)
    assert len(res.trades) == 1
    assert res.trades.iloc[0]["entry_date"] == df["date"].iloc[6]
    assert res.trades.iloc[0]["exit_date"] == df["date"].iloc[11]


def test_backtest_margin_reject():
    """资金远小于保证金时不允许开仓。"""
    df = _synthetic(30)
    spec = FuturesSpec(capital=1000.0, lots=1, margin_rate=0.07)
    res = run_backtest(df, np.ones(len(df), dtype=int), spec)
    assert len(res.trades) == 0
    assert res.skipped_entries >= 1


def test_backtest_fee_accounting_identity():
    """含手续费时：期末权益 == 初始本金 + Σ逐笔净盈亏（入场费不得重复扣除）。"""
    df = _synthetic(90)
    n = len(df)
    target = np.zeros(n, dtype=int)
    target[5:20] = 1
    target[30:50] = -1
    target[60:75] = 1
    spec = FuturesSpec(capital=100000.0, lots=1, fee_rate_side=1e-6, fee_fixed_side=0.0,
                       slippage_ticks=0.5, tick_size=1.0, margin_rate=0.07)
    res = run_backtest(df, target, spec)
    assert len(res.trades) == 3
    total_pnl = float(res.trades["pnl"].sum())
    # trades.pnl 按分取整，允许 ≤0.005×笔数 的舍入误差
    assert res.daily["equity"].iloc[-1] == pytest.approx(spec.capital + total_pnl, abs=0.05)
    assert res.daily["position"].iloc[-1] == 0, "期末强平后 position 应为 0"


# ---------------------------------------------------------------- 数据质量
def test_continuous_data_quality(daily):
    assert daily["date"].is_monotonic_increasing
    assert daily["date"].is_unique
    close = daily["close"].to_numpy(float)
    ret = np.diff(close) / close[:-1]
    assert np.nanmax(np.abs(ret)) <= 0.09, "后复权主连仍存在异常跳空"
    if "main_contract" in daily.columns:
        assert (daily["main_contract"].astype(str).str.len() > 0).all()
        assert daily["main_contract"].nunique() >= 10
    assert daily["volume"].notna().mean() > 0.95


def test_intraday_bar(daily):
    cfg = load_config()
    m5 = D.load_5m_cache(project_path(cfg["data"]["intraday_5m_csv"]))
    if len(m5) == 0:
        pytest.skip("无 5 分钟缓存")
    sessions = sorted(D.assign_session_date(m5, daily)["session_date"].unique())
    session = sessions[min(3, len(sessions) - 1)]  # 取一个有完整日盘的交易日
    bar = D.intraday_bar(m5, session, "14:45", daily)
    assert bar is not None
    assert bar["high"] >= bar["low"] > 0
    assert bar["volume"] > 0
    assert bar["date"] == session
    # 收盘价应等于 14:45 前最后一根 5 分钟收盘
    df5 = D.assign_session_date(m5, daily)
    cutoff = pd.Timestamp(f"{session} 14:45")
    bars = df5[(df5["session_date"] == session) & (df5["datetime"] <= cutoff)].sort_values("datetime")
    assert bar["close"] == pytest.approx(float(bars["close"].iloc[-1]))


# ---------------------------------------------------------------- ML 缓存指纹
def test_ml_cache_fingerprint_sensitive_to_price_values(daily, cfg):
    """同一行数/日期下，价格或成交量变化必须让 ML 缓存指纹失效（防止复权重算后误用旧预测）。"""
    from sm.ml_features import data_fingerprint

    params = cfg["models"]["ml_rf"]["params"]
    base = data_fingerprint(daily, params)
    changed_close = daily.copy()
    changed_close.loc[500, "close"] = float(changed_close.loc[500, "close"]) + 1.0
    assert data_fingerprint(changed_close, params) != base
    changed_vol = daily.copy()
    changed_vol.loc[500, "volume"] = float(changed_vol.loc[500, "volume"]) + 100.0
    assert data_fingerprint(changed_vol, params) != base
    # 参数变化也要失效
    assert data_fingerprint(daily, {**params, "enter_score": 0.99}) != base
