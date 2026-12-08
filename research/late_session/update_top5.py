"""把 LS-MOM3 的默认持仓数改为 5，并保存为平台新版本。

只更新策略代码与参数，不生成新的历史回测；已有回测 #55 仅作为仿真发布引用。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from sqlalchemy import select

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
BACKEND = REPO / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)

from app.db.models import StrategyVersion  # noqa: E402
from app.db.session import SessionFactory, init_db  # noqa: E402
from app.schemas.strategy import StrategyVersionCreate  # noqa: E402
from app.services.strategy import manager, workspace  # noqa: E402
from app.services.strategy.runtime import strategy_runtime  # noqa: E402

STRATEGY_NAME = "尾盘强势·三日持有 · LS-MOM3"
CODE_PATH = ROOT / "strategy.py"
NOTE = "top_n 默认改为 5；横截面打分仍为量比35%+收盘位置25%+动量20%+MA20偏离10%+RSI10%-ATR5%"


async def main() -> None:
    code = CODE_PATH.read_text(encoding="utf-8")
    namespace = strategy_runtime.load(code)
    defaults = strategy_runtime.default_params(namespace.param_specs)
    if int(defaults.get("top_n", 0)) != 5:
        raise SystemExit(f"策略默认 top_n 不是 5：{defaults}")

    await init_db()
    async with SessionFactory() as session:
        strategy = await manager.get_strategy_by_name(session, STRATEGY_NAME)
        if strategy is None:
            raise SystemExit(f"找不到策略：{STRATEGY_NAME}")

        latest = max(strategy.versions, key=lambda item: item.version_no) if strategy.versions else None
        action = "reused"
        if latest is None or latest.code != code:
            await manager.save_version(
                session,
                strategy,
                StrategyVersionCreate(code=code, params=defaults, note=NOTE),
            )
            action = "version_added"

        params = {**dict(strategy.params or {}), **defaults, "top_n": 5}
        strategy.params = params
        strategy.description = (
            "每天 14:05 左右买入强势尾盘股，持有 3 个交易日后在第 3 日开盘卖出。"
            "选股：量比≥1.5、收盘位置≥0.7、RSI6 50~90、5 日动量≥5%、MACD 柱>0、"
            "收盘>MA5>MA10 且>MA20、成交额≥1 亿；横截面按量比 35% + 收盘位置 25% + "
            "5 日动量 20% + MA20 偏离 10% + RSI6 10% - ATR 5% 打分，取前 5 只等权。"
            "沪深300 在 MA20 上方才开仓；排除科创板/北交所/ST 与涨跌停。"
            "仅用于研究与仿真，不构成投资建议。"
        )
        await session.commit()
        await session.refresh(strategy)
        strategy = await manager.get_strategy(session, strategy.id)
        versions = list(
            (
                await session.execute(
                    select(StrategyVersion).where(StrategyVersion.strategy_id == strategy.id)
                )
            )
            .scalars()
            .all()
        )
        snapshot = workspace.snapshot(strategy, code=code, versions=versions)
        root = await asyncio.to_thread(workspace.sync_versions, snapshot)
        print(
            json.dumps(
                {
                    "action": action,
                    "strategy_id": strategy.id,
                    "latest_version": strategy.latest_version,
                    "top_n": strategy.params.get("top_n"),
                    "workspace": str(root),
                },
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
