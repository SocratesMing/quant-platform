"""补齐平台本地库的沪深300基准到最新交易日。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import akshare as ak
import pandas as pd

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
BACKEND = REPO / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)

from app.schemas.market import KlineBar, MarketKey, Period  # noqa: E402
from app.services.market.store import get_store  # noqa: E402


def main() -> None:
    frame = ak.stock_zh_index_daily(symbol="sh000300")
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame[frame["date"] >= "2026-10-01"]
    bars = [
        KlineBar(
            time=f"{row.date.strftime('%Y-%m-%d')}T00:00",
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=float(row.volume),
            amount=0.0,
        )
        for row in frame.itertuples()
    ]
    info = get_store().write(
        MarketKey.A_SHARE,
        "000300",
        Period.D1,
        bars,
        source="akshare:sina:stock_zh_index_daily",
        adjust="qfq",
    )
    print(info.rows, info.start, info.end, info.source)


if __name__ == "__main__":
    main()
