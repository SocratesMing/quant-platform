# -*- coding: utf-8 -*-
"""更新豆粕基本面缓存，并生成 P0 观察层仪表盘。

用法
----
python scripts/fetch_fundamentals.py            # 增量更新（联网）
python scripts/fetch_fundamentals.py --offline  # 只用本地缓存
python scripts/fetch_fundamentals.py --lookback 550 --as-of 2026-11-06

输出
----
data/fundamentals/*.csv
output/tuning/fundamentals_snapshot.json
output/reports/豆粕基本面仪表盘_<as_of>.md

注意：本脚本只生成观察层数据，不修改 output/signals/ 下的四类信号。
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sm.fundamentals import build_snapshot, write_markdown, write_snapshot  # noqa: E402


def _fmt(v, nd=2, suffix=""):
    if v is None:
        return "N/A"
    return f"{v:,.{nd}f}{suffix}"


def main() -> int:
    ap = argparse.ArgumentParser(description="豆粕基本面 P0 观察层数据更新")
    ap.add_argument("--lookback", type=int, default=550, help="现货/基差回看自然日数")
    ap.add_argument("--offline", action="store_true", help="只用本地缓存，不联网")
    ap.add_argument("--as-of", type=str, default=None, help="截止日 YYYY-MM-DD（默认数据最新日）")
    args = ap.parse_args()

    as_of = date.fromisoformat(args.as_of) if args.as_of else None
    errors: list[str] = []
    snap = build_snapshot(as_of=as_of, fetch=not args.offline,
                          lookback_days=args.lookback, errors=errors)

    json_path = write_snapshot(snap)
    md_path = write_markdown(snap)

    comp = snap.get("composite", {})
    factors = snap.get("factors", {})
    print("=" * 78)
    print(f"豆粕基本面仪表盘（P0 观察层）  as_of={snap.get('as_of')}  生成={snap.get('generated_at')}")
    print("=" * 78)
    print(f"综合评分: {_fmt(comp.get('score'), 3)}  ({comp.get('stance')})")
    print("-" * 78)
    rows = [
        ("基差（元/吨）", "basis", "value"),
        ("基差率", "basis", "basis_rate_pct"),
        ("交易所库存", "inventory", "value"),
        ("油粕比", "oil_meal_ratio", "value"),
        ("豆粕-菜粕价差", "meal_rm_spread", "value"),
        ("豆粕/玉米比价", "meal_corn_ratio", "value"),
        ("压榨收入端", "crush_revenue", "value"),
        ("生猪均价（元/kg）", "hog_price", "value"),
        ("养殖成本（元/头）", "hog_cost", "value"),
        ("养殖利润（元/头，估算）", "hog_profit", "value"),
    ]
    for label, key, field in rows:
        f = factors.get(key)
        if not f:
            continue
        val = f.get(field)
        pct = f.get("pct")
        print(f"  {label:<24s} {_fmt(val):>12s}   分位 {('N/A' if pct is None else f'{pct:5.1f}%')}")
    print("-" * 78)
    print("风险提示:")
    for r in snap.get("risk_flags", []):
        print(f"  - {r}")
    if errors:
        print("-" * 78)
        print(f"抓取告警 {len(errors)} 条（已回退缓存）:")
        for e in errors[:8]:
            print(f"  - {e}")
    print("-" * 78)
    print(f"JSON: {json_path}")
    print(f"MD  : {md_path}")
    print("注意: 基本面为观察层，四类信号未被修改。")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
