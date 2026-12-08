"""把研究用 60 分钟 T+0 ETF 行情灌入平台本地库，供前端 K 线与回测直接读取。

写入路径：``backend/data/store/a_share/{symbol}/60m/none.parquet``。
数据源标记为 ``research:yahoo-60m``，与平台日常同步的 akshare 数据按时间去重合并。
"""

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

from fetch_data import UNIVERSE  # noqa: E402


def with_close_bar(frame: pd.DataFrame) -> pd.DataFrame:
    """补一根 15:00 收盘 bar，让平台引擎能在当日 15:00 平仓而不是拖到次日 09:30。

    Yahoo 60 分钟线的最后一根通常是 14:30（覆盖 14:30-15:00），平台引擎按
    「下一根开盘成交」执行 14:30 的平仓信号时会落到次日 09:30，导致隔夜。
    这里用 14:30 收盘价补一根 15:00 bar，只用于平台撮合，研究回测仍用日线收盘。
    """
    frame = frame.copy()
    frame["time"] = pd.to_datetime(frame["time"])
    rows = []
    for date, group in frame.groupby(frame["time"].dt.normalize()):
        group = group.sort_values("time")
        rows.append(group)
        last = group.iloc[-1]
        close_time = date + pd.Timedelta(hours=15)
        if last["time"] < close_time:
            rows.append(
                pd.DataFrame(
                    [
                        {
                            "time": close_time,
                            "open": float(last["close"]),
                            "high": float(last["close"]),
                            "low": float(last["close"]),
                            "close": float(last["close"]),
                            "volume": 1.0,
                            "amount": 0.0,
                        }
                    ]
                )
            )
    return pd.concat(rows, ignore_index=True).sort_values("time").reset_index(drop=True)


def bars_from_frame(frame: pd.DataFrame) -> list[KlineBar]:
    frame = frame.copy()
    frame["time"] = pd.to_datetime(frame["time"])
    return [
        KlineBar(
            time=row.time.strftime("%Y-%m-%dT%H:%M"),
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=float(row.volume or 0.0),
            amount=float(row.amount or 0.0),
        )
        for row in frame.itertuples()
    ]


def main() -> None:
    store = get_store()
    written = 0
    for item in UNIVERSE:
        path = ROOT / "data" / "clean" / f"{item['symbol']}_60m.parquet"
        if not path.exists():
            print(f"跳过 {item['symbol']}：缺少 60 分钟数据")
            continue
        frame = with_close_bar(pd.read_parquet(path))
        bars = bars_from_frame(frame)
        # 平台回测 loader 默认读取 qfq 分区；60 分钟线在同一交易日内不存在复权差异，
        # 因此同时写 none/qfq 两份，保证前端 K 线与回测都能命中。
        for adjust in ("none", "qfq"):
            store.write(
                MarketKey.A_SHARE,
                item["symbol"],
                Period.H1,
                bars,
                source="research:yahoo-60m",
                adjust=adjust,
            )
        written += 1
        print(f"已写入 {item['symbol']} {item['name']} {len(frame)} 根")
    print(f"完成：写入 {written} 个 T+0 ETF 的 60 分钟序列")

    # 纳指缺口策略使用日线开盘/收盘，额外写入 5 只 ETF 的日线。
    from backtest_nasdaq import load_daily  # noqa: PLC0415

    for symbol in ("159509", "513100", "513300", "159941", "159632"):
        daily = load_daily(symbol)
        daily = daily.dropna(subset=["open", "high", "low", "close"])
        daily = daily[(daily[["open", "high", "low", "close"]] > 0).all(axis=1)]
        daily_bars = []
        for date, row in daily.iterrows():
            open_price = float(row.open)
            close_price = float(row.close)
            high_price = max(float(row.high), open_price, close_price)
            low_price = min(float(row.low), open_price, close_price)
            volume = float(row.volume or 0.0)
            amount = float(row.amount) if pd.notna(row.amount) else close_price * volume
            daily_bars.append(
                KlineBar(
                    time=f"{date.strftime('%Y-%m-%d')}T00:00",
                    open=open_price,
                    high=high_price,
                    low=low_price,
                    close=close_price,
                    volume=volume,
                    amount=amount,
                )
            )
        for adjust in ("none", "qfq"):
            store.write(
                MarketKey.A_SHARE,
                symbol,
                Period.D1,
                daily_bars,
                source="research:yahoo-1d",
                adjust=adjust,
            )
        print(f"已写入 {symbol} 日线 {len(daily_bars)} 根")


if __name__ == "__main__":
    main()
