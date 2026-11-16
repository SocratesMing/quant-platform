# -*- coding: utf-8 -*-
"""基本面 P0 观察层测试（离线，不联网）。"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from sm.fundamentals import (
    build_snapshot,
    pct_rank,
    render_markdown,
    write_markdown,
    write_snapshot,
    zscore,
)


def _bdays(end: date, n: int) -> list[date]:
    days: list[date] = []
    dt = end
    while len(days) < n:
        if dt.weekday() < 5:
            days.append(dt)
        dt -= timedelta(days=1)
    return sorted(days)


@pytest.fixture()
def fund_dir(tmp_path: Path) -> Path:
    dirp = tmp_path / "fundamentals"
    dirp.mkdir()
    end = date(2026, 11, 6)
    days = _bdays(end, 40)

    # 现货/基差：5 个品种，价格与基差随日期缓慢变化
    rows = []
    specs = {"M": 3100, "RM": 2300, "Y": 8600, "C": 2200, "A": 5100}
    for i, dt in enumerate(days):
        for sym, base in specs.items():
            spot = base + i * 2.0
            dom = spot - 30.0
            rows.append({
                "date": dt, "symbol": sym, "spot_price": spot,
                "dom_contract": f"{sym.lower()}2701", "dom_price": dom,
                "dom_month": "2701", "dom_basis": spot - dom,
                "dom_basis_rate": (spot - dom) / dom,
                "near_basis": spot - dom + 5, "near_basis_rate": (spot - dom + 5) / dom,
                "publish_date": dt + timedelta(days=1),
            })
    pd.DataFrame(rows).to_csv(dirp / "spot_complex.csv", index=False, encoding="utf-8-sig")

    # 交易所库存
    inv_rows = []
    for i, dt in enumerate(days):
        inv_rows.append({
            "date": dt, "inventory": 50000 + i * 100.0, "change": 100.0,
            "publish_date": dt + timedelta(days=1),
        })
    pd.DataFrame(inv_rows).to_csv(dirp / "inventory_M.csv", index=False, encoding="utf-8-sig")

    # 生猪价格与成本
    hp, hc = [], []
    for i, dt in enumerate(days):
        hp.append({"date": dt, "value": 9.0 + i * 0.02, "publish_date": dt + timedelta(days=1)})
        hc.append({"date": dt, "value": 2300 + i * 1.0, "publish_date": dt + timedelta(days=1)})
    pd.DataFrame(hp).to_csv(dirp / "hog_price.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(hc).to_csv(dirp / "hog_cost.csv", index=False, encoding="utf-8-sig")

    # 短序列：饲料/大豆/玉米
    short_days = days[-15:]
    for name, base in (("feed_price", 2.9), ("soybean_price", 3.4), ("corn_price", 2.3)):
        pd.DataFrame([
            {"date": dt, "value": base + i * 0.01, "publish_date": dt + timedelta(days=1)}
            for i, dt in enumerate(short_days)
        ]).to_csv(dirp / f"{name}.csv", index=False, encoding="utf-8-sig")

    # 周频生猪指数
    pd.DataFrame([
        {"date": dt, "index": 90.0, "price": 9.0 + i * 0.05, "weight": 120.0,
         "publish_date": dt + timedelta(days=7)}
        for i, dt in enumerate(days[::5])
    ]).to_csv(dirp / "hog_index_weekly.csv", index=False, encoding="utf-8-sig")
    return dirp


def test_pct_rank_and_zscore_edges() -> None:
    s = pd.Series([1.0, 2.0, 3.0])
    assert pct_rank(s, 2.0) is None      # 样本不足 10 个
    assert zscore(s, 2.0) is None        # 样本不足 20 个
    s2 = pd.Series(np.arange(100.0))
    assert pct_rank(s2, 50.0) == pytest.approx(51.0, abs=0.5)
    assert zscore(s2, 50.0, window=100) == pytest.approx(0.0, abs=0.05)
    assert pct_rank(s2, None) is None


def test_snapshot_schema_and_values(fund_dir: Path) -> None:
    snap = build_snapshot(as_of=date(2026, 11, 6), fund_dir=fund_dir, fetch=False)

    assert snap["mode"] == "P0-observation-only"
    assert snap["factors"]["basis"]["value"] is not None
    assert snap["factors"]["inventory"]["value"] is not None
    assert snap["factors"]["hog_profit"]["value"] is not None
    # 油粕比/压榨收入应能从 Y/M 现货算出
    assert snap["factors"]["oil_meal_ratio"]["value"] is not None
    assert snap["factors"]["crush_revenue"]["value"] is not None
    assert snap["factors"]["oil_meal_ratio"]["pct"] is not None

    score = snap["composite"]["score"]
    assert score is not None and -1.0 <= score <= 1.0
    assert snap["composite"]["stance"] in {"偏多", "偏空", "中性", "数据不足"}
    assert isinstance(snap["risk_flags"], list) and snap["risk_flags"]

    # 防未来函数：所有因子截止日不得晚于 as_of
    for key, f in snap["factors"].items():
        if f.get("as_of"):
            assert date.fromisoformat(f["as_of"]) <= date(2026, 11, 6), key


def test_snapshot_ignores_future_rows(fund_dir: Path) -> None:
    """在 as_of 之后追加异常数据，快照不得使用。"""
    snap_before = build_snapshot(as_of=date(2026, 11, 6), fund_dir=fund_dir, fetch=False)
    spot = pd.read_csv(fund_dir / "spot_complex.csv", encoding="utf-8-sig")
    fut = spot[spot["symbol"] == "M"].tail(1).copy()
    fut["date"] = date(2026, 12, 31)
    fut["spot_price"] = 99999.0
    pd.concat([spot, fut], ignore_index=True).to_csv(
        fund_dir / "spot_complex.csv", index=False, encoding="utf-8-sig"
    )
    snap_after = build_snapshot(as_of=date(2026, 11, 6), fund_dir=fund_dir, fetch=False)
    assert snap_after["factors"]["basis"]["value"] == snap_before["factors"]["basis"]["value"]
    assert snap_after["factors"]["oil_meal_ratio"]["value"] == snap_before["factors"]["oil_meal_ratio"]["value"]


def test_render_and_write(fund_dir: Path, tmp_path: Path) -> None:
    snap = build_snapshot(as_of=date(2026, 11, 6), fund_dir=fund_dir, fetch=False)
    md = render_markdown(snap)
    assert "豆粕基本面仪表盘" in md
    assert "风险提示" in md
    assert "防未来函数" in md
    assert "不改变四类信号" in md

    p1 = write_snapshot(snap, out_dir=tmp_path)
    p2 = write_markdown(snap, out_dir=tmp_path)
    assert p1.exists() and p1.name == "fundamentals_snapshot.json"
    assert p2.exists() and "2026-11-06" in p2.name


def test_spot_cache_keeps_multiple_symbols(fund_dir: Path) -> None:
    spot = pd.read_csv(fund_dir / "spot_complex.csv", encoding="utf-8-sig")
    assert spot.groupby("date")["symbol"].nunique().max() == 5
