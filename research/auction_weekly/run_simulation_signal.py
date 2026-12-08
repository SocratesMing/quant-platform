"""Run the audited auction signal, notify WeCom, and update one simulation account."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
BACKEND = REPO / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.chdir(BACKEND)

from app.db.models import SimulationAccount, SimulationLog
from app.db.session import SessionFactory, init_db
from app.services.notify.channels import send_wecom
from app.services.simulation.engine import TargetPlan, simulation_engine
from app.services.portfolio.pnl import format_pnl_lines
from signal_today import SignalUnavailable, generate_signal

SHANGHAI = ZoneInfo("Asia/Shanghai")
LIVE_DIR = ROOT / "results" / "live"


def _money(value: float) -> str:
    if abs(value) >= 1e8:
        return f"{value / 1e8:.2f}亿"
    if abs(value) >= 1e4:
        return f"{value / 1e4:.2f}万"
    return f"{value:.2f}"


def format_buy_message(payload: dict[str, Any], account: SimulationAccount) -> str:
    sectors = "、".join(
        f"{item['name']}({_money(float(item['main_net_inflow']))})"
        for item in payload["top_sectors"][:5]
    )
    lines = [
        "【A股周频仿真信号】集合竞价·五强板块",
        f"仿真账户：#{account.id} {account.name}",
        f"信号时间：{payload['generated_at']}",
        f"净流入前5板块：{sectors}",
        "",
        "本周5只：",
    ]
    for item in payload["picks"]:
        lines.append(
            f"{item['rank']}. {item['symbol']} {item['name']}｜{item['sector']}｜"
            f"竞价 {item['auction_price']:.3f}｜涨 {item['auction_gap']:.2%}｜"
            f"量比 {item['auction_volume_ratio']:.2f}｜得分 {item['score']:.3f}"
        )
    pnl_lines = format_pnl_lines(
        {str(item["symbol"]): float(item["auction_price"]) for item in payload["picks"]}
    )
    if pnl_lines:
        lines.extend(("", *pnl_lines))
    lines.extend(("", "计划：等权买入，周五收盘前退出。仅供研究观察，不构成投资建议。"))
    return "\n".join(lines)[:2000]


def format_exit_message(account: SimulationAccount, orders: list[Any] | None = None) -> str:
    lines = [
        "【A股周频仿真退出】集合竞价·五强板块",
        f"仿真账户：#{account.id} {account.name}",
        f"执行时间：{datetime.now(tz=SHANGHAI).isoformat(timespec='seconds')}",
        "本周仿真持仓已按周五收盘退出计划清仓。",
    ]
    realized = [order for order in (orders or []) if getattr(order, "realized_pnl", 0)]
    if realized:
        lines.append("")
        lines.append("本周退出损益：")
        total = 0.0
        for order in realized:
            amount = float(order.realized_pnl)
            total += amount
            name = f"{order.symbol} {order.name}".strip()
            lines.append(f"{name}｜成交 {float(order.fill_price):.2f}｜{amount:+,.2f}")
        lines.append(f"合计：{len(realized)} 笔｜{total:+,.2f}")
    return "\n".join(lines)[:2000]


def _next_monday(now: datetime) -> datetime:
    days = (7 - now.weekday()) % 7
    if days == 0:
        days = 7
    target = (now + timedelta(days=days)).replace(
        hour=9,
        minute=26,
        second=0,
        microsecond=0,
    )
    return target.replace(tzinfo=None)


def _signal_file(day: str) -> Path:
    return LIVE_DIR / f"{day}.json"


def _load_or_generate_signal(
    *,
    force: bool,
    workers: int,
) -> dict[str, Any]:
    now = datetime.now(tz=SHANGHAI)
    path = _signal_file(now.date().isoformat())
    if path.exists() and not force:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if len(payload.get("picks") or []) == 5:
            return payload
    payload = generate_signal(now=now, force=force, workers=workers)
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


async def run_buy(
    account_id: int,
    *,
    notify: bool,
    force: bool,
    workers: int,
) -> dict[str, Any]:
    payload = _load_or_generate_signal(force=force, workers=workers)
    today = payload["signal_date"]
    async with SessionFactory() as session:
        account = await session.get(SimulationAccount, account_id)
        if account is None or account.status == "superseded":
            raise RuntimeError(f"仿真账户 #{account_id} 不存在或已废弃")
        execution = dict(account.execution or {})
        if not execution.get("external_scheduler"):
            raise RuntimeError("该仿真账户未启用 external_scheduler，拒绝绕过内置求值器")
        params = dict(account.params or {})
        already_traded = params.get("last_simulation_signal_date") == today
        already_notified = params.get("last_wecom_signal_date") == today
        orders: list[Any] = []
        if not already_traded or force:
            targets = {str(item["symbol"]): 0.2 for item in payload["picks"]}
            prices = {
                str(item["symbol"]): float(item["auction_price"])
                for item in payload["picks"]
            }
            signal_time = f"{payload['signal_date']}T09:26:00+08:00"
            plan = TargetPlan(
                targets=targets,
                prices=prices,
                signal_time=signal_time,
                market_time=datetime.now(tz=SHANGHAI).isoformat(timespec="seconds"),
                source="auction_weekly:fuyao-auction+ths-flow",
            )
            orders = await simulation_engine.execute(session, account, plan)
            params["last_simulation_signal_date"] = today
            account.params = params
            account.status = "running"
            account.auto_start = True
            account.next_run_at = _next_monday(datetime.now(tz=SHANGHAI))
            session.add(
                SimulationLog(
                    simulation_id=account.id,
                    level="info",
                    message=f"外部周频任务写入 {len(orders)} 个竞价仿真订单",
                )
            )
            await session.commit()
            await session.refresh(account)
        if notify and (not already_notified or force):
            text = format_buy_message(payload, account)
            await send_wecom(text)
            params = dict(account.params or {})
            params["last_wecom_signal_date"] = today
            account.params = params
            session.add(
                SimulationLog(
                    simulation_id=account.id,
                    level="info",
                    message="周频竞价信号已发送企业微信",
                )
            )
            await session.commit()
        return {
            "status": "ok",
            "account_id": account.id,
            "signal_date": today,
            "orders": len(orders),
            "already_traded": already_traded and not force,
            "already_notified": already_notified and not force,
            "picks": payload["picks"],
        }


async def run_exit(
    account_id: int,
    *,
    notify: bool,
    force: bool,
) -> dict[str, Any]:
    now = datetime.now(tz=SHANGHAI)
    today = now.date().isoformat()
    async with SessionFactory() as session:
        account = await session.get(SimulationAccount, account_id)
        if account is None or account.status == "superseded":
            raise RuntimeError(f"仿真账户 #{account_id} 不存在或已废弃")
        execution = dict(account.execution or {})
        if not execution.get("external_scheduler"):
            raise RuntimeError("该仿真账户未启用 external_scheduler，拒绝绕过内置求值器")
        params = dict(account.params or {})
        already_exited = params.get("last_simulation_exit_date") == today
        already_notified = params.get("last_wecom_exit_date") == today
        orders: list[Any] = []
        if not already_exited or force:
            plan = TargetPlan(
                targets={},
                prices={},
                signal_time=now.isoformat(timespec="seconds"),
                market_time=now.isoformat(timespec="seconds"),
                source="auction_weekly:friday_exit",
            )
            orders = await simulation_engine.execute(session, account, plan)
            params["last_simulation_exit_date"] = today
            account.params = params
            account.status = "running"
            account.auto_start = True
            account.next_run_at = _next_monday(now)
            session.add(
                SimulationLog(
                    simulation_id=account.id,
                    level="info",
                    message=f"周五退出任务写入 {len(orders)} 个平仓订单",
                )
            )
            await session.commit()
            await session.refresh(account)
        if notify and (not already_notified or force):
            await send_wecom(format_exit_message(account, orders))
            params = dict(account.params or {})
            params["last_wecom_exit_date"] = today
            account.params = params
            session.add(
                SimulationLog(
                    simulation_id=account.id,
                    level="info",
                    message="周五仿真退出结果已发送企业微信",
                )
            )
            await session.commit()
        return {
            "status": "ok",
            "account_id": account.id,
            "exit_date": today,
            "orders": len(orders),
            "already_exited": already_exited and not force,
            "already_notified": already_notified and not force,
        }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--account-id", type=int, required=True)
    parser.add_argument("--exit", action="store_true", help="周五收盘退出模式")
    parser.add_argument("--no-notify", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    await init_db()
    try:
        result = (
            await run_exit(
                args.account_id,
                notify=not args.no_notify,
                force=args.force,
            )
            if args.exit
            else await run_buy(
                args.account_id,
                notify=not args.no_notify,
                force=args.force,
                workers=args.workers,
            )
        )
    except SignalUnavailable as exc:
        if not args.no_notify:
            await send_wecom(
                f"【A股周频仿真信号异常】\n账户：#{args.account_id}\n{exc}\n"
                "本次未生成交易，不会用不足5只或代理数据补造信号。"
            )
        print(json.dumps({"status": "unavailable", "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(2) from exc
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
