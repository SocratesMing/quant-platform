"""策略工作目录：每个策略一个目录 + 编辑器打开 + 回测产物落盘。"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from app.core.config import settings

BASE = "http://test/api/v1"

STRATEGY_CODE_V2 = '''
"""快线过滤版双均线。"""

PARAMS = [
    {"name": "fast", "label": "快线", "type": "int", "default": 3},
    {"name": "slow", "label": "慢线", "type": "int", "default": 12},
]


def generate_signals(df, params):
    fast = df["close"].rolling(int(params.get("fast", 3))).mean()
    slow = df["close"].rolling(int(params.get("slow", 12))).mean()
    return (fast > slow).astype(int) * 2 - 1
'''


@pytest.fixture
def workspace_dir(tmp_path, monkeypatch) -> Path:
    """把策略工作目录指到临时目录，避免污染 backend/data/strategies。"""
    root = tmp_path / "strategies"
    monkeypatch.setattr(settings, "strategy_dir", root)
    return root


@pytest.fixture
async def client() -> httpx.AsyncClient:
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, timeout=120.0) as http:
        yield http


async def _create(client: httpx.AsyncClient, name: str) -> dict:
    # 测试库是复用的，名字带上随机后缀避免与上一次运行冲突
    unique = f"{name}-{uuid4().hex[:6]}"
    response = await client.post(
        "/strategies",
        json={
            "name": unique,
            "template": "dual_ma",
            "symbol": "000001",
            "description": "workspace 测试",
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


async def test_workspace_layout_read_write_and_open(
    client: httpx.AsyncClient, workspace_dir: Path
) -> None:
    created = await _create(client, "工作目录用例")
    strategy_id = created["id"]

    view = (await client.get(f"/strategies/{strategy_id}/workspace")).json()
    directory = Path(view["root"])
    assert directory.is_dir()
    assert view["directory"] == directory.name
    assert view["directory"].startswith(f"{strategy_id}-")
    assert directory.parent == workspace_dir
    # 目录名保留中文，方便在资源管理器里认出来
    assert "工作目录用例" in view["directory"]

    paths = {entry["path"] for entry in view["entries"]}
    assert {"README.md", "meta.json", "strategy.py"} <= paths
    assert {"versions", "backtests", "logs"} <= paths
    assert view["editable_files"] == ["strategy.py"]
    assert any(editor["key"] == "explorer" for editor in view["editors"])
    assert view["default_editor"] in {"vscode", "cursor", "pycharm", "explorer", "none", "custom"}

    # 1. 读文件：初始版本已经落盘
    content = (
        await client.get(
            f"/strategies/{strategy_id}/workspace/file", params={"path": "strategy.py"}
        )
    ).json()
    assert content["editable"] is True
    assert content["language"] == "python"
    assert "generate_signals" in content["content"]
    assert (directory / "versions" / "v1.py").exists()

    # 2. 路径越界会被拦下
    escape = await client.get(
        f"/strategies/{strategy_id}/workspace/file", params={"path": "../settings.json"}
    )
    assert escape.status_code == 400

    # 3. 保存 strategy.py = 生成新版本，并同步到磁盘
    saved = await client.put(
        f"/strategies/{strategy_id}/workspace/file",
        json={"path": "strategy.py", "content": STRATEGY_CODE_V2, "note": "面板编辑"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["editable"] is True
    detail = (await client.get(f"/strategies/{strategy_id}")).json()
    assert detail["latest_version"] == created["latest_version"] + 1
    assert "fast" in detail["code"]
    assert (directory / "strategy.py").read_text(encoding="utf-8") == STRATEGY_CODE_V2
    assert (directory / "versions" / f"v{detail['latest_version']}.py").exists()

    # 4. 只读文件不允许在面板里改
    denied = await client.put(
        f"/strategies/{strategy_id}/workspace/file",
        json={"path": "meta.json", "content": "{}"},
    )
    assert denied.status_code == 400

    # 5. 打开目录：launch=false 只返回命令，不会真的弹窗
    opened = (
        await client.post(
            f"/strategies/{strategy_id}/workspace/open",
            params={"launch": "false"},
            json={"editor": "explorer"},
        )
    ).json()
    assert opened["ok"] is True
    assert opened["path"] == str(directory)

    # 6. 回测产物写进同一个目录
    run = (await client.post("/backtests", json={"strategy_id": strategy_id, "bars": 120})).json()
    run_id = run["run_id"]
    assert run_id
    assert (directory / "backtests" / f"run-{run_id}.json").exists()
    assert (directory / "logs" / f"run-{run_id}.log").exists()


async def test_workspace_debug_log_and_archive(
    client: httpx.AsyncClient, workspace_dir: Path
) -> None:
    created = await _create(client, "调试日志用例")
    strategy_id = created["id"]
    debug = await client.post(
        f"/strategies/{strategy_id}/debug", json={"limit": 120, "preview_bars": 40}
    )
    assert debug.status_code == 200, debug.text
    directory = Path((await client.get(f"/strategies/{strategy_id}/workspace")).json()["root"])
    log = (directory / "logs" / "debug.log").read_text(encoding="utf-8")
    assert "标的：" in log and "代码长度：" in log

    # 删除策略时目录挪进 _trash，可人工恢复
    assert (await client.delete(f"/strategies/{strategy_id}")).status_code == 204
    assert not directory.exists()
    trashed = list((workspace_dir / "_trash").glob(f"{directory.name}-*"))
    assert trashed and (trashed[0] / "strategy.py").exists()

