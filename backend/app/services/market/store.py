"""本地行情库：Parquet 落盘 + JSON 清单。

解决的问题
----------
1. **可复现**：回测读本地数据，上游接口改版 / 限流不会再改变历史回测结果；
2. **快**：本地读取毫秒级，不消耗上游配额；
3. **可增量**：重复入库按时间去重合并，支持逐日补数据。

目录结构：
    data/store/{market}/{symbol}/{period}/{adjust}.parquet
    data/store/manifest.json
"""

from __future__ import annotations

import contextlib
import json
import math
import sqlite3
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from app.core.logging import logger
from app.schemas.market import KlineBar, MarketKey, Period
from app.services.market.trading_calendar import daily_data_state

DAILY_PERIODS = {Period.D1, Period.W1, Period.MON1}
ADJUSTMENTS = {"none", "qfq", "hfq"}
#: 旧版本 manifest 没有记录复权方式。迁移时保留为 unknown，避免把旧数据
#: 静默解释成某一个复权口径。
LEGACY_ADJUSTMENT = "unknown"


def normalize_adjust(adjust: str) -> str:
    """校验并规范化可写入的复权方式。"""
    value = str(adjust or "none").strip().lower()
    if value not in ADJUSTMENTS:
        raise ValueError(f"不支持的复权方式：{adjust}")
    return value


def stored_adjust(adjust: str) -> str:
    """规范化本地库读取键；额外允许迁移后的 unknown。"""
    value = str(adjust or LEGACY_ADJUSTMENT).strip().lower()
    if value not in ADJUSTMENTS and value != LEGACY_ADJUSTMENT:
        raise ValueError(f"不支持的复权方式：{adjust}")
    return value


def default_adjust(market: MarketKey | str) -> str:
    """新入库数据的默认复权口径：股票类前复权，其余不复权。"""
    key = MarketKey(market)
    return "qfq" if key in (MarketKey.A_SHARE, MarketKey.US_STOCK, MarketKey.HK_STOCK) else "none"


@dataclass(slots=True)
class SeriesInfo:
    """一条已入库的行情序列。"""

    market: str
    symbol: str
    period: str
    adjust: str
    rows: int
    start: str
    end: str
    source: str
    updated_at: str
    size_bytes: int = 0
    #: 最近一次从上游全量校准的时间；增量入库会保留旧值。
    full_refreshed_at: str = ""
    revision: int = 0
    validated_at: str = ""

    @property
    def key(self) -> str:
        return f"{self.market}/{self.symbol}/{self.period}/{self.adjust}"


