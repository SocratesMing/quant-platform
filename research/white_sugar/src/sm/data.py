"""行情数据层：日线 / 5 分钟线 / 跨品种数据的读取、刷新与盘中合成。

数据源：
    - 主数据：新浪期货主连日线（akshare.futures_main_sina），本地 CSV 缓存；
    - 盘中：新浪期货主连 5 分钟线（akshare.futures_zh_minute_sina），本地 CSV 缓存；
    - 跨品种：棉花 CF0、玉米 C0、淀粉 CS0 主连日线（供 ML 特征使用）。

约定：
    - 日线 DataFrame 列：date(YYYY-MM-DD, str), open, high, low, close, volume, hold, settle
    - 数据按日期升序、去重；价格为元/吨，volume/hold 为手。
    - 盘中 5 分钟线列：datetime(Timestamp), open, high, low, close, volume, hold
    - 夜盘归属下一交易日（21:00 之后的 bar 计入下一个交易日）。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .config import get, load_config, project_path

LOG = logging.getLogger(__name__)

TZ = ZoneInfo("Asia/Shanghai")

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
MINUTE_COL_MAP = {
    "datetime": "datetime",
    "日期": "datetime",
    "开盘价": "open",
    "最高价": "high",
    "最低价": "low",
    "收盘价": "close",
    "成交量": "volume",
    "持仓量": "hold",
    "持仓": "hold",
}


# ------------------------------------------------------------------ 基础工具
def now_cn() -> datetime:
    return datetime.now(TZ)


def normalize_daily(df: pd.DataFrame) -> pd.DataFrame:
    """统一日线列名 / 类型 / 排序 / 去重。"""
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
    out = (
        out[DAILY_COLS]
        .sort_values("date")
        .drop_duplicates(subset="date", keep="last")
        .reset_index(drop=True)
    )
    # 成交量为 0 的节假日异常行剔除
    out = out[out["volume"].fillna(0) >= 0]
    return out


def load_daily_csv(path: str | Path) -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=DAILY_COLS)
    df = pd.read_csv(p)
    return normalize_daily(df)


def save_daily_csv(df: pd.DataFrame, path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(p, index=False, encoding="utf-8")


def data_status(df: pd.DataFrame, name: str = "SR0") -> dict[str, Any]:
    """数据健康度摘要（报告用）。"""
    if df is None or len(df) == 0:
        return {"name": name, "rows": 0, "start": None, "end": None, "ok": False}
    dates = pd.to_datetime(df["date"])
    gaps = dates.diff().dt.days
    big_gaps = int((gaps > 10).sum())
    return {
        "name": name,
        "rows": int(len(df)),
        "start": df["date"].iloc[0],
        "end": df["date"].iloc[-1],
        "last_close": float(df["close"].iloc[-1]),
        "big_gaps": big_gaps,
        "ok": len(df) >= 300,
    }


# ------------------------------------------------------------------ 远程拉取
def _ak():
    try:
        import akshare as ak
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("缺少 akshare，请先 pip install akshare") from exc
    return ak


def _retry_call(fn, *, attempts: int = 3, delay: float = 2.0, desc: str = ""):
    """新浪接口偶发 SSL/连接中断，做有限重试。"""
    import time

    last_exc: Exception | None = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            LOG.warning("%s 第 %d 次失败：%s", desc or "请求", i + 1, exc)
            if i < attempts - 1:
                time.sleep(delay * (i + 1))
    raise last_exc  # type: ignore[misc]


def fetch_sina_main(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    """拉取新浪期货主连日线（start/end 为 YYYYMMDD）。

    主接口 futures_main_sina 失败时回退到 futures_zh_daily_sina（全量历史再裁剪）。
    """
    ak = _ak()
    sym = symbol.upper()
    start = start_date.replace("-", "")
    end = end_date.replace("-", "")

    def _primary() -> pd.DataFrame:
        raw = ak.futures_main_sina(symbol=sym, start_date=start, end_date=end)
        if raw is None or len(raw) == 0:
            raise RuntimeError("futures_main_sina 返回空数据")
        return normalize_daily(raw)

    try:
        return _retry_call(_primary, attempts=3, delay=2.0, desc=f"{sym} 日线")
    except Exception as exc:  # noqa: BLE001 - 回退到备用日线接口
        LOG.warning("%s 主接口失败，回退 futures_zh_daily_sina：%s", sym, exc)

    def _fallback() -> pd.DataFrame:
        raw = ak.futures_zh_daily_sina(symbol=sym)
        if raw is None or len(raw) == 0:
            raise RuntimeError("futures_zh_daily_sina 返回空数据")
        df = normalize_daily(raw)
        keep = (df["date"] >= pd.Timestamp(start).strftime("%Y-%m-%d")) & (
            df["date"] <= pd.Timestamp(end).strftime("%Y-%m-%d")
        )
        return df[keep].reset_index(drop=True)

    return _retry_call(_fallback, attempts=2, delay=2.0, desc=f"{sym} 备用日线")


def fetch_sina_5m(symbol: str = "SR0") -> pd.DataFrame:
    """拉取新浪期货主连 5 分钟线。"""
    ak = _ak()
    raw = _retry_call(
        lambda: ak.futures_zh_minute_sina(symbol=symbol.upper(), period="5"),
        attempts=3,
        delay=2.0,
        desc=f"{symbol} 5分钟线",
    )
    if raw is None or len(raw) == 0:
        return pd.DataFrame(columns=["datetime", "open", "high", "low", "close", "volume", "hold"])
    raw = raw.rename(columns={k: v for k, v in MINUTE_COL_MAP.items() if k in raw.columns})
    raw["datetime"] = pd.to_datetime(raw["datetime"], errors="coerce")
    for col in ["open", "high", "low", "close", "volume", "hold"]:
        if col not in raw.columns:
            raw[col] = np.nan
        raw[col] = pd.to_numeric(raw[col], errors="coerce")
    raw = (
        raw.dropna(subset=["datetime", "open", "high", "low", "close"])
        .sort_values("datetime")
        .drop_duplicates(subset="datetime", keep="last")
        .reset_index(drop=True)
    )
    return raw[["datetime", "open", "high", "low", "close", "volume", "hold"]]


# ------------------------------------------------------------------ 刷新 / 合并
def refresh_daily(
    symbol: str,
    path: str | Path,
    lookback_days: int = 15,
    end_date: str | None = None,
    fetch_start: str | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """刷新本地日线 CSV：拉取最近一段并与本地合并。返回 (df, 刷新信息)。"""
    local = load_daily_csv(path)
    end = (end_date or now_cn().strftime("%Y-%m-%d")).replace("/", "-")
    if len(local):
        last = pd.Timestamp(local["date"].iloc[-1])
    else:
        last = pd.Timestamp(fetch_start or "2005-01-01")
    start = (last - timedelta(days=lookback_days)).strftime("%Y%m%d")
    info: dict[str, Any] = {"symbol": symbol, "ok": False, "added": 0, "error": None,
                            "local_last": local["date"].iloc[-1] if len(local) else None}
    try:
        new = fetch_sina_main(symbol, start, end.replace("-", ""))
        if len(new):
            before = len(local)
            # 以本地已有数据为优先（keep first），只用远程补新日期
            merged = pd.concat([local, new], ignore_index=True).drop_duplicates(
                subset="date", keep="first"
            )
            merged = normalize_daily(merged)
            info["added"] = int(len(merged) - before)
            info["remote_rows"] = int(len(new))
            save_daily_csv(merged, path)
            local = merged
            info["ok"] = True
        else:
            info["error"] = "远程返回空数据"
    except Exception as exc:  # noqa: BLE001 - 网络失败降级用本地缓存
        info["error"] = f"{type(exc).__name__}: {exc}"
        LOG.warning("刷新 %s 日线失败，使用本地缓存：%s", symbol, info["error"])
    info["rows"] = int(len(local))
    info["last"] = local["date"].iloc[-1] if len(local) else None
    return local, info


def refresh_5m(
    symbol: str, path: str | Path, end_date: str | None = None
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """刷新 5 分钟线缓存。"""
    cached = load_5m_cache(path)
    info: dict[str, Any] = {"ok": False, "error": None, "rows": int(len(cached)),
                            "local_last": None if len(cached) == 0 else str(cached["datetime"].iloc[-1])}
    try:
        new = fetch_sina_5m(symbol)
        if len(new):
            merged = pd.concat([cached, new], ignore_index=True) if len(cached) else new
            merged = (
                merged.dropna(subset=["datetime"])
                .sort_values("datetime")
                .drop_duplicates(subset="datetime", keep="last")
                .reset_index(drop=True)
            )
            merged = merged.tail(8000).reset_index(drop=True)
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            merged.to_csv(p, index=False, encoding="utf-8")
            cached = merged
            info["ok"] = True
        else:
            info["error"] = "远程返回空数据"
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"{type(exc).__name__}: {exc}"
        LOG.warning("刷新 %s 5 分钟线失败，使用本地缓存：%s", symbol, info["error"])
    info["rows"] = int(len(cached))
    info["last"] = None if len(cached) == 0 else str(cached["datetime"].iloc[-1])
    return cached, info


def load_5m_cache(path: str | Path) -> pd.DataFrame:
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=["datetime", "open", "high", "low", "close", "volume", "hold"])
    df = pd.read_csv(p)
    if "datetime" not in df.columns:
        return pd.DataFrame(columns=["datetime", "open", "high", "low", "close", "volume", "hold"])
    df["datetime"] = pd.to_datetime(df["datetime"], errors="coerce")
    for col in ["open", "high", "low", "close", "volume", "hold"]:
        if col not in df.columns:
            df[col] = np.nan
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return (
        df.dropna(subset=["datetime", "open", "high", "low", "close"])
        .sort_values("datetime")
        .drop_duplicates(subset="datetime", keep="last")
        .reset_index(drop=True)
    )


# ------------------------------------------------------------------ 盘中合成
def next_trading_day(day: str | pd.Timestamp, trading_dates: list[str] | None = None) -> str:
    """给定自然日，返回其所属交易日之后的下一个交易日（用于夜盘归属）。"""
    d = pd.Timestamp(day).normalize()
    if trading_dates:
        later = [x for x in trading_dates if pd.Timestamp(x) > d]
        if later:
            return later[0]
    nxt = d + pd.offsets.BDay(1)
    return nxt.strftime("%Y-%m-%d")


def assign_session_date(df5m: pd.DataFrame, daily: pd.DataFrame | None = None) -> pd.DataFrame:
    """给 5 分钟 bar 标注所属交易日：夜盘（>=20:00）归属下一交易日。"""
    if df5m is None or len(df5m) == 0:
        return df5m.copy()
    out = df5m.copy()
    trading_dates = None
    if daily is not None and len(daily):
        trading_dates = daily["date"].astype(str).tolist()
    session = []
    for ts in out["datetime"]:
        d = pd.Timestamp(ts).normalize()
        if pd.Timestamp(ts).hour >= 20:
            session.append(next_trading_day(d, trading_dates))
        else:
            session.append(d.strftime("%Y-%m-%d"))
    out["session_date"] = session
    return out


def _session_progress(cutoff: str) -> float:
    """截断时点在一整天交易时段中的进度（白糖：夜盘 21:00-23:00 + 日盘 09:00-15:00）。"""
    t = pd.Timestamp(f"2000-01-01 {cutoff}")
    minutes = t.hour * 60 + t.minute
    night = 120.0  # 21:00-23:00
    if minutes >= 21 * 60:
        elapsed = night
    elif minutes >= 13 * 60 + 30:
        elapsed = night + 150.0 + (minutes - (13 * 60 + 30))
    elif minutes >= 9 * 60:
        elapsed = night + min(150.0, minutes - 9 * 60)
    else:
        elapsed = 0.0
    return float(np.clip(elapsed / 360.0, 0.0, 1.0))


def intraday_bar(
    df5m: pd.DataFrame,
    session_date: str,
    cutoff: str = "14:45",
    daily: pd.DataFrame | None = None,
) -> dict[str, Any] | None:
    """把 5 分钟线合成某个交易日的「盘中日线」。

    用于收盘前（默认 14:45）生成信号：open=当日首根 bar 开盘，high/low=区间极值，
    close=cutoff 之前最后一根 5 分钟收盘价，volume=区间成交量之和。
    夜盘（前一自然日 21:00 之后）计入该交易日。

    成交量说明：新浪 5 分钟成交量偶有缺失，直接用 sum 会显著低估，因此当提供日线时，
    用「近 20 日成交量中位数 × 交易时段进度」估计当日累计成交量（报告会标注为估算）。
    """
    if df5m is None or len(df5m) == 0:
        return None
    df = assign_session_date(df5m, daily)
    cutoff_ts = pd.Timestamp(f"{session_date} {cutoff}")
    bars = df[(df["session_date"] == session_date) & (df["datetime"] <= cutoff_ts)]
    if len(bars) == 0:
        return None
    bars = bars.sort_values("datetime")
    vol_raw = float(bars["volume"].sum())
    vol = vol_raw
    vol_estimated = False
    if daily is not None and len(daily):
        recent = daily[daily["date"] < session_date]["volume"].tail(20)
        base = float(recent.median()) if len(recent) else vol_raw
        vol = base * _session_progress(cutoff)
        vol_estimated = True
    row = {
        "date": session_date,
        "open": float(bars["open"].iloc[0]),
        "high": float(bars["high"].max()),
        "low": float(bars["low"].min()),
        "close": float(bars["close"].iloc[-1]),
        "volume": round(vol, 0),
        "hold": float(bars["hold"].iloc[-1]) if not pd.isna(bars["hold"].iloc[-1]) else np.nan,
        "settle": np.nan,
        "_is_intraday": True,
        "_last_bar": str(bars["datetime"].iloc[-1]),
        "_bars": int(len(bars)),
        "_cutoff": cutoff,
        "_volume_raw": vol_raw,
        "_volume_estimated": vol_estimated,
    }
    return row


def append_provisional_bar(daily: pd.DataFrame, bar: dict[str, Any] | None) -> pd.DataFrame:
    """把盘中合成 bar 追加/替换到日线末尾（不修改原 df）。"""
    if not bar:
        return daily.copy()
    out = daily.copy()
    row = {k: bar.get(k, np.nan) for k in DAILY_COLS}
    if len(out) and str(out["date"].iloc[-1]) == str(row["date"]):
        out = out.iloc[:-1]
    out = pd.concat([out, pd.DataFrame([row])], ignore_index=True)
    return normalize_daily(out)


# ------------------------------------------------------------------ 统一加载
def load_all(
    cfg: dict[str, Any] | None = None,
    *,
    refresh: bool | None = None,
    refresh_cross: bool = False,
    intraday: bool = False,
    refresh_intraday: bool = True,
    end_date: str | None = None,
) -> dict[str, Any]:
    """加载日线 + 跨品种 +（可选）5 分钟线，返回统一字典。"""
    cfg = cfg or load_config()
    data_cfg = cfg["data"]
    mode = data_cfg.get("mode", "raw_main")
    continuous_path = project_path(data_cfg.get("continuous_csv", "data/raw/SR_continuous.csv"))
    daily_path = project_path(data_cfg["daily_csv"])
    do_refresh = data_cfg.get("refresh_on_daily_run", True) if refresh is None else refresh
    refresh_info: dict[str, Any] = {"daily": {"ok": False, "skipped": True}}
    if mode == "self_built_continuous":
        from .continuous import load_continuous, refresh_continuous

        daily = load_continuous(continuous_path)
        if do_refresh:
            daily, dinfo = refresh_continuous(cfg, end_date=end_date)
            refresh_info = {"daily": dinfo, "mode": mode}
        elif len(daily) == 0:
            daily = load_daily_csv(daily_path)
            refresh_info = {"daily": {"ok": False, "skipped": True, "note": "连续合约文件缺失，回退原始主连"}}
    else:
        daily = load_daily_csv(daily_path)
        if do_refresh:
            daily, dinfo = refresh_daily(
                cfg.get("symbol", "SR0"),
                daily_path,
                int(data_cfg.get("refresh_lookback_days", 15)),
                end_date=end_date,
            )
            refresh_info = {"daily": dinfo, "mode": mode}
    cross: dict[str, pd.DataFrame] = {}
    cross_info: dict[str, Any] = {}
    for code, rel in (data_cfg.get("cross_daily") or {}).items():
        p = project_path(rel)
        if refresh_cross or not p.exists():
            df, info = refresh_daily(code, p, int(data_cfg.get("refresh_lookback_days", 15)), end_date=end_date)
            cross_info[code] = info
        else:
            df = load_daily_csv(p)
        cross[code] = df
    intraday_df = pd.DataFrame(columns=["datetime", "open", "high", "low", "close", "volume", "hold"])
    intraday_info: dict[str, Any] = {"ok": False, "skipped": True}
    if intraday:
        ipath = project_path(data_cfg["intraday_5m_csv"])
        intraday_df = load_5m_cache(ipath)
        if refresh_intraday:
            intraday_df, intraday_info = refresh_5m(cfg.get("symbol", "SR0"), ipath, end_date=end_date)
        else:
            intraday_info = {"ok": len(intraday_df) > 0, "rows": int(len(intraday_df))}
    return {
        "daily": daily,
        "cross": cross,
        "intraday": intraday_df,
        "refresh": refresh_info,
        "cross_refresh": cross_info,
        "intraday_refresh": intraday_info,
        "status": data_status(daily, cfg.get("symbol", "SR0")),
        "cfg": cfg,
    }


def cross_feature_frame(
    base_dates: list[str], cross: dict[str, pd.DataFrame]
) -> pd.DataFrame:
    """把跨品种日线对齐到白糖交易日，返回可直接做特征的数据表。

    为避免未来函数：只做「按日期左连接 + 有限前向填充」，不会把未来值填到过去。
    """
    out = pd.DataFrame({"date": list(base_dates)})
    for code, df in (cross or {}).items():
        if df is None or len(df) == 0:
            continue
        sub = df[["date", "close", "volume", "hold"]].copy()
        sub = sub.rename(columns={c: f"{code.lower()}_{c}" for c in ["close", "volume", "hold"]})
        out = out.merge(sub, on="date", how="left")
        for c in [f"{code.lower()}_close", f"{code.lower()}_volume", f"{code.lower()}_hold"]:
            out[c] = pd.to_numeric(out[c], errors="coerce").ffill(limit=5)
    return out
