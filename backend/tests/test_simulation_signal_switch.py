"""仿真策略信号发送开关的原地切换与推送控制测试。"""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest
from sqlalchemy import delete, select

from app.db.models import SimulationAccount, SimulationLog
from app.db.session import SessionFactory, init_db
from app.main import app
from app.services.simulation.signal_push import signal_notifier

BASE = "http://test/api/v1"


@pytest.fixture
async def sim_account():
    await init_db()
    async with SessionFactory() as session:
        account = SimulationAccount(
            name="测试信号开关仿真",
            strategy_id=None,
            backtest_run_id=None,
            status="running",
            auto_start=True,
            strategy_version_no=1,
            code_snapshot="def generate_signals(df, params): return df['close'] * 0",
            market="futures",
            symbol="RB0",
            period="1d",
            params={},
            execution={
                "signal_push_enabled": True,
                "signal_push_close_always": False,
                "signal_push_night_always": False,
            },
            notional_capital=500_000.0,
            cash=420_000.0,
            equity=512_345.0,
            last_targets={"RB0": 1.0},
            published_at=datetime.now(),
        )
        session.add(account)
        await session.commit()
        await session.refresh(account)
        account_id = account.id

    yield account_id

    async with SessionFactory() as session:
        await session.execute(
            delete(SimulationLog).where(SimulationLog.simulation_id == account_id)
        )
        await session.execute(
            delete(SimulationAccount).where(SimulationAccount.id == account_id)
        )
        await session.commit()


async def test_toggle_signal_push_preserves_ledger_and_controls_auto_push(sim_account: int) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
        # 1. 原地关闭信号发送
        off_res = await client.patch(
            f"/runtime/simulations/{sim_account}/signal-push",
            json={"enabled": False},
        )
        assert off_res.status_code == 200
        off_body = off_res.json()
        assert off_body["id"] == sim_account
        assert off_body["status"] == "running"
        assert off_body["cash"] == 420_000.0
        assert off_body["equity"] == 512_345.0
        assert off_body["execution"]["signal_push_enabled"] is False

        # 2. 关闭状态下自动推送直接跳过并返回 disabled
        push_result = await signal_notifier.push_account(
            sim_account,
            "close",
            force=False,
            evaluate=False,
        )
        assert push_result.reason == "disabled"
        assert push_result.dispatched is False

        # 3. 重新开启并更新附加选项
        on_res = await client.patch(
            f"/runtime/simulations/{sim_account}/signal-push",
            json={
                "enabled": True,
                "close_always": True,
                "night_always": True,
                "morning_time": "08:50",
            },
        )
        assert on_res.status_code == 200
        on_body = on_res.json()
        assert on_body["id"] == sim_account
        assert on_body["execution"]["signal_push_enabled"] is True
        assert on_body["execution"]["signal_push_close_always"] is True
        assert on_body["execution"]["signal_push_night_always"] is True
        assert on_body["execution"]["signal_push_morning"] == "08:50"

    # 4. 确认运行日志记录了开关操作
    async with SessionFactory() as session:
        logs = list(
            (
                await session.execute(
                    select(SimulationLog.message)
                    .where(SimulationLog.simulation_id == sim_account)
                    .order_by(SimulationLog.id.asc())
                )
            )
            .scalars()
            .all()
        )
        assert any("关闭仿真策略信号发送" in item for item in logs)
        assert any("开启仿真策略信号发送" in item for item in logs)


async def test_superseded_account_cannot_toggle_signal_push(sim_account: int) -> None:
    async with SessionFactory() as session:
        account = await session.get(SimulationAccount, sim_account)
        assert account is not None
        account.status = "superseded"
        await session.commit()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
        res = await client.patch(
            f"/runtime/simulations/{sim_account}/signal-push",
            json={"enabled": False},
        )
        assert res.status_code == 400
        assert "历史仿真版本" in res.json()["detail"]
