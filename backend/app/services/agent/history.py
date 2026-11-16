"""问答会话记录。

问答页的「历史会话」需要跨刷新、跨重启保留，所以每轮问答结束后把
「问题 + 助手产出（策略代码 / 校验结果 / 回测快照）」整体落库：

- ``qa_sessions``：一个 thread_id 一条会话，保存标题、最近更新与预览；
- ``qa_turns``  ：会话里的每一轮，``payload`` 是前端直接回读的完整回合数据。

落库是尽力而为：失败只记日志，不能影响正在进行的流式问答。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger
from app.db.models import QaSession, QaTurnRecord
from app.db.session import session_scope
from app.schemas.agent import AgentChatRequest

#: 会话标题 / 预览的截断长度
TITLE_LIMIT = 120
PREVIEW_LIMIT = 200
#: 一轮记录里最多保留多少条日志（前端展示用，避免 payload 无谓膨胀）
LOG_LIMIT = 12

#: 后台落库任务（客户端中途断开时仍要写完，避免任务被回收）
_PENDING: set[asyncio.Task[None]] = set()


def _flatten(text: str) -> str:
    return " ".join(str(text or "").split())


class QaRecorder:
    """跟着一条 SSE 流收集事件，流结束后整体落库。"""

    def __init__(self, request: AgentChatRequest, thread_id: str) -> None:
        self.request = request
        self.thread_id = thread_id or f"qa-{uuid.uuid4().hex[:12]}"
        self.title = _flatten(request.message)[:TITLE_LIMIT] or "新的会话"
        self.market = request.market.value if request.market else ""
        self.symbol = request.symbol or ""
        self.period = request.period.value if request.period else ""
        self.status = "running"
        self.mode = ""
        self.answer = ""
        self.code = ""
        self.validated = False
        self.param_specs: list[dict[str, Any]] = []
        self.strategy_id: int | None = None
        self.strategy_name = ""
        self.result: dict[str, Any] | None = None
        self.warnings: list[str] = []
        self.error = ""
        self.saved = False

    # -------------------------------------------------------------- 事件采集
    def observe(self, item: dict[str, Any]) -> None:
        kind = item.get("type")
        if kind == "session":
            self.thread_id = item.get("thread_id") or self.thread_id
        elif kind == "code":
            self.code = item.get("code") or ""
            self.validated = bool(item.get("validated"))
            self.param_specs = list(item.get("param_specs") or [])
        elif kind == "strategy":
            self.strategy_id = item.get("id")
            self.strategy_name = item.get("name") or ""
            self.market = item.get("market") or self.market
            self.symbol = item.get("symbol") or self.symbol
            self.period = item.get("period") or self.period
        elif kind == "backtest":
            self.market = item.get("market") or self.market
            self.symbol = item.get("symbol") or self.symbol
            self.period = item.get("period") or self.period
            self.result = {
                "run_id": item.get("run_id"),
                "status": item.get("status") or "",
                "engine": item.get("engine") or "",
                "market": item.get("market") or "",
                "symbol": item.get("symbol") or "",
                "period": item.get("period") or "",
                "duration_ms": item.get("duration_ms") or 0,
                "metrics": item.get("metrics") or None,
                "equity_curve": item.get("equity_curve") or [],
                "trades": item.get("trades") or [],
                "logs": list(item.get("logs") or [])[-LOG_LIMIT:],
                "error": item.get("error"),
            }
        elif kind == "message":
            self.answer = item.get("content") or ""
            self.mode = item.get("mode") or self.mode
        elif kind == "warning":
            if item.get("message"):
                self.warnings.append(str(item["message"]))
        elif kind == "error":
            self.error = str(item.get("message") or "问答失败")
        elif kind == "done":
            self.status = "error" if self.error else "done"

    # -------------------------------------------------------------- 落库
    def payload(self) -> dict[str, Any]:
        """前端回读时直接展开成一条 turn，字段与 QaTurn 对齐。"""
        return {
            "question": self.request.message,
            "status": self.status if self.status != "running" else ("error" if self.error else "done"),
            "message": self.answer,
            "mode": self.mode,
            "warnings": self.warnings,
            "error": self.error,
            "code": self.code,
            "validated": self.validated,
            "param_specs": self.param_specs,
            "strategy_id": self.strategy_id,
            "strategy_name": self.strategy_name,
            "result": self.result,
            "market": self.market,
            "symbol": self.symbol,
            "period": self.period,
            "bars": self.request.bars,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }

    def preview(self) -> str:
        text = _flatten(self.answer) or _flatten(self.error) or "（本轮没有产出说明）"
        return text[:PREVIEW_LIMIT]

    async def finish(self) -> None:
        """流结束（含异常 / 客户端断开）后写库，失败只记日志。"""
        if self.saved:
            return
        self.saved = True
        if self.status == "running":
            self.status = "error" if self.error else "done"
        try:
            # shield：客户端断开导致本协程被取消时，落库仍在后台跑完
            await asyncio.shield(self._schedule())
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 记录失败不能影响问答本身
            logger.warning("问答会话落库失败：{}", exc)

    def _schedule(self) -> asyncio.Task[None]:
        task = asyncio.create_task(self._save())
        _PENDING.add(task)
        task.add_done_callback(_PENDING.discard)
        return task

    async def _save(self) -> None:
        try:
            async with session_scope() as session:
                await self._persist(session)
        except Exception as exc:  # noqa: BLE001 - 尽力而为
            logger.warning("问答会话落库失败：{}", exc)

    async def _persist(self, session: AsyncSession) -> None:
        row = (
            await session.execute(select(QaSession).where(QaSession.thread_id == self.thread_id))
        ).scalar_one_or_none()
        if row is None:
            row = QaSession(
                thread_id=self.thread_id,
                title=self.title,
                market=self.market,
                symbol=self.symbol,
                period=self.period,
                mode=self.mode,
                turn_count=0,
                preview="",
            )
            session.add(row)
            await session.flush()

        # seq 用库里的实际最大值兜底：即使 turn_count 因为历史脏数据偏小，
        # 也不会撞上 uq_qa_turn_seq 唯一约束。
        current_max = int(
            (
                await session.execute(
                    select(func.max(QaTurnRecord.seq)).where(QaTurnRecord.session_id == row.id)
                )
            ).scalar_one()
            or 0
        )
        seq = max(int(row.turn_count or 0), current_max) + 1
        session.add(
            QaTurnRecord(
                session_id=row.id,
                seq=seq,
                question=self.request.message,
                status=self.status,
                payload=self.payload(),
            )
        )
        row.turn_count = seq
        row.preview = self.preview()
        if self.market:
            row.market = self.market
        if self.symbol:
            row.symbol = self.symbol
        if self.period:
            row.period = self.period
        if self.mode:
            row.mode = self.mode
        if not row.title:
            row.title = self.title


# ---------------------------------------------------------------------- 查询
async def list_sessions(session: AsyncSession, *, limit: int = 30) -> list[QaSession]:
    stmt = select(QaSession).order_by(QaSession.updated_at.desc(), QaSession.id.desc()).limit(limit)
    return list((await session.execute(stmt)).scalars().all())


async def get_session(session: AsyncSession, session_id: int) -> QaSession | None:
    return await session.get(QaSession, session_id)


async def delete_session(session: AsyncSession, session_id: int) -> bool:
    row = await session.get(QaSession, session_id)
    if row is None:
        return False
    # 子表由 ORM 的 delete-orphan 级联删除（turns 是 selectin 加载的）
    await session.delete(row)
    return True


async def clear_sessions(session: AsyncSession) -> int:
    total = int((await session.execute(select(func.count(QaSession.id)))).scalar_one() or 0)
    # 批量删除不走 ORM 级联，显式先清子表，避免留下孤儿轮次
    await session.execute(delete(QaTurnRecord))
    await session.execute(delete(QaSession))
    return total


__all__ = [
    "QaRecorder",
    "clear_sessions",
    "delete_session",
    "get_session",
    "list_sessions",
]
