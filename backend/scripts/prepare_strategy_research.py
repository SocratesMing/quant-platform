"""准备个股跟随 / ETF 资金流策略的最近两年真实研究数据。

用法（backend 目录）：
    .venv/Scripts/python.exe scripts/prepare_strategy_research.py --stocks 80

数据口径：
- 个股池：当前沪深300中成交额最高的 N 只，历史价格为前复权；
- 市场环境：沪深300指数日线，成交量用于大盘量能过滤；
- ETF 池：常见宽基、行业、跨境和商品 ETF；
- 板块：个股取巨潮资讯当前所属行业，ETF 使用主题分类；
- ETF 资金流：使用 OHLCV 计算的成交额加权资金流代理，避免未来数据泄漏。
"""

from __future__ import annotations

import argparse
import asyncio
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime

import akshare as ak
import pandas as pd

from app.schemas.market import KlineBar, MarketKey, Period
from app.services.backtest.universe import save_universe_file
from app.services.market.store import get_store

ETF_UNIVERSE: dict[str, tuple[str, str]] = {
    "510300": ("沪深300ETF", "宽基-沪深300"),
    "510500": ("中证500ETF", "宽基-中证500"),
    "510050": ("上证50ETF", "宽基-上证50"),
    "159915": ("创业板ETF", "宽基-创业板"),
    "588000": ("科创50ETF", "宽基-科创50"),
    "159919": ("沪深300ETF", "宽基-沪深300"),
    "512100": ("中证1000ETF", "宽基-中证1000"),
    "512880": ("证券ETF", "行业-证券"),
    "512800": ("银行ETF", "行业-银行"),
    "512170": ("医疗ETF", "行业-医疗"),
    "512010": ("医药ETF", "行业-医药"),
    "512690": ("酒ETF", "行业-消费"),
    "512660": ("军工ETF", "行业-军工"),
    "512480": ("半导体ETF", "行业-半导体"),
    "515030": ("新能源车ETF", "行业-新能源车"),
    "515790": ("光伏ETF", "行业-光伏"),
    "512980": ("传媒ETF", "行业-传媒"),
    "515220": ("煤炭ETF", "行业-煤炭"),
    "512400": ("有色金属ETF", "行业-有色金属"),
    "515180": ("红利ETF", "策略-红利"),
    "513100": ("纳指ETF", "跨境-美国科技"),
    "513500": ("标普500ETF", "跨境-美国宽基"),
    "513180": ("恒生科技ETF", "跨境-港股科技"),
    "513050": ("中概互联网ETF", "跨境-中概互联网"),
    "159920": ("恒生ETF", "跨境-港股宽基"),
    "518880": ("黄金ETF", "商品-黄金"),
    "159934": ("黄金ETF", "商品-黄金"),
    "511010": ("国债ETF", "债券-国债"),
    "511260": ("十年国债ETF", "债券-国债"),
    "511090": ("30年国债ETF", "债券-长期国债"),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="准备组合策略研究数据")
    parser.add_argument("--stocks", type=int, default=80, help="沪深300流动性候选数量")
    parser.add_argument("--start", default="2024-01-01", help="历史数据起始日")
    parser.add_argument("--end", default=date.today().isoformat(), help="历史数据结束日")
    parser.add_argument("--workers", type=int, default=5)
    return parser.parse_args()