class LocalDataStore:
    """线程安全的本地行情库（Parquet 数据文件 + SQLite 元数据索引，单行 O(1) 更新）。"""

    def __init__(
        self,
        root: Path,
        *,
        daily_staleness_days: int = 5,
        intraday_staleness_hours: float = 48.0,
    ) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.root / "manifest.json"
        self.manifest_db_path = self.root / "manifest.db"
        self.daily_staleness_days = daily_staleness_days
        self.intraday_staleness_hours = intraday_staleness_hours
        self._lock = threading.RLock()
        self._conn = self._open_manifest_db()
        self._manifest: dict[str, dict[str, object]] = self._load_manifest()

    def _open_manifest_db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.manifest_db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS store_series (
                series_key TEXT PRIMARY KEY,
                market TEXT NOT NULL,
                symbol TEXT NOT NULL,
                period TEXT NOT NULL,
                adjust TEXT NOT NULL,
                rows INTEGER NOT NULL,
                start TEXT NOT NULL,
                end TEXT NOT NULL,
                source TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                size_bytes INTEGER NOT NULL DEFAULT 0,
                full_refreshed_at TEXT NOT NULL DEFAULT '',
                revision INTEGER NOT NULL DEFAULT 0,
                validated_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS ix_store_series_lookup "
            "ON store_series (market, period, symbol, adjust)"
        )
        conn.commit()
        return conn

    def close(self) -> None:
        with self._lock, contextlib.suppress(Exception):
            self._conn.close()

    # ------------------------------------------------------------------ 路径
    @staticmethod
    def _safe(symbol: str) -> str:
        return symbol.replace("/", "_").replace("\\", "_").replace(" ", "_")

    def path_for(
        self,
        market: MarketKey | str,
        symbol: str,
        period: Period | str,
        adjust: str,
    ) -> Path:
        market_key = MarketKey(market).value if not isinstance(market, str) else market
        period_key = Period(period).value if not isinstance(period, str) else period
        adjust_key = stored_adjust(adjust)
        symbol_key = self._safe(symbol.upper() if market_key != "metals" else symbol)
        return self.root / market_key / symbol_key / period_key / f"{adjust_key}.parquet"

    def _legacy_path_for(
        self,
        market: MarketKey | str,
        symbol: str,
        period: Period | str,
    ) -> Path:
        """旧版本的 market/symbol/period.parquet 路径，仅用于自动迁移。"""
        market_key = MarketKey(market).value if not isinstance(market, str) else market
        period_key = Period(period).value if not isinstance(period, str) else period
        symbol_key = self._safe(symbol.upper() if market_key != "metals" else symbol)
        return self.root / market_key / symbol_key / f"{period_key}.parquet"

    @staticmethod
    def _key(
        market: MarketKey | str,
        symbol: str,
        period: Period | str,
        adjust: str,
    ) -> str:
        market_key = MarketKey(market).value if not isinstance(market, str) else market
        period_key = Period(period).value if not isinstance(period, str) else period
        return f"{market_key}/{symbol}/{period_key}/{stored_adjust(adjust)}"

    # ------------------------------------------------------------------ 清单
    def _upsert_row(self, key: str, item: dict[str, object]) -> None:
        self._conn.execute(
            """
            INSERT INTO store_series (
                series_key, market, symbol, period, adjust, rows, start, end,
                source, updated_at, size_bytes, full_refreshed_at, revision, validated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(series_key) DO UPDATE SET
                market=excluded.market,
                symbol=excluded.symbol,
                period=excluded.period,
                adjust=excluded.adjust,
                rows=excluded.rows,
                start=excluded.start,
                end=excluded.end,
                source=excluded.source,
                updated_at=excluded.updated_at,
                size_bytes=excluded.size_bytes,
                full_refreshed_at=excluded.full_refreshed_at,
                revision=excluded.revision,
                validated_at=excluded.validated_at
            """,
            (
                key,
                str(item.get("market") or ""),
                str(item.get("symbol") or ""),
                str(item.get("period") or ""),
                str(item.get("adjust") or LEGACY_ADJUSTMENT),
                int(item.get("rows") or 0),
                str(item.get("start") or ""),
                str(item.get("end") or ""),
                str(item.get("source") or ""),
                str(item.get("updated_at") or ""),
                int(item.get("size_bytes") or 0),
                str(item.get("full_refreshed_at") or ""),
                int(item.get("revision") or 0),
                str(item.get("validated_at") or ""),
            ),
        )

    def _load_manifest_from_db(self) -> dict[str, dict[str, object]]:
        rows = self._conn.execute("SELECT * FROM store_series").fetchall()
        data: dict[str, dict[str, object]] = {}
        for row in rows:
            item = {
                "market": row["market"],
                "symbol": row["symbol"],
                "period": row["period"],
                "adjust": row["adjust"],
                "rows": int(row["rows"]),
                "start": row["start"],
                "end": row["end"],
                "source": row["source"],
                "updated_at": row["updated_at"],
                "size_bytes": int(row["size_bytes"]),
                "full_refreshed_at": row["full_refreshed_at"],
                "revision": int(row["revision"]),
                "validated_at": row["validated_at"],
            }
            data[str(row["series_key"])] = item
        return data

    def _load_manifest(self) -> dict[str, dict[str, object]]:
        if not self.manifest_path.exists():
            return self._load_manifest_from_db()
        try:
            raw = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - 清单损坏不应阻塞服务启动
            logger.warning("本地行情清单损坏，已跳过 JSON 迁移：{}", exc)
            return self._load_manifest_from_db()
        if not isinstance(raw, dict):
            return self._load_manifest_from_db()

        migrated: dict[str, dict[str, object]] = {}
        for _old_key, value in raw.items():
            if not isinstance(value, dict):
                continue
            item = dict(value)
            try:
                market = str(item["market"])
                symbol = str(item["symbol"])
                period = str(item["period"])
            except KeyError:
                continue

            adjust = str(item.get("adjust") or LEGACY_ADJUSTMENT).strip().lower()
            if adjust not in ADJUSTMENTS and adjust != LEGACY_ADJUSTMENT:
                adjust = LEGACY_ADJUSTMENT
            item["adjust"] = adjust

            # 旧版只有 .../{period}.parquet。移动到 unknown 分区而不是直接
            # 认定成 none/qfq/hfq；后者会让页面和回测拿到错误口径。
            legacy_path = self._legacy_path_for(market, symbol, period)
            target_path = self.path_for(market, symbol, period, adjust)
            if legacy_path.exists() and not target_path.exists():
                target_path.parent.mkdir(parents=True, exist_ok=True)
                legacy_path.replace(target_path)
            if target_path.exists():
                item["size_bytes"] = target_path.stat().st_size

            new_key = self._key(market, symbol, period, adjust)
            migrated[new_key] = item

        with self._conn:
            self._conn.execute("DELETE FROM store_series")
            for key, item in migrated.items():
                self._upsert_row(key, item)
        try:
            backup = self.manifest_path.with_suffix(".json.migrated")
            self.manifest_path.replace(backup)
        except OSError as exc:
            logger.debug("归档旧 manifest.json 失败（可忽略）：{}", exc)
        logger.info("本地行情清单已迁移至 SQLite（{} 条序列）：{}", len(migrated), self.manifest_db_path)
        return self._load_manifest_from_db()

    def _save_manifest(self) -> None:
        """兼容方法：将当前内存清单同步写入 SQLite。"""
        with self._conn:
            self._conn.execute("DELETE FROM store_series")
            for key, item in self._manifest.items():
                self._upsert_row(key, item)

    def info(self) -> list[SeriesInfo]:
        with self._lock:
            items = []
            for value in self._manifest.values():
                try:
                    items.append(SeriesInfo(**value))  # type: ignore[arg-type]
                except TypeError:
                    continue
            return sorted(
                items,
                key=lambda item: (item.market, item.period, item.symbol, item.adjust),
            )

    def series(
        self,
        market: MarketKey | str,
        symbol: str,
        period: Period | str,
        adjust: str,
    ) -> SeriesInfo | None:
        with self._lock:
            raw = self._manifest.get(self._key(market, symbol, period, adjust))
            return SeriesInfo(**raw) if raw else None  # type: ignore[arg-type]

    def clear(
        self,
        market: MarketKey | str | None = None,
        symbol: str | None = None,
        adjust: str | None = None,
    ) -> int:
        """删除本地数据；给 market/symbol/adjust 时只删对应范围。"""
        with self._lock:
            removed_keys: list[str] = []
            for key in list(self._manifest):
                item = SeriesInfo(**self._manifest[key])  # type: ignore[arg-type]
                if market and item.market != (MarketKey(market).value if not isinstance(market, str) else market):
                    continue
                if symbol and item.symbol != symbol:
                    continue
                if adjust and item.adjust != stored_adjust(adjust):
                    continue
                path = self.path_for(item.market, item.symbol, item.period, item.adjust)
                path.unlink(missing_ok=True)
                self._manifest.pop(key, None)
                removed_keys.append(key)
            if removed_keys:
                with self._conn:
                    self._conn.executemany(
                        "DELETE FROM store_series WHERE series_key = ?",
                        [(k,) for k in removed_keys],
                    )
            return len(removed_keys)

    def stats(self) -> dict[str, object]:
        items = self.info()
        return {
            "enabled": True,
            "root": str(self.root),
            "manifest_backend": "sqlite",
            "series": len(items),
            "rows": sum(item.rows for item in items),
            "size_bytes": sum(item.size_bytes for item in items),
            "markets": sorted({item.market for item in items}),
            "adjustments": {
                adjust: sum(1 for item in items if item.adjust == adjust)
                for adjust in sorted({item.adjust for item in items})
            },
            "updated_at": max((item.updated_at for item in items), default=""),
        }

    # ------------------------------------------------------------------ 新鲜度
    def is_fresh(
        self,
        market: MarketKey | str,
        symbol: str,
        period: Period | str,
        adjust: str,
    ) -> bool:
        item = self.series(market, symbol, period, adjust)
        if item is None or not item.end:
            return False
        try:
            last = datetime.fromisoformat(item.end)
        except ValueError:
            return False
        period_key = Period(period) if not isinstance(period, Period) else period
        now = datetime.now()
        if period_key is Period.D1:
            state = daily_data_state(market, item.end)
            if state != "unknown":
                return state == "current"
            deadline = now - timedelta(days=self.daily_staleness_days)
            return last >= deadline
        if period_key in DAILY_PERIODS:
            deadline = now - timedelta(days=self.daily_staleness_days)
            # 数据本身可能只到上一个交易日，因此用「数据末尾」判断
            return last >= deadline
        return last >= now - timedelta(hours=self.intraday_staleness_hours)

    # ------------------------------------------------------------------ 读写
    def write(
        self,
        market: MarketKey | str,
        symbol: str,
        period: Period | str,
        bars: list[KlineBar],
        source: str,
        adjust: str,
        *,
        full_refresh: bool = False,
    ) -> SeriesInfo:
        """写入并合并（按时间去重、保留最新一笔），返回更新后的序列信息。"""
        normalized = validate_bars(bars)
        adjust_key = normalize_adjust(adjust)
        key = self._key(market, symbol, period, adjust_key)
        with self._lock:
            previous = self._manifest.get(key) or {}
            fresh = pd.DataFrame([bar.model_dump() for bar in normalized])
            fresh["time"] = fresh["time"].astype(str)
            path = self.path_for(market, symbol, period, adjust_key)
            if path.exists():
                try:
                    existing = pd.read_parquet(path)
                    merged = pd.concat([existing, fresh], ignore_index=True)
                except Exception as exc:  # noqa: BLE001 - 文件损坏则整体覆盖
                    logger.warning("本地文件 {} 读取失败，将覆盖写入：{}", path.name, exc)
                    merged = fresh
            else:
                merged = fresh

            changed = not path.exists()
            merged = (
                merged.drop_duplicates(subset=["time"], keep="last")
                .sort_values("time")
                .reset_index(drop=True)
            )
            if path.exists():
                try:
                    changed = changed or not merged.equals(existing.reset_index(drop=True))
                except (NameError, AttributeError):
                    changed = True
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".parquet.tmp")
            merged.to_parquet(tmp, index=False)
            tmp.replace(path)

            item = SeriesInfo(
                market=MarketKey(market).value if not isinstance(market, str) else market,
                symbol=symbol,
                period=Period(period).value if not isinstance(period, str) else period,
                adjust=adjust_key,
                rows=len(merged),
                start=str(merged["time"].iloc[0]),
                end=str(merged["time"].iloc[-1]),
                source=source,
                updated_at=datetime.now().isoformat(timespec="seconds"),
                size_bytes=path.stat().st_size,
                full_refreshed_at=(
                    datetime.now().isoformat(timespec="seconds")
                    if full_refresh
                    else str(previous.get("full_refreshed_at") or "")
                ),
                revision=int(previous.get("revision") or 0) + (1 if changed else 0),
                validated_at=datetime.now().isoformat(timespec="seconds"),
            )
            payload = asdict(item)
            self._manifest[key] = payload
            with self._conn:
                self._upsert_row(key, payload)
            return item

    def read(
        self,
        market: MarketKey | str,
        symbol: str,
        period: Period | str,
        adjust: str,
        *,
        start: str | None = None,
        end: str | None = None,
        limit: int | None = None,
    ) -> list[KlineBar] | None:
        """读取本地 K 线；不存在返回 None。"""
        path = self.path_for(market, symbol, period, adjust)
        if not path.exists():
            return None
        with self._lock:
            try:
                frame = pd.read_parquet(path)
            except Exception as exc:  # noqa: BLE001
                logger.warning("读取本地行情失败 {}：{}", path, exc)
                return None
        if frame.empty:
            return None

        if start:
            frame = frame[frame["time"].astype(str) >= _norm(start)]
        if end:
            frame = frame[frame["time"].astype(str) <= _norm(end, upper=True)]
        if limit:
            frame = frame.tail(limit)
        if frame.empty:
            return None
        return [KlineBar(**record) for record in frame.to_dict("records")]


