"""生猪期货行情数据：日线主连 / 真实合约下载与本地缓存。"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

LOG = logging.getLogger(__name__)

TZ = "Asia/Shanghai"
DAILY_COLS = ["date", "open", "high", "low", "close", "volume", "hold", "settle"]
SINA_COL_MAP = {
    "日期": "date",
    "开盘价": "open",
    "最高价": "high",
    "最低价": "low",
    "收盘价": "close",
    "成交量": "volume",
    "持仓量": "hold",
    "动态结算价": "settle",
    "结算价": "settle",
}


def now_cn() -> datetime:
    return datetime.now().astimezone()


def normalize_daily(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=DAILY_COLS)
    out = df.rename(columns={k: v for k, v in SINA_COL_MAP.items() if k in df.columns}).copy()
    if "date" not in out.columns:
        raise ValueError("日线数据缺少 date 列")
    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    for col in DAILY_COLS[1:]:
        if col not in out.columns:
            out[col] = np.nan
        out[col] = pd.to_numeric(out[col], errors="coerce")
    out = out.dropna(subset=["date", "open", "high", "low", "close"])
    out = out[out["close"] > 0].copy()
    out["date"] = out["date"].dt.strftime("%Y-%m-%d")
    return (
        out[DAILY_COLS]
        .sort_values("date")
        .drop_duplicates(subset="date", keep="last")
        .reset_index(drop=True)
    )


def load_daily_csv(path: str | Path) -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=DAILY_COLS)
    return normalize_daily(pd.read_csv(p))


def save_daily_csv(df: pd.DataFrame, path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(p, index=False, encoding="utf-8")


def retry_call(fn, *, attempts: int = 3, delay: float = 2.0, desc: str = ""):
    last: Exception | None = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last = exc
            LOG.warning("%s 第 %d 次失败：%s", desc or "请求", i + 1, exc)
            if i < attempts - 1:
                time.sleep(delay * (i + 1))
    raise last  # type: ignore[misc]


def fetch_sina_main(symbol: str = "LH0") -> pd.DataFrame:
    import akshare as ak

    def _fetch():
        raw = ak.futures_main_sina(symbol=symbol.upper())
        if raw is None or len(raw) == 0:
            raise RuntimeError(f"{symbol} 返回空数据")
        return normalize_daily(raw)

    return retry_call(_fetch, attempts=3, desc=f"{symbol} 主连日线")


def fetch_contract(code: str, cache_dir: str | Path, force: bool = False) -> pd.DataFrame:
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{code}.csv"
    if path.exists() and not force:
        df = normalize_daily(pd.read_csv(path))
        if len(df):
            return df

    import akshare as ak

    def _fetch():
        raw = ak.futures_zh_daily_sina(symbol=code)
        if raw is None or len(raw) == 0:
            raise RuntimeError(f"{code} 返回空数据")
        return normalize_daily(raw)

    try:
        df = retry_call(_fetch, attempts=2, desc=f"{code} 合约日线")
    except Exception as exc:  # noqa: BLE001
        LOG.warning("下载合约 %s 失败：%s", code, exc)
        return pd.DataFrame(columns=DAILY_COLS)
    save_daily_csv(df, path)
    return df
