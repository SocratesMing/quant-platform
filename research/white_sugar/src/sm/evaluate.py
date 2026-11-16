"""绩效评估：收益 / 回撤 / 夏普 / 胜率 / 盈亏比 / 年度与月度收益。"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from .backtest import BacktestResult, FuturesSpec

TRADING_DAYS = 252


def _slice(daily: pd.DataFrame, start: str | None = None, end: str | None = None) -> pd.DataFrame:
    out = daily
    if start:
        out = out[out["date"] >= start]
    if end:
        out = out[out["date"] <= end]
    return out.reset_index(drop=True)


def equity_metrics(
    result: BacktestResult,
    *,
    start: str | None = None,
    end: str | None = None,
    risk_free: float = 0.0,
) -> dict[str, Any]:
    """计算区间绩效指标。

    说明：权益曲线是「初始本金 + 累计已实现盈亏 + 浮动盈亏」的非复利曲线，
    收益率按区间首尾权益比计算；年化用几何年化。
    """
    daily = _slice(result.daily, start, end)
    if len(daily) < 5:
        return {"bars": int(len(daily)), "ret": 0.0, "ann": 0.0}
    eq = daily["equity"].to_numpy(float)
    cap = result.spec.capital

    # 区间起点权益：取区间前一根的权益，缺失则用本金/首根
    if start:
        prev = result.daily[result.daily["date"] < start]
        base = float(prev["equity"].iloc[-1]) if len(prev) else cap
    else:
        base = cap
    end_eq = float(eq[-1])
    ret = end_eq / base - 1.0 if base else 0.0
    n = len(daily)
    ann = (1.0 + ret) ** (TRADING_DAYS / n) - 1.0 if ret > -1.0 else -1.0

    r = pd.Series(eq).pct_change().dropna()
    vol = float(r.std(ddof=1) * np.sqrt(TRADING_DAYS)) if len(r) > 2 else 0.0
    rf_daily = risk_free / TRADING_DAYS
    excess = r - rf_daily
    sharpe = float(excess.mean() / r.std(ddof=1) * np.sqrt(TRADING_DAYS)) if len(r) > 2 and r.std(ddof=1) > 0 else 0.0
    downside = excess[excess < 0]
    sortino = (
        float(excess.mean() / downside.std(ddof=1) * np.sqrt(TRADING_DAYS))
        if len(downside) > 2 and downside.std(ddof=1) > 0
        else 0.0
    )

    peak = np.maximum.accumulate(eq)
    dd = eq / peak - 1.0
    mdd = float(dd.min()) if len(dd) else 0.0
    calmar = float(ann / abs(mdd)) if mdd < 0 else 0.0

    trades = _trades_in_window(result.trades, start, end)
    wins = trades[trades["pnl"] > 0] if len(trades) else trades
    losses = trades[trades["pnl"] < 0] if len(trades) else trades
    win_rate = float(len(wins) / len(trades)) if len(trades) else 0.0
    gross_win = float(wins["pnl"].sum()) if len(wins) else 0.0
    gross_loss = float(losses["pnl"].sum()) if len(losses) else 0.0
    profit_factor = gross_win / abs(gross_loss) if gross_loss < 0 else (float("inf") if gross_win > 0 else 0.0)

    exposure = float((daily["position"] != 0).mean())
    long_days = float((daily["position"] > 0).mean())
    short_days = float((daily["position"] < 0).mean())

    return {
        "bars": int(n),
        "start": str(daily["date"].iloc[0]),
        "end": str(daily["date"].iloc[-1]),
        "base_equity": round(base, 2),
        "end_equity": round(end_eq, 2),
        "ret": ret,
        "ann": ann,
        "vol": vol,
        "sharpe": sharpe,
        "sortino": sortino,
        "mdd": mdd,
        "calmar": calmar,
        "trades": int(len(trades)),
        "win_rate": win_rate,
        "profit_factor": (round(profit_factor, 4) if np.isfinite(profit_factor) else 999.0),
        "avg_win": round(float(wins["pnl"].mean()), 2) if len(wins) else 0.0,
        "avg_loss": round(float(losses["pnl"].mean()), 2) if len(losses) else 0.0,
        "avg_bars": round(float(trades["bars"].mean()), 1) if len(trades) else 0.0,
        "exposure": exposure,
        "long_ratio": long_days,
        "short_ratio": short_days,
        "fees": round(float(trades["fees"].sum()), 2) if len(trades) else 0.0,
    }


def _trades_in_window(trades: pd.DataFrame, start: str | None, end: str | None) -> pd.DataFrame:
    if trades is None or len(trades) == 0:
        return trades if trades is not None else pd.DataFrame()
    out = trades
    if start:
        out = out[out["exit_date"] >= start]
    if end:
        out = out[out["exit_date"] <= end]
    return out.reset_index(drop=True)


def yearly_returns(result: BacktestResult, start: str | None = None) -> pd.DataFrame:
    """按自然年统计收益（基于权益曲线首尾）。"""
    daily = _slice(result.daily, start, None)
    if len(daily) == 0:
        return pd.DataFrame(columns=["year", "ret", "mdd", "trades"])
    daily = daily.copy()
    daily["year"] = pd.to_datetime(daily["date"]).dt.year
    rows = []
    for year, g in daily.groupby("year"):
        base = float(g["equity"].iloc[0])
        prev = result.daily[result.daily["date"] < g["date"].iloc[0]]
        if len(prev):
            base = float(prev["equity"].iloc[-1])
        ret = float(g["equity"].iloc[-1]) / base - 1.0 if base else 0.0
        peak = np.maximum.accumulate(g["equity"].to_numpy(float))
        mdd = float((g["equity"].to_numpy(float) / peak - 1.0).min())
        trades = _trades_in_window(result.trades, g["date"].iloc[0], g["date"].iloc[-1])
        rows.append({"year": int(year), "ret": ret, "mdd": mdd, "trades": int(len(trades))})
    return pd.DataFrame(rows)


def monthly_returns(result: BacktestResult) -> pd.DataFrame:
    """月度收益透视表（行=年，列=月）。"""
    daily = result.daily.copy()
    if len(daily) == 0:
        return pd.DataFrame()
    daily["dt"] = pd.to_datetime(daily["date"])
    daily["year"] = daily["dt"].dt.year
    daily["month"] = daily["dt"].dt.month
    rows = []
    for (year, month), g in daily.groupby(["year", "month"]):
        base = float(g["equity"].iloc[0])
        prev = result.daily[daily["date"] < g["date"].iloc[0]]
        if len(prev):
            base = float(prev["equity"].iloc[-1])
        ret = float(g["equity"].iloc[-1]) / base - 1.0 if base else 0.0
        rows.append({"year": int(year), "month": int(month), "ret": ret})
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.pivot(index="year", columns="month", values="ret").reindex(columns=range(1, 13))


def summarize(
    results: dict[str, BacktestResult],
    spec: FuturesSpec,
    *,
    periods: dict[str, tuple[str | None, str | None]] | None = None,
) -> pd.DataFrame:
    """多模型绩效汇总表。

    periods: {"样本内": (start, end), "样本外": (start, end), "全样本": (start, None)}
    """
    periods = periods or {"全样本": (None, None)}
    rows = []
    for name, res in results.items():
        row: dict[str, Any] = {"model": name}
        for pname, (start, end) in periods.items():
            m = equity_metrics(res, start=start, end=end)
            for key in ["ret", "ann", "mdd", "sharpe", "calmar", "win_rate", "trades", "profit_factor", "exposure"]:
                row[f"{pname}_{key}"] = m.get(key)
        rows.append(row)
    return pd.DataFrame(rows)


def format_pct(x: float | None, nd: int = 1) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "—"
    return f"{x * 100:.{nd}f}%"


def format_num(x: float | None, nd: int = 2) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "—"
    return f"{x:.{nd}f}"


def metrics_row_cn(m: dict[str, Any]) -> dict[str, str]:
    """把指标 dict 格式化成一行的中文展示。"""
    return {
        "区间收益": format_pct(m.get("ret")),
        "年化收益": format_pct(m.get("ann")),
        "最大回撤": format_pct(m.get("mdd")),
        "夏普": format_num(m.get("sharpe")),
        "卡玛": format_num(m.get("calmar")),
        "胜率": format_pct(m.get("win_rate")),
        "交易次数": str(m.get("trades", 0)),
        "盈亏比": format_num(m.get("profit_factor")),
        "持仓占比": format_pct(m.get("exposure")),
    }
