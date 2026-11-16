"""策略候选池与板块元数据。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.config import DATA_DIR
from app.schemas.market import MarketKey
from app.services.market.catalog import find_symbol

UNIVERSE_FILE = DATA_DIR / "cache" / "research_universe.json"


def load_universe_file(path: Path | None = None) -> dict[str, Any]:
    target = Path(path or UNIVERSE_FILE)
    if not target.exists():
        return {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def save_universe_file(payload: dict[str, Any], path: Path | None = None) -> Path:
    target = Path(path or UNIVERSE_FILE)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)
    return target


def symbol_metadata(symbol: str, payload: dict[str, Any] | None = None) -> dict[str, str]:
    data = payload or load_universe_file()
    item = (data.get("metadata") or {}).get(symbol) or {}
    known = find_symbol(MarketKey.A_SHARE, symbol)
    return {
        "symbol": symbol,
        "name": str(item.get("name") or (known.name if known else symbol)),
        "sector": str(item.get("sector") or (known.industry if known and known.industry else "未知板块")),
    }


def all_symbols(payload: dict[str, Any] | None = None) -> list[str]:
    data = payload or load_universe_file()
    return list((data.get("metadata") or {}).keys())
