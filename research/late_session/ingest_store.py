"""把研究用 qfq 日线灌入平台本地行情库，供仿真每日快速读取。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
BACKEND = REPO / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)

from app.schemas.market import KlineBar, MarketKey, Period  # noqa: E402
from app.services.market.store import get_store  # noqa: E402

QFQ_DIR = ROOT / "data" / "qfq"
BENCHMARK = REPO / "backend" / "data" / "store" / "a_share" / "000300" / "1d" / "unknown.parquet"


def bars_from_qfq(path: Path) -> list[KlineBar]:
    frame = pd.read_csv(path)
    frame["date"] = pd.to_datetime(frame["date"])
    return [
        KlineBar(
            time=f"{row.date.strftime('%Y-%m-%d')}T00:00",
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=float(row.volume),
            amount=float(row.amount),
        )
        for row in frame.itertuples()
    ]


def main() -> None:
    store = get_store()
    written = skipped = failed = 0
    for path in sorted(QFQ_DIR.glob("*.csv")):
        symbol = path.stem
        if store.series(MarketKey.A_SHARE, symbol, Period.D1, "qfq") is not None:
            skipped += 1
            continue
        try:
            store.write(
                MarketKey.A_SHARE,
                symbol,
                Period.D1,
                bars_from_qfq(path),
                source="research:qfq",
                adjust="qfq",
            )
            written += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"失败 {symbol}: {exc}")
        if (written + skipped + failed) % 50 == 0:
            print(f"进度 {written + skipped + failed}/378，写入 {written}，跳过 {skipped}，失败 {failed}")

    if store.series(MarketKey.A_SHARE, "000300", Period.D1, "qfq") is None and BENCHMARK.exists():
        frame = pd.read_parquet(BENCHMARK)
        frame["time"] = pd.to_datetime(frame["time"])
        bars = [
            KlineBar(
                time=f"{row.time.strftime('%Y-%m-%d')}T00:00",
                open=float(row.open),
                high=float(row.high),
                low=float(row.low),
                close=float(row.close),
                volume=float(row.volume),
                amount=float(row.amount),
            )
            for row in frame.itertuples()
        ]
        store.write(
            MarketKey.A_SHARE,
            "000300",
            Period.D1,
            bars,
            source="local:index-proxy",
            adjust="qfq",
        )
        print("已写入 000300 qfq 基准")
    print(f"完成：写入 {written}，跳过 {skipped}，失败 {failed}")


if __name__ == "__main__":
    main()
