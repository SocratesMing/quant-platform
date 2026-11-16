"""中证1000 择时策略研究：数据装载、信号生成、平台引擎回测、指标输出。"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parent / "data"
BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.schemas.market import MarketKey, Period  # noqa: E402
from app.services.backtest.engine import BacktestConfig, DomesticEventEngine  # noqa: E402

START = "2021-10-28"
END = "2026-10-28"


def load_etf() -> pd.DataFrame:
    frame = pd.read_csv(DATA / "csi1000_etf_512100_qfq.csv", parse_dates=["date"])
    frame = frame[(frame["date"] >= START) & (frame["date"] <= END)].reset_index(drop=True)
    frame["time"] = frame["date"].dt.strftime("%Y-%m-%dT00:00")
    frame = frame[["time", "date", "open", "high", "low", "close", "volume", "amount"]]
    frame["open_interest"] = 0.0
    return frame


def load_index() -> pd.DataFrame:
    frame = pd.read_csv(DATA / "csi1000_index_000852.csv", parse_dates=["date"])
    frame = frame[(frame["date"] >= START) & (frame["date"] <= END)].reset_index(drop=True)
    frame["time"] = frame["date"].dt.strftime("%Y-%m-%dT00:00")
    frame = frame[["time", "date", "open", "high", "low", "close", "volume"]]
    frame["amount"] = 0.0
    frame["open_interest"] = 0.0
    return frame


def make_config(**overrides: Any) -> BacktestConfig:
    base = dict(
        market=MarketKey.A_SHARE,
        symbol="512100",
        period=Period.D1,
        initial_capital=1_000_000.0,
        commission_rate=0.0003,
        min_commission=5.0,
        slippage_bps=1.0,
        stamp_duty=0.0,  # ETF 免印花税
        position_pct=0.95,
        allow_short=False,
        lot_size=100,
        tick_size=0.001,
        t_plus_one=True,
        enforce_price_limit=False,
        periods_per_year=252,
        name="中证1000ETF择时",
        params={},
    )
    base.update(overrides)
    return BacktestConfig(**base)


def run_backtest(frame: pd.DataFrame, signals: pd.Series | list[float], config: BacktestConfig) -> dict[str, Any]:
    if not isinstance(signals, pd.Series):
        signals = pd.Series(list(signals), index=frame.index, dtype="float64")
    engine = DomesticEventEngine()
    result = engine.run(frame, signals, config)
    metrics = result.metrics.model_dump()
    curve = pd.DataFrame(
        [
            {
                "date": point.time[:10],
                "equity": point.equity,
                "benchmark": point.benchmark,
                "drawdown": point.drawdown,
                "position": point.position,
            }
            for point in result.equity_curve
        ]
    )
    return {"metrics": metrics, "trades": [t.model_dump() for t in result.trades], "curve": curve, "logs": result.logs}


def buy_and_hold(frame: pd.DataFrame, config: BacktestConfig | None = None) -> dict[str, Any]:
    signals = pd.Series(1.0, index=frame.index)
    return run_backtest(frame, signals, config or make_config())


def summary(metrics: dict[str, Any]) -> str:
    return (
        f"总收益 {metrics['total_return']:+.2%} | 年化 {metrics['annual_return']:+.2%} | "
        f"最大回撤 {metrics['max_drawdown']:.2%} | Sharpe {metrics['sharpe_ratio']:.2f} | "
        f"Calmar {metrics['calmar_ratio']:.2f} | 交易 {metrics['trade_count']} 笔 | "
        f"胜率 {metrics['win_rate']:.1%} | 换手 {metrics['turnover']:.1f}"
    )


if __name__ == "__main__":
    etf = load_etf()
    index = load_index()
    print(f"ETF {len(etf)} 根 {etf.date.iloc[0].date()} → {etf.date.iloc[-1].date()}")
    print(f"指数 {len(index)} 根 {index.date.iloc[0].date()} → {index.date.iloc[-1].date()}")
    print("ETF 买入持有：", summary(buy_and_hold(etf)["metrics"]))
    config = make_config(symbol="000852", lot_size=1, tick_size=0.01, initial_capital=10_000_000.0)
    print("指数买入持有：", summary(buy_and_hold(index, config)["metrics"]))
