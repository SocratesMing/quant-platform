"""本地信号盒子：消息落库、列表、未读与裁剪。"""

from __future__ import annotations

from app.db.session import init_db
from app.services.notify.local_store import (
    list_messages,
    mark_read,
    save_message,
    trim,
    unread_count,
)


async def test_local_store_saves_lists_and_marks_read() -> None:
    await init_db()
    message_id = await save_message(
        "【尾盘强势·三日持有 · 收盘】2026-12-04\n600176 中国巨石：持有｜仓位 20.00%",
        kind="simulation",
        source="sim-7",
    )
    rows = await list_messages(limit=10)
    assert rows[0].id == message_id
    assert rows[0].title == "尾盘强势·三日持有 · 收盘"
    assert rows[0].body.endswith("600176 中国巨石：持有｜仓位 20.00%")
    assert rows[0].read_at is None
    assert await unread_count() >= 1

    assert await mark_read(ids=[message_id]) == 1
    assert (await list_messages(limit=10))[0].read_at is not None

    await save_message("【测试 · 早盘】2026-12-04\n空仓", kind="test")
    assert await unread_count() == 1
    assert await mark_read() == 1
    assert await unread_count() == 0


async def test_local_store_trims_old_rows() -> None:
    await init_db()
    await save_message("【测试】旧消息", kind="test")
    assert await trim(keep_days=0) >= 1
    assert await list_messages(limit=5) == []
