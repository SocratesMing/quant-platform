# -*- coding: utf-8 -*-
"""获取生猪（LH）期货注册仓单历史数据。

数据源
------
1. 同花顺 iFinD MCP（future_quotes）：逐月查询「生猪主连 注册仓单数量」，覆盖 2021-01 ~ 当前；
   - 这是本策略唯一能拿到的长历史仓单来源（大商所官网/东财/99 期货网在当前网络下均被限制）；
2. 东方财富 `futures_inventory_em("生猪")`：仅最近约 3 个月，作为交叉校验。

输出
----
- data/raw/lh_receipts_raw.csv      原始逐日表（date, receipt, month）
- data/raw/lh_receipts.csv          清洗后的日频仓单（按交易日前向填充，附 5/20 日变化）
- data/raw/lh_receipts_em.csv       东财最近 67 日（校验用）
- data/raw/lh_receipts_validation.json 两源重叠区间的一致性

用法::

    python scripts/fetch_receipts.py
    python scripts/fetch_receipts.py --start 2021-01 --end 2026-11
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
SKILL_SCRIPTS = Path(r"C:\Users\sutut\.agents\skills\ifind-finance-data\scripts")
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

ROW_RE = re.compile(r"\|LHZL\.DCE\|[^|]*\|(\d{8})\|([^|]*)\|")


def month_ranges(start: str, end: str) -> list[tuple[str, str]]:
    """返回 [(month_start, month_end)]，格式 YYYY-MM-DD。"""
    s = pd.Timestamp(start + "-01") if len(start) == 7 else pd.Timestamp(start)
    if len(end) == 7:
        e = pd.Timestamp(end + "-01") + pd.offsets.MonthEnd(0)
    else:
        e = pd.Timestamp(end)
    out = []
    cur = s
    while cur <= e:
        nxt = (cur + pd.offsets.MonthBegin(1)) - pd.Timedelta(days=1)
        out.append((cur.strftime("%Y-%m-%d"), min(nxt, e).strftime("%Y-%m-%d")))
        cur = cur + pd.offsets.MonthBegin(1)
    return out


def fetch_month(start: str, end: str, retries: int = 3) -> list[dict]:
    from call import call  # type: ignore  # iFinD skill 脚本

    query = f"生猪主连在{start}至{end}的注册仓单数量"
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            result = call("future", "future_quotes", {"query": query})
            text = result["data"]["result"]["content"][0]["text"]
            payload = json.loads(text)
            answer = payload.get("data", {}).get("answer", "")
            rows = []
            for m in ROW_RE.finditer(answer):
                d, value = m.group(1), m.group(2).strip()
                try:
                    receipt = float(value)
                except ValueError:
                    receipt = None
                rows.append({"date": pd.Timestamp(d).strftime("%Y-%m-%d"), "receipt": receipt})
            return rows
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            time.sleep(1.2 * (attempt + 1))
    raise RuntimeError(f"{start}~{end} 查询失败：{last_exc}")


def fetch_eastmoney() -> pd.DataFrame:
    import akshare as ak

    df = ak.futures_inventory_em(symbol="生猪")
    df = df.rename(columns={"日期": "date", "库存": "receipt", "增减": "change"})
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    return df[["date", "receipt", "change"]]


def main() -> int:
    ap = argparse.ArgumentParser(description="抓取生猪期货注册仓单历史")
    ap.add_argument("--start", default="2021-01", help="起始月份 YYYY-MM")
    ap.add_argument("--end", default=None, help="结束月份 YYYY-MM，默认当前月")
    ap.add_argument("--workers", type=int, default=2, help="并发（iFinD 免费版上限 2）")
    args = ap.parse_args()
    end = args.end or date.today().strftime("%Y-%m")
    RAW.mkdir(parents=True, exist_ok=True)

    ranges = month_ranges(args.start, end)
    print(f"查询 {len(ranges)} 个月：{ranges[0][0]} ~ {ranges[-1][1]}")
    rows: list[dict] = []
    errors: list[str] = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(fetch_month, s, e): (s, e) for s, e in ranges}
        for fut in as_completed(futures):
            s, e = futures[fut]
            try:
                part = fut.result()
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))
                continue
            for row in part:
                row["month"] = s[:7]
                rows.append(row)
            print(f"  {s} ~ {e}: {len(part)} 行")

    raw = pd.DataFrame(rows).sort_values("date").drop_duplicates(subset=["date"], keep="last")
    raw = raw.reset_index(drop=True)
    raw.to_csv(RAW / "lh_receipts_raw.csv", index=False, encoding="utf-8")

    # 清洗：交易日序列 + 前向填充（仓单通常按日公布；缺失日按最近一次公布值延续）
    series = raw.set_index("date")["receipt"]
    series = series[series.notna()]
    series.index = pd.to_datetime(series.index)
    series = series.sort_index()
    # 补齐到工作日（仅用于前向填充；实际策略信号日再与行情对齐）
    full_index = pd.date_range(series.index.min(), series.index.max(), freq="B")
    filled = series.reindex(full_index).ffill()
    clean = pd.DataFrame({"date": filled.index.strftime("%Y-%m-%d"), "receipt": filled.to_numpy()})
    clean["receipt_chg_5"] = clean["receipt"].diff(5)
    clean["receipt_chg_20"] = clean["receipt"].diff(20)
    clean["receipt_pct_120"] = clean["receipt"].rolling(120, min_periods=60).apply(
        lambda a: float((a <= a[-1]).mean()), raw=True
    )
    clean.to_csv(RAW / "lh_receipts.csv", index=False, encoding="utf-8")

    # 东财校验
    validation: dict = {"source": "iFinD future_quotes (LHZL.DCE 注册仓单数量)", "months": len(ranges),
                        "rows": int(len(raw)), "non_null": int(raw["receipt"].notna().sum()),
                        "range": [str(raw["date"].min()), str(raw["date"].max())], "errors": errors}
    try:
        em = fetch_eastmoney()
        em.to_csv(RAW / "lh_receipts_em.csv", index=False, encoding="utf-8")
        a = clean[["date", "receipt"]].rename(columns={"receipt": "ifind"})
        b = em[["date", "receipt"]].rename(columns={"receipt": "eastmoney"})
        merged = a.merge(b, on="date", how="inner")
        diff = (merged["ifind"] - merged["eastmoney"]).abs()
        validation["eastmoney_overlap"] = {
            "rows": int(len(merged)),
            "max_abs_diff": float(diff.max()) if len(merged) else None,
            "mismatch_rows": int((diff > 1e-9).sum()) if len(merged) else None,
            "range": [str(merged["date"].min()), str(merged["date"].max())] if len(merged) else None,
        }
    except Exception as exc:  # noqa: BLE001
        validation["eastmoney_error"] = f"{type(exc).__name__}: {exc}"

    (RAW / "lh_receipts_validation.json").write_text(
        json.dumps(validation, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\n仓单数据：")
    print(f"  原始 {len(raw)} 行，有效 {validation['non_null']} 行，{validation['range'][0]} ~ {validation['range'][1]}")
    print(f"  清洗后 {len(clean)} 行 -> data/raw/lh_receipts.csv")
    print(f"  校验：{validation.get('eastmoney_overlap')}")
    if errors:
        print(f"  失败月份 {len(errors)} 个：{errors[:3]}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
