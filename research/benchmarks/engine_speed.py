"""本机基准：平台现有两个引擎的回测速度（用于框架选型对照）。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))

from app.schemas.market import MarketKey, Period  # noqa: E402
from app.services.backtest.engine import (  # noqa: E402
    BacktestConfig,
    DomesticEventEngine,
    FastVectorEngine,
)


def load_daily() -> pd.DataFrame:
    bars = pd.read_parquet(BACKEND / "data/store/a_share/512100/1d.parquet")
    bars["time"] = bars["time"].astype(str)
    return bars[["time", "open", "high", "low", "close", "volume", "amount", "open_interest"]].reset_index(drop=True)


def load_5m() -> pd.DataFrame:
    raw = pd.read_csv(REPO / "research/csi1000/intraday/data/raw_512100_5m.csv", parse_dates=["datetime"])
    frame = pd.DataFrame(
        {
            "time": raw["datetime"].dt.strftime("%Y-%m-%dT%H:%M"),
            "open": raw["open"],
            "high": raw["high"],
            "low": raw["low"],
            "close": raw["close"],
            "volume": raw["vol"],
            "amount": raw["amount"],
            "open_interest": 0.0,
        }
    )
    return frame.reset_index(drop=True)


def config(period: Period, n: int) -> BacktestConfig:
    return BacktestConfig(
        market=MarketKey.A_SHARE,
        symbol="512100",
        period=period,
        initial_capital=1_000_000.0,
        commission_rate=0.0003,
        min_commission=5.0,
        slippage_bps=1.0,
        stamp_duty=0.0,
        position_pct=0.95,
        lot_size=100,
        tick_size=0.001,
        t_plus_one=True,
        enforce_price_limit=False,
        periods_per_year=252 if period is Period.D1 else 252 * 48,
    )


def bench(engine, frame, signals, cfg, repeat=3) -> float:
    engine.run(frame, signals, cfg)
    times = []
    for _ in range(repeat):
        start = time.perf_counter()
        result = engine.run(frame, signals, cfg)
        times.append(time.perf_counter() - start)
    assert result.status == "success"
    return float(np.median(times))


def main() -> None:
    daily = load_daily()
    five_min = load_5m()
    rng = np.random.default_rng(42)

    for label, frame, period in (("日线 1210 根（5 年）", daily, Period.D1), ("5 分钟 23712 根（2 年）", five_min, Period("5m"))):
        signals = pd.Series(rng.integers(0, 2, len(frame)), index=frame.index).astype(float)
        cfg = config(period, len(frame))
        t_dom = bench(DomesticEventEngine(), frame, signals, cfg)
        t_fast = bench(FastVectorEngine(), frame, signals, cfg)
        n = len(frame)
        print(
            f"{label}: 事件引擎 {t_dom * 1000:.1f} ms/次（{n / t_dom:,.0f} bar/s） | "
            f"向量引擎 {t_fast * 1000:.2f} ms/次（{n / t_fast:,.0f} bar/s） | 加速 {t_dom / t_fast:.0f}x"
        )


if __name__ == "__main__":
    main()

