"""抓取 T+0 场内 ETF 的两年 60 分钟线与近 60 日 30 分钟线。

数据源：Yahoo Finance chart API（A 股 ETF 使用 .SS / .SZ 后缀）。
- 60m + range=2y：覆盖最近两年、每个交易日 6 根小时线，用于日内 T+0 回测；
- 30m + range=60d：用于校验开盘 30 分钟、午后成交与量能结构；
- 1d + range=2y：用于流动性与波动率筛选。

Yahoo 的 60m 线按自然小时切分（09:30/10:30/11:30/12:30/13:30/14:30/15:00），
其中 11:30 与 15:00 两根常常只有零星成交，回测时会被清洗掉。
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "data" / "raw"
CLEAN_DIR = ROOT / "data" / "clean"
MANIFEST = ROOT / "data" / "manifest.json"

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/121.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
}

# T+0 场内品种池：跨境 ETF / 债券 ETF / 黄金与商品 ETF / 货币 ETF。
# 股票型 ETF（510300、512880 等）是 T+1，不进入本池。
UNIVERSE: list[dict[str, str]] = [
    # 跨境（QDII）
    {"symbol": "513100", "yahoo": "513100.SS", "name": "纳指ETF", "category": "跨境", "exchange": "SH"},
    {"symbol": "513500", "yahoo": "513500.SS", "name": "标普500ETF", "category": "跨境", "exchange": "SH"},
    {"symbol": "513050", "yahoo": "513050.SS", "name": "中概互联网ETF", "category": "跨境", "exchange": "SH"},
    {"symbol": "513180", "yahoo": "513180.SS", "name": "恒生科技指数ETF", "category": "跨境", "exchange": "SH"},
    {"symbol": "159920", "yahoo": "159920.SZ", "name": "恒生ETF", "category": "跨境", "exchange": "SZ"},
    {"symbol": "159941", "yahoo": "159941.SZ", "name": "纳指ETF", "category": "跨境", "exchange": "SZ"},
    {"symbol": "159866", "yahoo": "159866.SZ", "name": "日经ETF", "category": "跨境", "exchange": "SZ"},
    {"symbol": "159632", "yahoo": "159632.SZ", "name": "纳斯达克ETF", "category": "跨境", "exchange": "SZ"},
    {"symbol": "513300", "yahoo": "513300.SS", "name": "纳斯达克100ETF", "category": "跨境", "exchange": "SH"},
    {"symbol": "513520", "yahoo": "513520.SS", "name": "日经ETF", "category": "跨境", "exchange": "SH"},
    {"symbol": "513030", "yahoo": "513030.SS", "name": "德国ETF", "category": "跨境", "exchange": "SH"},
    {"symbol": "513080", "yahoo": "513080.SS", "name": "法国CAC40ETF", "category": "跨境", "exchange": "SH"},
    {"symbol": "159509", "yahoo": "159509.SZ", "name": "纳指科技ETF", "category": "跨境", "exchange": "SZ"},
    {"symbol": "513330", "yahoo": "513330.SS", "name": "恒生互联网ETF", "category": "跨境", "exchange": "SH"},
    {"symbol": "513660", "yahoo": "513660.SS", "name": "恒生中国企业ETF", "category": "跨境", "exchange": "SH"},
    {"symbol": "159740", "yahoo": "159740.SZ", "name": "恒生科技ETF", "category": "跨境", "exchange": "SZ"},
    # 债券
    {"symbol": "511010", "yahoo": "511010.SS", "name": "国债ETF", "category": "债券", "exchange": "SH"},
    {"symbol": "511090", "yahoo": "511090.SS", "name": "30年国债ETF", "category": "债券", "exchange": "SH"},
    {"symbol": "511260", "yahoo": "511260.SS", "name": "十年国债ETF", "category": "债券", "exchange": "SH"},
    {"symbol": "511220", "yahoo": "511220.SS", "name": "城投债ETF", "category": "债券", "exchange": "SH"},
    {"symbol": "511380", "yahoo": "511380.SS", "name": "转债ETF", "category": "债券", "exchange": "SH"},
    {"symbol": "511020", "yahoo": "511020.SS", "name": "活跃国债ETF", "category": "债券", "exchange": "SH"},
    # 黄金 / 商品
    {"symbol": "518880", "yahoo": "518880.SS", "name": "黄金ETF", "category": "商品", "exchange": "SH"},
    {"symbol": "159934", "yahoo": "159934.SZ", "name": "黄金ETF", "category": "商品", "exchange": "SZ"},
    {"symbol": "159980", "yahoo": "159980.SZ", "name": "有色期货ETF", "category": "商品", "exchange": "SZ"},
    {"symbol": "159981", "yahoo": "159981.SZ", "name": "能源化工ETF", "category": "商品", "exchange": "SZ"},
    {"symbol": "159985", "yahoo": "159985.SZ", "name": "豆粕ETF", "category": "商品", "exchange": "SZ"},
    # 货币
    {"symbol": "511990", "yahoo": "511990.SS", "name": "华宝添益", "category": "货币", "exchange": "SH"},
    {"symbol": "511880", "yahoo": "511880.SS", "name": "银华日利", "category": "货币", "exchange": "SH"},
]

BENCHMARKS: list[dict[str, str]] = [
    {"symbol": "000300", "yahoo": "000300.SS", "name": "沪深300", "category": "指数", "exchange": "SH"},
    {"symbol": "^IXIC", "yahoo": "^IXIC", "name": "纳斯达克综合", "category": "外盘", "exchange": "US"},
    {"symbol": "^HSI", "yahoo": "^HSI", "name": "恒生指数", "category": "外盘", "exchange": "HK"},
]

INTERVALS = [
    {"interval": "60m", "range": "2y", "suffix": "60m"},
    {"interval": "30m", "range": "60d", "suffix": "30m"},
    {"interval": "1d", "range": "2y", "suffix": "1d"},
]


def _fetch_json(session: requests.Session, symbol: str, interval: str, range_: str) -> dict[str, Any]:
    params = {"interval": interval, "range": range_, "includeAdjustedClose": "true"}
    last: Exception | None = None
    for attempt in range(6):
        try:
            response = session.get(CHART_URL.format(symbol=symbol), params=params, timeout=45)
            if response.status_code == 429:
                raise RuntimeError("rate limited 429")
            response.raise_for_status()
            payload = response.json()
            if not payload.get("chart", {}).get("result"):
                raise RuntimeError(f"empty chart: {payload.get('chart', {}).get('error')}")
            return payload
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(2.0 + attempt * 2.5)
    raise RuntimeError(f"{symbol} {interval}: {last}")


def _to_frame(payload: dict[str, Any]) -> pd.DataFrame:
    result = payload["chart"]["result"][0]
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]

    # 使用未复权价：T+0 策略不隔夜、不拿分红，未复权价才是当天真实可成交价；
    # 同时避免 Yahoo 的 60m 未复权与 1d 复权序列尺度不一致。
    frame = pd.DataFrame(
        {
            "time": pd.to_datetime(timestamps, unit="s", utc=True).tz_convert("Asia/Shanghai"),
            "open": quote.get("open"),
            "high": quote.get("high"),
            "low": quote.get("low"),
            "close": quote.get("close"),
            "volume": quote.get("volume"),
        }
    )
    for column in ("open", "high", "low", "close", "volume"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame["amount"] = frame["volume"] * frame["close"]
    frame["time"] = frame["time"].dt.tz_localize(None)
    frame = frame.dropna(subset=["open", "high", "low", "close"]).sort_values("time")
    frame = frame[~frame["time"].duplicated(keep="last")].reset_index(drop=True)
    return frame


def _clean_60m(frame: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """保留有效交易时段的小时线。

    Yahoo 的 09:30 与 11:30 两根经常只有集合竞价/零星成交（volume=0），
    但 OHLC 仍是有效价格，必须保留，否则会丢失当日开盘价与上午收盘价。
    只按标的类型裁剪时段，不按成交量裁剪。
    """
    frame = frame.copy()
    clock = frame["time"].dt.strftime("%H:%M")
    if symbol.startswith("^") and symbol != "^HSI":
        # 外盘指数按当地时间保留 09:30-16:00 的常规时段。
        keep = (clock >= "09:30") & (clock <= "16:00")
    elif symbol == "^HSI":
        keep = (clock >= "09:30") & (clock <= "16:00")
    else:
        keep = clock.isin(["09:30", "10:30", "11:30", "12:30", "13:30", "14:30", "15:00"])
    frame = frame[keep]
    frame["volume_reliable"] = (frame["volume"].fillna(0) > 0).astype(int)
    return frame.reset_index(drop=True)


def fetch_one(
    session: requests.Session,
    item: dict[str, str],
    interval: str,
    range_: str,
    suffix: str,
    reuse_cache: bool,
    reparse: bool = False,
) -> dict[str, Any]:
    raw_path = RAW_DIR / f"{item['symbol'].replace('^', '_')}_{suffix}.json"
    clean_path = CLEAN_DIR / f"{item['symbol'].replace('^', '_')}_{suffix}.parquet"
    if reparse and raw_path.exists():
        payload = json.loads(raw_path.read_text(encoding="utf-8"))
        frame = _to_frame(payload)
        if suffix == "60m":
            frame = _clean_60m(frame, item["symbol"])
        frame.to_parquet(clean_path, index=False)
        return {
            "status": "reparsed",
            "rows": len(frame),
            "start": str(frame["time"].min()) if len(frame) else "",
            "end": str(frame["time"].max()) if len(frame) else "",
            "path": str(clean_path),
        }
    if reuse_cache and clean_path.exists():
        frame = pd.read_parquet(clean_path)
        return {"status": "cached", "rows": len(frame), "path": str(clean_path)}

    payload = _fetch_json(session, item["yahoo"], interval, range_)
    raw_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    frame = _to_frame(payload)
    if suffix == "60m":
        frame = _clean_60m(frame, item["symbol"])
    frame.to_parquet(clean_path, index=False)
    return {
        "status": "ok",
        "rows": len(frame),
        "start": str(frame["time"].min()) if len(frame) else "",
        "end": str(frame["time"].max()) if len(frame) else "",
        "path": str(clean_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reuse-cache", action="store_true")
    parser.add_argument("--reparse", action="store_true", help="仅从 raw JSON 重新解析 clean parquet")
    parser.add_argument("--sleep", type=float, default=1.2)
    args = parser.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    CLEAN_DIR.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers.update(HEADERS)

    items = UNIVERSE + BENCHMARKS
    report: dict[str, Any] = {
        "generated_at": datetime.now(tz=ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
        "source": "yahoo:chart",
        "items": {},
        "failed": {},
    }
    for item in items:
        for spec in INTERVALS:
            key = f"{item['symbol']}:{spec['suffix']}"
            try:
                result = fetch_one(
                    session,
                    item,
                    spec["interval"],
                    spec["range"],
                    spec["suffix"],
                    args.reuse_cache,
                    args.reparse,
                )
                report["items"][key] = result
                print(f"{key} {result['status']} rows={result['rows']}")
            except Exception as exc:  # noqa: BLE001
                report["failed"][key] = str(exc)
                print(f"{key} FAILED {exc}")
            time.sleep(args.sleep)

    MANIFEST.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n完成：成功 {len(report['items'])}，失败 {len(report['failed'])}")


if __name__ == "__main__":
    main()
