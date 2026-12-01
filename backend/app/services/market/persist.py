"""把最重的行情快照落盘，服务重启后先返回上一份数据。

「A 股全景」一次取数要几秒到十几秒，而服务重启后内存缓存是空的：这段时间内
打开页面的用户只能干等。这里在每次算完快照后顺手写一份 JSON，启动时再把它塞回
内存缓存并标记为「已过期」——首个请求立刻拿到上一份数据（页面上有数据时间标签），
同时后台按正常流程刷新，用户不需要对着转圈等取数。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.logging import logger

#: A 股全景的落盘文件名
OVERVIEW_FILE = "ashare_overview.json"
#: 各市场情绪落盘的目录名
SENTIMENT_DIR = "sentiment"
#: 落盘快照的格式版本，结构变化时旧文件会被忽略
_FORMAT = 1


def _enabled() -> bool:
    return bool(settings.snapshot_persist_enabled) and settings.data_mode != "sim"


def _root() -> Path:
    return settings.data_dir / "cache"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """原子写：先写临时文件再替换，避免半截文件被读进内存。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    envelope = {"format": _FORMAT, "saved_at": time.time(), "payload": payload}
    tmp.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, max_age_hours: float) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 缓存文件损坏时当作没有
        logger.debug("读取本地行情快照失败 {}：{}", path, exc)
        return None
    if not isinstance(envelope, dict) or envelope.get("format") != _FORMAT:
        return None
    payload = envelope.get("payload")
    if not isinstance(payload, dict) or not payload:
        return None
    saved_at = float(envelope.get("saved_at") or 0.0)
    if max_age_hours > 0 and time.time() - saved_at > max_age_hours * 3600:
        return None
    return payload


def _max_age() -> float:
    return float(settings.snapshot_persist_max_age_hours)


def overview_path() -> Path:
    return _root() / OVERVIEW_FILE


def sentiment_path(market: str) -> Path:
    return _root() / SENTIMENT_DIR / f"{market}.json"


def save_overview(payload: dict[str, Any]) -> None:
    if not _enabled():
        return
    # 整体失败的空壳不值得留到下次启动：否则重启后首屏又先展示一屏「本次未取到」
    if not payload.get("indices") and not (payload.get("limit_up") or {}).get("items"):
        return
    try:
        _write_json(overview_path(), payload)
    except Exception as exc:  # noqa: BLE001 - 落盘失败不影响接口返回
        logger.debug("写入 A 股全景快照失败：{}", exc)


def load_overview() -> dict[str, Any] | None:
    if not _enabled():
        return None
    return _read_json(overview_path(), _max_age())


def save_sentiment(market: str, payload: dict[str, Any]) -> None:
    # 「本次未取到数据」的空壳不值得留到下次启动展示
    if not _enabled() or payload.get("scope") == "unavailable":
        return
    try:
        _write_json(sentiment_path(market), payload)
    except Exception as exc:  # noqa: BLE001
        logger.debug("写入 {} 情绪快照失败：{}", market, exc)


def load_sentiment(market: str) -> dict[str, Any] | None:
    if not _enabled():
        return None
    return _read_json(sentiment_path(market), _max_age())


def seed_cache() -> dict[str, str]:
    """把落盘快照塞回内存缓存（记为已过期，命中后立刻返回并触发后台刷新）。"""
    from app.core.cache import cache  # noqa: PLC0415 - 避免与缓存模块循环导入
    from app.services.market.ashare import _SNAPSHOT_KEY  # noqa: PLC0415
    from app.services.market.sentiment import sentiment_cache_key  # noqa: PLC0415

    seeded: dict[str, str] = {}
    window = max(60.0, float(settings.snapshot_persist_max_age_hours) * 3600)
    overview = load_overview()
    if overview is not None:
        cache.set(_SNAPSHOT_KEY, overview, -1, stale_ttl=window)
        seeded["ashare.overview"] = str(overview.get("as_of") or "")
    for name in settings.sync_markets:
        payload = load_sentiment(name)
        if payload is None:
            continue
        cache.set(sentiment_cache_key(name), payload, -1, stale_ttl=window)
        seeded[f"sentiment.{name}"] = str(payload.get("as_of") or "")
    if seeded:
        logger.info("已载入上次的行情快照，首屏先展示这组数据：{}", seeded)
    return seeded
