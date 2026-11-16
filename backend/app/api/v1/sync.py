"""数据同步接口：查看同步状态、手动触发。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from app.services.sync import jobs, sync_service
from app.services.sync.events import data_events

router = APIRouter(prefix="/sync", tags=["数据同步"])


@router.get("/status", summary="同步状态")
async def sync_status() -> dict[str, object]:
    return sync_service.status()


@router.post(
    "/run",
    status_code=status.HTTP_202_ACCEPTED,
    summary="创建同步任务（标的字典 + 历史行情）",
)
async def run_sync(force: bool = False) -> dict[str, object]:
    return await sync_service.submit("manual", force=force)


@router.get("/events", summary="数据集变更事件（SSE）")
async def sync_events(request: Request, after: int = Query(0, ge=0)) -> StreamingResponse:
    header_value = request.headers.get("last-event-id", "")
    try:
        header_cursor = max(0, int(header_value))
    except ValueError:
        header_cursor = 0
    cursor = max(after, header_cursor)
    return StreamingResponse(
        data_events.stream(cursor),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/jobs", summary="最近的同步任务")
async def list_sync_jobs(limit: int = Query(20, ge=1, le=100)) -> list[dict[str, object]]:
    return await jobs.list_jobs(limit)


@router.get("/jobs/{job_id}", summary="同步任务详情与进度")
async def get_sync_job(job_id: str) -> dict[str, object]:
    job = await jobs.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="同步任务不存在")
    return job
