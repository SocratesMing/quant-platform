"""临时探针：确认几个备用接口在当前网络下是否可用，以及返回的列名。"""

from __future__ import annotations

import akshare as ak


def show(label: str, func, **kwargs) -> None:  # type: ignore[no-untyped-def]
    try:
        frame = func(**kwargs)
        print(f"[OK] {label}: rows={len(frame)} cols={list(frame.columns)[:10]}")
        print(frame.tail(2).to_string())
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] {label}: {type(exc).__name__}: {exc}")


show("stock_zh_a_daily sh600519", ak.stock_zh_a_daily, symbol="sh600519", adjust="qfq")
show("stock_hk_daily 00700", ak.stock_hk_daily, symbol="00700", adjust="qfq")
show("stock_us_daily AAPL", ak.stock_us_daily, symbol="AAPL", adjust="qfq")
show("fx_spot_quote", ak.fx_spot_quote)
show("currency_boc_sina 美元", ak.currency_boc_sina, symbol="美元", start_date="20260101", end_date="20260918")