def _norm(value: str, *, upper: bool = False) -> str:
    """把 2026-09-18 / 2026-09-18 15:00 统一成可与 ISO 字符串比较的下界/上界。"""
    text = value.strip().replace(" ", "T")
    if len(text) <= 10:
        return f"{text}T23:59" if upper else f"{text}T00:00"
    return text


class DataQualityError(ValueError):
    """上游 K 线未通过本地入库校验。"""


def validate_bars(bars: list[KlineBar]) -> list[KlineBar]:
    """校验并按时间去重排序；坏数据必须在覆盖本地文件前被拒绝。"""
    if not bars:
        raise DataQualityError("没有可入库的 K 线")

    by_time: dict[str, KlineBar] = {}
    for index, bar in enumerate(bars):
        try:
            datetime.fromisoformat(str(bar.time).replace(" ", "T"))
        except ValueError as exc:
            raise DataQualityError(f"第 {index + 1} 根 K 线时间无效：{bar.time}") from exc

        numeric = {
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": bar.volume,
            "amount": bar.amount,
            "open_interest": bar.open_interest,
        }
        for name, value in numeric.items():
            if not math.isfinite(float(value)):
                raise DataQualityError(f"{bar.time} 的 {name} 不是有限数值")

        high = float(bar.high)
        low = float(bar.low)
        open_price = float(bar.open)
        close = float(bar.close)
        tolerance = 1e-8
        if high + tolerance < low:
            raise DataQualityError(f"{bar.time} 的最高价低于最低价")
        if high + tolerance < max(open_price, close):
            raise DataQualityError(f"{bar.time} 的最高价低于开盘价或收盘价")
        if low - tolerance > min(open_price, close):
            raise DataQualityError(f"{bar.time} 的最低价高于开盘价或收盘价")
        if bar.volume < 0 or bar.amount < 0 or bar.open_interest < 0:
            raise DataQualityError(f"{bar.time} 的成交量 / 成交额 / 持仓量不能为负")

        previous = by_time.get(bar.time)
        if previous is not None and previous.model_dump() != bar.model_dump():
            raise DataQualityError(f"{bar.time} 存在内容冲突的重复 K 线")
        by_time[bar.time] = bar

    return [by_time[key] for key in sorted(by_time)]


_store: LocalDataStore | None = None


def get_store() -> LocalDataStore:
    """全局本地库实例（路径变化时自动重建）。"""
    global _store
    from app.core.config import settings  # noqa: PLC0415

    root = settings.store_path
    if _store is None or _store.root != root:
        _store = LocalDataStore(
            root,
            daily_staleness_days=settings.store_daily_staleness_days,
            intraday_staleness_hours=settings.store_intraday_staleness_hours,
        )
    return _store


def reset_store() -> None:
    global _store
    if _store is not None:
        _store.close()
    _store = None
