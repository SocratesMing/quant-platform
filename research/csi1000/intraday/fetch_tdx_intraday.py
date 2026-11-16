"""用本地 TDX 客户端批量抓取分钟线，构建「三个决策时点」日频面板。

运行（必须用 TDX MCP 自带 venv，里面装了 opentdx）：
    D:/Documents/DSH/mcp/tdx/.venv/Scripts/python.exe research/csi1000/intraday/fetch_tdx_intraday.py

产物（research/csi1000/intraday/data/）：
- raw_<code>_5m.csv        5 分钟原始 K 线（datetime/open/high/low/close/vol/amount/turnover）
- decision_points_<code>.csv  每日决策时点面板：
    date, open_0930, price_1130, price_1455, close_1500,
    vol_5m_sum, amount_5m_sum, bars
- fetch_meta.json          每个标的的实际起止日期与根数（用于报告披露数据可得性）
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
from opentdx import MARKET, PERIOD, TdxClient

BASE = Path(__file__).resolve().parent
# TDX MCP 自带 venv 只被允许写入自己的目录，允许用环境变量指定输出目录，跑完再拷回仓库。
DATA = Path(os.environ.get("TDX_OUT_DIR", str(BASE / "data")))
DATA.mkdir(parents=True, exist_ok=True)

SPECS = [
    ("512100", MARKET.SH, "中证1000ETF（南方）"),
    ("159845", MARKET.SZ, "中证1000ETF（华夏）"),
    ("000852", MARKET.SH, "中证1000指数"),
]
PAGE = 800
MAX_PAGES = 60


def fetch_pages(client: TdxClient, market: MARKET, code: str) -> pd.DataFrame:
    rows: list[dict] = []
    for page in range(MAX_PAGES):
        batch = None
        for attempt in range(3):
            try:
                batch = client.stock_kline(market, code, PERIOD.MIN_5, start=page * PAGE, count=PAGE)
                break
            except Exception as exc:  # noqa: BLE001
                print(f"    page {page + 1} 第 {attempt + 1} 次失败：{type(exc).__name__}: {exc}")
        if not batch:
            break
        rows.extend(batch)
        if len(batch) < PAGE:
            break
        print(f"    page {page + 1}: 累计 {len(rows)} 根，最早 {batch[0]['datetime']}")
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame
    frame = frame.drop_duplicates("datetime").sort_values("datetime").reset_index(drop=True)
    for column in ("open", "high", "low", "close"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce").round(4)
    return frame


def build_decision_points(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    frame["date"] = frame["datetime"].dt.normalize()
    frame["hhmm"] = frame["datetime"].dt.strftime("%H:%M")

    rows: list[dict] = []
    for date, day in frame.groupby("date"):
        day = day.sort_values("datetime")
        first = day.iloc[0]
        at = {row.hhmm: row for row in day.itertuples()}
        p1130 = at.get("11:30")
        p1305 = at.get("13:05")
        p1455 = at.get("14:55")
        p1500 = at.get("15:00")
        if p1130 is None or p1305 is None or p1455 is None or p1500 is None:
            continue
        rows.append(
            {
                "date": date,
                "open_0930": float(first.open),
                "price_1130": float(p1130.close),
                "open_1300": float(p1305.open),
                "price_1455": float(p1455.close),
                "close_1500": float(p1500.close),
                "vol_5m_sum": float(day["vol"].sum()),
                "amount_5m_sum": float(day["amount"].sum()),
                "bars": int(len(day)),
            }
        )
    return pd.DataFrame(rows).sort_values("date").reset_index(drop=True)


def main() -> None:
    meta = {}
    with TdxClient() as client:
        for code, market, name in SPECS:
            print(f"抓取 {code} {name} 5 分钟线 …")
            raw = fetch_pages(client, market, code)
            if raw.empty:
                print(f"  ！{code} 无数据")
                continue
            raw.to_csv(DATA / f"raw_{code}_5m.csv", index=False, encoding="utf-8-sig")
            points = build_decision_points(raw)
            points.to_csv(DATA / f"decision_points_{code}.csv", index=False, encoding="utf-8-sig")
            meta[code] = {
                "name": name,
                "bars_5m": int(len(raw)),
                "raw_start": str(raw["datetime"].min()),
                "raw_end": str(raw["datetime"].max()),
                "decision_days": int(len(points)),
                "decision_start": str(points["date"].min().date()) if len(points) else None,
                "decision_end": str(points["date"].max().date()) if len(points) else None,
                "missing_days": int(raw["datetime"].dt.normalize().nunique() - len(points)),
            }
            print(f"  → {len(raw)} 根 5m，{len(points)} 个交易日决策面板：{meta[code]['decision_start']} ~ {meta[code]['decision_end']}")
    (DATA / "fetch_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("完成：", json.dumps(meta, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