def _retry(func, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
    last: Exception | None = None
    for attempt in range(3):
        try:
            return func(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.6 + attempt * 0.8 + random.random() * 0.3)
    raise RuntimeError(str(last))


def _market_prefix(symbol: str) -> str:
    if symbol.startswith(("5", "6", "9")):
        return "sh"
    if symbol.startswith(("4", "8")):
        return "bj"
    return "sz"


def _frame_to_bars(frame: pd.DataFrame) -> list[KlineBar]:
    bars: list[KlineBar] = []
    for row in frame.to_dict("records"):
        volume = float(row.get("volume") or 0.0)
        amount = float(row.get("amount") or 0.0)
        bars.append(
            KlineBar(
                time=f"{row['date']}T00:00",
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=volume,
                amount=amount,
                open_interest=0.0,
            )
        )
    return bars


def _fetch_index(start: str, end: str) -> pd.DataFrame:
    frame = _retry(ak.stock_zh_index_daily, symbol="sh000300")
    frame["date"] = pd.to_datetime(frame["date"]).dt.date
    mask = (frame["date"] >= date.fromisoformat(start)) & (frame["date"] <= date.fromisoformat(end))
    return frame.loc[mask].reset_index(drop=True)


def _fetch_stock(symbol: str, start: str, end: str) -> pd.DataFrame:
    return _retry(
        ak.stock_zh_a_daily,
        symbol=f"{_market_prefix(symbol)}{symbol}",
        start_date=start.replace("-", ""),
        end_date=end.replace("-", ""),
        adjust="qfq",
    )


def _fetch_etf(symbol: str, start: str, end: str) -> pd.DataFrame:
    frame = _retry(ak.fund_etf_hist_sina, symbol=f"{_market_prefix(symbol)}{symbol}")
    frame["date"] = pd.to_datetime(frame["date"]).dt.date
    mask = (frame["date"] >= date.fromisoformat(start)) & (frame["date"] <= date.fromisoformat(end))
    return frame.loc[mask].reset_index(drop=True)


def _fetch_sector(symbol: str) -> str:
    try:
        frame = _retry(ak.stock_profile_cninfo, symbol=symbol)
        if frame.empty:
            return "未知板块"
        column = next((item for item in frame.columns if "所属行业" in str(item)), "")
        return str(frame.iloc[0][column]).strip() if column else "未知板块"
    except Exception:
        return "未知板块"


async def main() -> None:
    args = parse_args()
    store = get_store()
    print(f"指数与个股数据：{args.start} → {args.end}")
    index_frame = _fetch_index(args.start, args.end)
    store.write(
        MarketKey.A_SHARE,
        "000300",
        Period.D1,
        _frame_to_bars(index_frame),
        "akshare:sina:stock_zh_index_daily:research",
    )

    csi300 = _retry(ak.index_stock_cons_sina, symbol="000300")
    csi300 = csi300.sort_values("amount", ascending=False).head(max(20, args.stocks))
    stock_rows = csi300[["code", "name"]].drop_duplicates("code").to_dict("records")
    stock_symbols = [str(row["code"]).zfill(6) for row in stock_rows]
    stock_names = {str(row["code"]).zfill(6): str(row["name"]) for row in stock_rows}
    print(f"沪深300流动性候选：{len(stock_symbols)} 只")

    metadata: dict[str, dict[str, str]] = {"000300": {"name": "沪深300指数", "sector": "大盘基准"}}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        sector_jobs = {pool.submit(_fetch_sector, symbol): symbol for symbol in stock_symbols}
        for future in as_completed(sector_jobs):
            symbol = sector_jobs[future]
            metadata[symbol] = {"name": stock_names[symbol], "sector": future.result()}
    print("个股板块映射完成")

    stock_ok: list[str] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = {pool.submit(_fetch_stock, symbol, args.start, args.end): symbol for symbol in stock_symbols}
        for done, future in enumerate(as_completed(jobs), 1):
            symbol = jobs[future]
            try:
                frame = future.result()
                if frame.empty:
                    continue
                store.write(
                    MarketKey.A_SHARE,
                    symbol,
                    Period.D1,
                    _frame_to_bars(frame),
                    "akshare:sina:stock_zh_a_daily:research",
                )
                stock_ok.append(symbol)
            except Exception as exc:  # noqa: BLE001
                print(f"  ！个股 {symbol} 失败：{exc}")
            if done % 20 == 0:
                print(f"  个股进度 {done}/{len(jobs)}")

    etf_ok: list[str] = []
    with ThreadPoolExecutor(max_workers=max(2, args.workers)) as pool:
        jobs = {pool.submit(_fetch_etf, symbol, args.start, args.end): symbol for symbol in ETF_UNIVERSE}
        for future in as_completed(jobs):
            symbol = jobs[future]
            try:
                frame = future.result()
                if frame.empty:
                    continue
                store.write(
                    MarketKey.A_SHARE,
                    symbol,
                    Period.D1,
                    _frame_to_bars(frame),
                    "akshare:sina:fund_etf_hist_sina:research",
                )
                name, sector = ETF_UNIVERSE[symbol]
                metadata[symbol] = {"name": name, "sector": sector}
                etf_ok.append(symbol)
            except Exception as exc:  # noqa: BLE001
                print(f"  ！ETF {symbol} 失败：{exc}")

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "start": args.start,
        "end": args.end,
        "backtest_start": "2024-10-24",
        "market_symbol": "000300",
        "stock_universe": stock_ok,
        "etf_universe": etf_ok,
        "metadata": metadata,
        "method": {
            "stock_pool": "current CSI300 top liquidity; adjusted daily bars",
            "etf_flow": "amount-weighted OHLC money-flow proxy",
            "sector": "CNINFO company profile",
        },
    }
    path = save_universe_file(payload)
    print(f"数据准备完成：个股 {len(stock_ok)}，ETF {len(etf_ok)} → {path}")
    print(f"本地库概览：{store.stats()}")


if __name__ == "__main__":
    asyncio.run(main())
