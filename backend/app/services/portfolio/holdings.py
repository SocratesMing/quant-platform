"""手工持仓表。

用户在 ``backend/data/portfolio_holdings.json`` 中维护自己的持仓，信号推送时
据此计算浮盈。字段约定：

- ``side``：``1`` 多头 / ``-1`` 空头 / ``0`` 空仓（只观察，不参与损益）。
- ``quantity``：股数。A 股 1 手 = 100 股，录入 "持有 +1" 时请写 ``100``。
- ``cost_price``：成本价；留空（``null``）时消息中显示「成本未填」，不计入合计。
- ``reference_price``：参考价，仅用于展示；不能替代成本价。
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.config import DATA_DIR

HOLDINGS_FILE = DATA_DIR / "portfolio_holdings.json"
LOT_SIZE = 100


@dataclass(slots=True)
class Holding:
    symbol: str
    name: str = ""
    side: int = 0
    quantity: float = 0.0
    cost_price: float | None = None
    reference_price: float | None = None
    note: str = ""
    updated_at: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Holding:
        def number(key: str) -> float | None:
            value = raw.get(key)
            if value is None or value == "":
                return None
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        side = raw.get("side", 0)
        try:
            side_int = 1 if int(side) > 0 else (-1 if int(side) < 0 else 0)
        except (TypeError, ValueError):
            side_int = 0
        return cls(
            symbol=str(raw.get("symbol") or "").strip().upper(),
            name=str(raw.get("name") or "").strip(),
            side=side_int,
            quantity=number("quantity") or 0.0,
            cost_price=number("cost_price"),
            reference_price=number("reference_price"),
            note=str(raw.get("note") or "").strip(),
            updated_at=str(raw.get("updated_at") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if not data["updated_at"]:
            data["updated_at"] = datetime.now().isoformat(timespec="seconds")
        return data


def load_holdings(path: Path | None = None) -> list[Holding]:
    target = path or HOLDINGS_FILE
    if not target.exists():
        return []
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = payload.get("holdings") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        return []
    return [Holding.from_dict(item) for item in rows if isinstance(item, dict) and item.get("symbol")]


def save_holdings(items: Iterable[Holding], path: Path | None = None) -> list[Holding]:
    target = path or HOLDINGS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    snapshot = list(items)
    payload = {"holdings": [item.to_dict() for item in snapshot]}
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return snapshot


def upsert_holdings(items: Iterable[Holding], path: Path | None = None) -> list[Holding]:
    """按代码合并写入，保留未出现在 ``items`` 中的已有记录。"""
    current = {item.symbol: item for item in load_holdings(path)}
    for item in items:
        if not item.symbol:
            continue
        item.updated_at = datetime.now().isoformat(timespec="seconds")
        current[item.symbol] = item
    return save_holdings(current.values(), path)
