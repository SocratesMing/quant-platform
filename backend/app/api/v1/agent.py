"""AI 问答接口：以 SSE 流式返回「生成策略 -> 回测」的全过程，并提供历史会话。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session
from app.db.models import QaSession
from app.schemas.agent import (
    AgentChatRequest,
    AgentSessionCleared,
    AgentSessionDetail,
    AgentSessionSummary,
    AgentStatus,
)

router = APIRouter(prefix="/agent", tags=["AI 问答"])


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


@router.get("/status", response_model=AgentStatus, summary="问答 Agent 状态")
async def agent_status() -> AgentStatus:
    from app.services.agent.service import agent_status as read_status  # noqa: PLC0415

    return read_status()


@router.post("/chat", summary="自然语言问答 -> 生成量化策略 -> 自动回测")
async def agent_chat(payload: AgentChatRequest) -> StreamingResponse:
    from app.services.agent.service import stream_chat  # noqa: PLC0415

    async def generator() -> AsyncIterator[str]:
        try:
            async for item in stream_chat(payload):
                yield _sse(item)
        except Exception as exc:  # noqa: BLE001
            yield _sse({"type": "error", "message": f"服务异常：{type(exc).__name__}: {exc}"})
            yield _sse({"type": "done"})

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------- 历史会话
def _summary(row: QaSession) -> AgentSessionSummary:
    return AgentSessionSummary(
        id=row.id,
        thread_id=row.thread_id,
        title=row.title or "新的会话",
        market=row.market or "",
        symbol=row.symbol or "",
        period=row.period or "",
        mode=row.mode or "",
        turn_count=row.turn_count or 0,
        preview=row.preview or "",
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("/sessions", response_model=list[AgentSessionSummary], summary="历史问答会话")
async def list_agent_sessions(
    limit: int = Query(30, ge=1, le=200),
    session: AsyncSession = Depends(db_session),
) -> list[AgentSessionSummary]:
    from app.services.agent import history  # noqa: PLC0415

    rows = await history.list_sessions(session, limit=limit)
    return [_summary(row) for row in rows]


@router.get(
    "/sessions/{session_id}", response_model=AgentSessionDetail, summary="历史会话详情"
)
async def get_agent_session(
    session_id: int,
    session: AsyncSession = Depends(db_session),
) -> AgentSessionDetail:
    from app.services.agent import history  # noqa: PLC0415

    row = await history.get_session(session, session_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    base = _summary(row)
    return AgentSessionDetail(
        **base.model_dump(),
        turns=[
            {
                "seq": turn.seq,
                "question": turn.question,
                "status": turn.status,
                "payload": turn.payload or {},
                "created_at": turn.created_at,
            }
            for turn in row.turns
        ],
    )


@router.delete("/sessions/{session_id}", summary="删除历史会话")
async def delete_agent_session(
    session_id: int,
    session: AsyncSession = Depends(db_session),
) -> dict[str, bool]:
    from app.services.agent import history  # noqa: PLC0415

    removed = await history.delete_session(session, session_id)
    if not removed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    await session.commit()
    return {"ok": True}


@router.delete("/sessions", response_model=AgentSessionCleared, summary="清空历史会话")
async def clear_agent_sessions(
    session: AsyncSession = Depends(db_session),
) -> AgentSessionCleared:
    from app.services.agent import history  # noqa: PLC0415

    removed = await history.clear_sessions(session)
    await session.commit()
    return AgentSessionCleared(removed=removed)
