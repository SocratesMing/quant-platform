"""策略工作目录：每个策略一个独立目录，开发 / 调试 / 回测产物都落在里面。

目录布局（根目录由 ``settings.strategy_dir`` 决定，默认 ``backend/data/strategies``）::

    <id>-<名称>/
      README.md              目录说明（自动生成）
      meta.json              元信息 / 参数 / 版本索引
      strategy.py            当前生效代码（唯一可编辑文件，保存即生成新版本）
      versions/v1.py         历史版本快照
      versions/v1.json       该版本的参数 / 备注 / 时间
      backtests/run-4.json   回测结果快照（指标 / 净值 / 逐笔 / 日志）
      logs/run-4.log         回测日志
      logs/debug.log         调试输出（追加写）

「打开目录」支持资源管理器 / VS Code / Cursor / PyCharm，
默认程序由 ``strategy_editor``（auto=自动探测）决定，找不到时会退回文件管理器。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.core.config import BASE_DIR, settings
from app.core.logging import logger

WORKSPACE_VERSION = 1

#: 允许在面板里直接编辑并保存的文件（保存 strategy.py = 生成新版本）
EDITABLE_FILES: tuple[str, ...] = ("strategy.py",)

#: 单个文件在编辑器里预览的上限，超过只返回前 N 字节
MAX_READ_BYTES = 512 * 1024

ROOT_FILES = ("README.md", "meta.json", "strategy.py")
SUBDIRS = ("versions", "backtests", "logs")

LANGUAGE_BY_SUFFIX: dict[str, str] = {
    ".py": "python",
    ".json": "json",
    ".md": "markdown",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".txt": "text",
    ".log": "text",
    ".csv": "text",
}

EDITOR_ORDER: tuple[str, ...] = ("vscode", "cursor", "pycharm", "explorer")


class WorkspaceError(RuntimeError):
    """策略工作目录相关错误（路径越界、文件不可写等）。"""


@dataclass(slots=True)
class VersionSnapshot:
    """一个版本快照（脱离 ORM，可安全地在工作线程里读写文件）。"""

    version_no: int
    code: str = ""
    params: dict[str, Any] = dataclass_field(default_factory=dict)
    note: str = ""
    created_at: Any = None


@dataclass(slots=True)
class StrategySnapshot:
    """策略元信息 + 版本列表的纯数据结构。"""

    id: int
    name: str
    description: str = ""
    market: str = ""
    symbol: str = ""
    period: str = ""
    status: str = ""
    archived: bool = False
    tags: list[str] = dataclass_field(default_factory=list)
    params: dict[str, Any] = dataclass_field(default_factory=dict)
    latest_version: int = 0
    created_at: Any = None
    updated_at: Any = None
    versions: list[VersionSnapshot] = dataclass_field(default_factory=list)


def snapshot(
    strategy: Any,
    *,
    code: str | None = None,
    versions: Iterable[Any] | None = None,
) -> StrategySnapshot:
    """把 ORM 策略对象转成快照（在异步上下文里调用，之后可安全跨线程）。"""
    raw_versions: Iterable[Any] = versions if versions is not None else []
    if versions is None:
        try:
            raw_versions = list(getattr(strategy, "versions", []) or [])
        except Exception:  # noqa: BLE001 - 关系未加载时退回空列表，startup sync 会补齐
            raw_versions = []
    items = [
        VersionSnapshot(
            version_no=int(item.version_no),
            code=item.code or "",
            params=dict(item.params or {}),
            note=item.note or "",
            created_at=getattr(item, "created_at", None),
        )
        for item in raw_versions
    ]
    if code is not None and not items:
        items = [VersionSnapshot(version_no=int(getattr(strategy, "latest_version", 0) or 0), code=code)]
    return StrategySnapshot(
        id=int(strategy.id),
        name=strategy.name,
        description=strategy.description or "",
        market=str(strategy.market or ""),
        symbol=str(strategy.symbol or ""),
        period=str(strategy.period or ""),
        status=str(strategy.status or ""),
        archived=bool(strategy.archived),
        tags=list(strategy.tags or []),
        params=dict(strategy.params or {}),
        latest_version=int(strategy.latest_version or 0),
        created_at=getattr(strategy, "created_at", None),
        updated_at=getattr(strategy, "updated_at", None),
        versions=items,
    )


@dataclass(frozen=True)
class _EditorSpec:
    key: str
    label: str
    #: PATH 上可执行文件名（按顺序探测）
    commands: tuple[str, ...] = ()
    #: 常见安装位置（支持 ``%VAR%`` / ``$VAR`` 展开）
    candidates: tuple[str, ...] = ()
    #: 打开目录的参数模板，``{path}`` 会被替换
    args: tuple[str, ...] = ("{path}",)


EDITORS: tuple[_EditorSpec, ...] = (
    _EditorSpec(
        key="vscode",
        label="VS Code",
        commands=("code",),
        candidates=(
            r"%LOCALAPPDATA%\Programs\Microsoft VS Code\bin\code.cmd",
            r"%ProgramFiles%\Microsoft VS Code\bin\code.cmd",
            r"%ProgramFiles(x86)%\Microsoft VS Code\bin\code.cmd",
            r"C:\App\Microsoft VS Code\bin\code.cmd",
        ),
        args=("--reuse-window", "{path}"),
    ),
    _EditorSpec(
        key="cursor",
        label="Cursor",
        commands=("cursor",),
        candidates=(
            r"%LOCALAPPDATA%\Programs\cursor\resources\app\bin\cursor.cmd",
            r"%LOCALAPPDATA%\Programs\cursor\Cursor.exe",
        ),
        args=("{path}",),
    ),
    _EditorSpec(
        key="pycharm",
        label="PyCharm",
        commands=("pycharm", "charm"),
        candidates=(
            r"%LOCALAPPDATA%\JetBrains\Toolbox\scripts\pycharm.cmd",
            r"%LOCALAPPDATA%\Programs\PyCharm\bin\pycharm64.exe",
        ),
        args=("{path}",),
    ),
)

EXPLORER_SPEC = _EditorSpec(
    key="explorer",
    label="文件管理器" if os.name != "nt" else "资源管理器",
    commands=("explorer",) if os.name == "nt" else ("xdg-open", "open"),
    candidates=(
        r"%WINDIR%\explorer.exe",
        r"%SystemRoot%\explorer.exe",
    )
    if os.name == "nt"
    else (),
    args=("{path}",),
)


# --------------------------------------------------------------------------- 路径


def _sanitize(name: str) -> str:
    """把策略名变成安全的目录名（保留中文，去掉文件系统非法字符）。"""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(name or "")).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:40] or "strategy"


def directory_name(strategy: StrategySnapshot) -> str:
    """目录名 = ``<id>-<策略名>``；策略改名不会改目录，避免路径漂移。"""
    return f"{int(strategy.id)}-{_sanitize(getattr(strategy, 'name', ''))}"


def root_for(strategy: StrategySnapshot) -> Path:
    return settings.strategy_root / directory_name(strategy)


def _index_path() -> Path:
    return settings.strategy_root / "_index.json"


def _load_index() -> dict[str, str]:
    path = _index_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(key): str(value) for key, value in data.items()} if isinstance(data, dict) else {}


def _update_index(strategy: StrategySnapshot) -> None:
    """维护 id → 目录名 的索引，回测产物据此找到目录（策略改名也不会漂移）。"""
    index = _load_index()
    name = directory_name(strategy)
    if index.get(str(int(strategy.id))) == name:
        return
    index[str(int(strategy.id))] = name
    _write_text(
        _index_path(), json.dumps(dict(sorted(index.items())), ensure_ascii=False, indent=2) + "\n"
    )


def dir_for_id(strategy_id: int) -> Path | None:
    """按策略 ID 找目录：先查索引，再退回 ``<id>-*`` 前缀匹配。"""
    root = settings.strategy_root
    name = _load_index().get(str(int(strategy_id)))
    if name:
        candidate = root / name
        if candidate.is_dir():
            return candidate
    return next(
        (item for item in sorted(root.glob(f"{int(strategy_id)}-*")) if item.is_dir()), None
    )


def safe_path(root: Path, relative: str) -> Path:
    """把相对路径解析到 ``root`` 内部，越界直接报错。"""
    raw = str(relative or "").strip().replace("\\", "/")
    if os.path.isabs(raw) or re.match(r"^[a-zA-Z]:", raw):
        raise WorkspaceError("只支持策略目录内的相对路径")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise WorkspaceError("路径越界：不允许访问策略目录之外的文件")
    target = root.joinpath(*parts) if parts else root
    base = root.resolve()
    resolved = target.resolve()
    if resolved != base and base not in resolved.parents:
        raise WorkspaceError("路径越界：不允许访问策略目录之外的文件")
    return target


def _language(path: Path) -> str:
    return LANGUAGE_BY_SUFFIX.get(path.suffix.lower(), "text")


def _iso(value: float | None) -> str | None:
    if value is None:
        return None
    return datetime.fromtimestamp(value).isoformat(timespec="seconds")


def _write_text(path: Path, content: str) -> bool:
    """内容没变就不落盘，避免刷屏式 mtime 变化。"""
    try:
        if path.exists() and path.read_text(encoding="utf-8") == content:
            return False
    except (OSError, UnicodeDecodeError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return True


# --------------------------------------------------------------------------- 生成


def _latest_code(strategy: StrategySnapshot) -> str:
    versions = sorted(
        getattr(strategy, "versions", []) or [], key=lambda item: item.version_no, reverse=True
    )
    return versions[0].code if versions else ""


def meta_payload(strategy: StrategySnapshot) -> dict[str, Any]:
    return {
        "workspace_version": WORKSPACE_VERSION,
        "strategy_id": int(strategy.id),
        "directory": directory_name(strategy),
        "name": strategy.name,
        "description": strategy.description,
        "market": strategy.market,
        "symbol": strategy.symbol,
        "period": strategy.period,
        "status": strategy.status,
        "archived": bool(strategy.archived),
        "tags": list(strategy.tags or []),
        "params": dict(strategy.params or {}),
        "latest_version": int(strategy.latest_version or 0),
        "created_at": _iso_datetime(getattr(strategy, "created_at", None)),
        "updated_at": _iso_datetime(getattr(strategy, "updated_at", None)),
        "files": {
            "code": "strategy.py",
            "meta": "meta.json",
            "versions": "versions/",
            "backtests": "backtests/",
            "logs": "logs/",
        },
        "editable": list(EDITABLE_FILES),
        "synced_at": datetime.now().isoformat(timespec="seconds"),
    }


def _iso_datetime(value: Any) -> str | None:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value) if value else None


def _readme(strategy: StrategySnapshot) -> str:
    return f"""# {strategy.name}

> 由量化研究平台自动维护的策略工作目录，每个策略一个目录。

- 策略 ID：`{int(strategy.id)}`
- 市场 / 标的 / 周期：`{strategy.market}` / `{strategy.symbol or '--'}` / `{strategy.period}`
- 当前版本：`v{int(strategy.latest_version or 0)}`
- 目录标识：`{directory_name(strategy)}`

## 文件说明

| 文件 | 说明 | 能否在平台内编辑 |
| --- | --- | --- |
| `strategy.py` | 当前生效代码，保存即生成新版本 | ✅ 可编辑 |
| `meta.json` | 元信息 / 参数 / 版本索引，随策略变更自动同步 | 只读 |
| `versions/vN.py` | 历史版本快照（回滚时复制回 `strategy.py`） | 只读 |
| `versions/vN.json` | 该版本的参数、备注、时间 | 只读 |
| `backtests/run-N.json` | 每次回测的指标 / 净值 / 逐笔成交 / 日志 | 只读 |
| `logs/run-N.log` | 每次回测的日志文本 | 只读 |
| `logs/debug.log` | 策略面板「运行调试」的输出（追加写） | 只读 |

## 外部编辑器

```bash
code "{directory_name(strategy)}"      # VS Code
cursor "{directory_name(strategy)}"    # Cursor
```

策略面板左侧「打开目录」会调用设置里配置的编辑器直接打开本目录；
把 `strategy_editor` 改成 `auto / explorer / vscode / cursor / pycharm / none`
即可切换（`none` 只返回路径不启动程序）。

> 策略源码的唯一事实来源是平台数据库；请在平台的策略面板里修改 `strategy.py`，
> 直接改磁盘文件不会自动回写数据库（重新保存一次即可同步）。
"""


def ensure(strategy: StrategySnapshot, *, code: str | None = None) -> Path:
    """确保目录与基础文件存在（幂等），返回目录路径。"""
    root = root_for(strategy)
    (root).mkdir(parents=True, exist_ok=True)
    for name in SUBDIRS:
        (root / name).mkdir(parents=True, exist_ok=True)
    _update_index(strategy)

    current = code if code is not None else _latest_code(strategy)
    if current or not (root / "strategy.py").exists():
        _write_text(root / "strategy.py", current)
    _write_text(root / "README.md", _readme(strategy))
    _write_text(root / "meta.json", json.dumps(meta_payload(strategy), ensure_ascii=False, indent=2) + "\n")
    return root


def sync_meta(strategy: StrategySnapshot) -> Path:
    root = ensure(strategy)
    _write_text(root / "README.md", _readme(strategy))
    _write_text(root / "meta.json", json.dumps(meta_payload(strategy), ensure_ascii=False, indent=2) + "\n")
    return root


def sync_versions(strategy: StrategySnapshot) -> Path:
    """把版本历史落盘，并把最新版本同步到 ``strategy.py``。"""
    root = ensure(strategy)
    versions = sorted(
        getattr(strategy, "versions", []) or [], key=lambda item: item.version_no
    )
    for version in versions:
        _write_text(root / "versions" / f"v{version.version_no}.py", version.code or "")
        payload = {
            "version_no": version.version_no,
            "strategy_id": int(strategy.id),
            "note": version.note,
            "params": dict(version.params or {}),
            "created_at": _iso_datetime(getattr(version, "created_at", None)),
        }
        _write_text(
            root / "versions" / f"v{version.version_no}.json",
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        )
    if versions:
        _write_text(root / "strategy.py", versions[-1].code or "")
    return sync_meta(strategy)


def sync_many(strategies: Iterable[StrategySnapshot]) -> int:
    """批量同步（服务启动时把已有策略的目录补齐）。"""
    count = 0
    for item in strategies:
        try:
            sync_versions(item)
            count += 1
        except Exception as exc:  # noqa: BLE001 - 单个策略失败不影响启动
            logger.warning("策略目录同步失败：{}（{}）", item.name, exc)
    return count


def record_backtest(strategy_id: int, payload: dict[str, Any]) -> Path | None:
    """把一次回测的指标 / 逐笔 / 日志写进对应策略目录。"""
    target = dir_for_id(int(strategy_id))
    if target is None:
        # 目录还没建（例如策略是在这个目录功能之前创建的）：跳过，下次同步会补上
        return None
    run_id = payload.get("run_id") or "manual"
    _write_text(
        target / "backtests" / f"run-{run_id}.json",
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
    )
    _write_text(
        target / "logs" / f"run-{run_id}.log", "\n".join(payload.get("logs") or []) + "\n"
    )
    return target


def append_debug_log(strategy: Any, lines: Iterable[str], *, extra: dict[str, Any] | None = None) -> Path:
    """追加一次调试记录到 ``logs/debug.log``。"""
    root = ensure(strategy)
    path = root / "logs" / "debug.log"
    header = f"===== {datetime.now().isoformat(timespec='seconds')} ====="
    block = [header]
    if extra:
        block.append(json.dumps(extra, ensure_ascii=False))
    block.extend(str(line) for line in lines)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(block) + "\n")
    return path


def archive(strategy: StrategySnapshot) -> Path | None:
    """删除策略时把目录挪到 ``_trash/``，保留可恢复的副本。"""
    source = root_for(strategy)
    if not source.exists():
        return None
    trash = settings.strategy_root / "_trash"
    trash.mkdir(parents=True, exist_ok=True)
    target = trash / f"{directory_name(strategy)}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    try:
        shutil.move(str(source), str(target))
    except OSError as exc:  # pragma: no cover - 权限等极端情况
        logger.warning("策略目录归档失败：{}（{}）", source, exc)
        return None
    index = _load_index()
    if index.pop(str(int(strategy.id)), None) is not None:
        _write_text(
            _index_path(),
            json.dumps(dict(sorted(index.items())), ensure_ascii=False, indent=2) + "\n",
        )
    return target


# --------------------------------------------------------------------------- 浏览


def list_entries(root: Path) -> list[dict[str, Any]]:
    """列出目录内的文件（扁平结构，前端按路径拼树）。"""
    entries: list[dict[str, Any]] = []
    if not root.exists():
        return entries

    for name in ROOT_FILES:
        path = root / name
        if path.is_file():
            entries.append(_entry(root, path))
    for name in SUBDIRS:
        directory = root / name
        if not directory.is_dir():
            continue
        entries.append(
            {
                "path": name,
                "name": name,
                "kind": "dir",
                "parent": "",
                "size": 0,
                "updated_at": _iso(directory.stat().st_mtime),
                "language": "text",
                "editable": False,
            }
        )
        for child in sorted(directory.iterdir()):
            if child.is_file():
                entries.append(_entry(root, child))
    return entries


def _entry(root: Path, path: Path) -> dict[str, Any]:
    stat = path.stat()
    relative = path.relative_to(root).as_posix()
    return {
        "path": relative,
        "name": path.name,
        "kind": "file",
        "parent": path.parent.relative_to(root).as_posix() if path.parent != root else "",
        "size": stat.st_size,
        "updated_at": _iso(stat.st_mtime),
        "language": _language(path),
        "editable": relative in EDITABLE_FILES,
    }


def read_file(strategy: StrategySnapshot, relative: str) -> dict[str, Any]:
    root = ensure(strategy)
    path = safe_path(root, relative)
    if not path.exists() or not path.is_file():
        raise WorkspaceError(f"文件不存在：{relative}")
    if path.stat().st_size > MAX_READ_BYTES:
        content = path.read_bytes()[:MAX_READ_BYTES].decode("utf-8", errors="replace")
        truncated = True
    else:
        raw = path.read_bytes()
        try:
            content, truncated = raw.decode("utf-8"), False
        except UnicodeDecodeError:
            content, truncated = "（二进制文件，未在编辑器内预览）", False
    return {
        "path": path.relative_to(root).as_posix(),
        "content": content,
        "language": _language(path),
        "editable": path.relative_to(root).as_posix() in EDITABLE_FILES,
        "truncated": truncated,
        "size": path.stat().st_size,
        "updated_at": _iso(path.stat().st_mtime),
    }


def write_file(strategy: StrategySnapshot, relative: str, content: str) -> dict[str, Any]:
    root = ensure(strategy)
    path = safe_path(root, relative)
    if relative.strip().replace("\\", "/") not in EDITABLE_FILES:
        raise WorkspaceError(f"{relative} 是只读文件；策略代码请改 strategy.py")
    _write_text(path, content)
    return read_file(strategy, relative)


# --------------------------------------------------------------------------- 打开


def _expand(candidate: str) -> str:
    return os.path.expandvars(candidate) if os.name == "nt" else os.path.expanduser(candidate)


def _search_path() -> str | None:
    """把系统目录补进 PATH 再查可执行文件。

    服务可能是从受限环境（例如被 IDE / 容器 / WSL interop 改写过的 PATH）里拉起来的，
    此时 ``shutil.which("explorer")`` 会查不到本来一定存在的程序，导致「资源管理器」
    被误判为未安装。这里显式把系统目录补上，只用于探测，不改动进程环境。
    """
    current = os.environ.get("PATH", "")
    if os.name != "nt":
        return current or None
    extra: list[str] = []
    for var in ("WINDIR", "SystemRoot"):
        value = os.environ.get(var)
        if value:
            extra += [str(Path(value) / "System32"), value]
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        extra += [str(Path(local_appdata) / "Programs"), local_appdata]
    program_files = os.environ.get("PROGRAMFILES")
    if program_files:
        extra.append(program_files)
    seen = {item.rstrip("\\/").lower() for item in current.split(os.pathsep) if item}
    merged = [item for item in current.split(os.pathsep) if item]
    for item in extra:
        key = item.rstrip("\\/").lower()
        if key not in seen:
            seen.add(key)
            merged.append(item)
    return os.pathsep.join(merged) or None


def _resolve_editor(spec: _EditorSpec) -> str | None:
    for command in spec.commands:
        found = shutil.which(command, path=_search_path())
        if found:
            return found
    for candidate in spec.candidates:
        expanded = _expand(candidate)
        if "%" not in expanded and Path(expanded).exists():
            return expanded
    return None


def detect_editors() -> dict[str, str]:
    """返回 ``{编辑器 key: 可执行文件路径}``，不可用的值为空串。"""
    detected: dict[str, str] = {}
    for spec in (*EDITORS, EXPLORER_SPEC):
        detected[spec.key] = _resolve_editor(spec) or ""
    return detected


def editor_catalog() -> list[dict[str, Any]]:
    detected = detect_editors()
    items = [
        {
            "key": spec.key,
            "label": spec.label,
            "available": bool(detected.get(spec.key)),
            "command": detected.get(spec.key, ""),
        }
        for spec in (*EDITORS, EXPLORER_SPEC)
    ]
    custom = str(getattr(settings, "strategy_editor_command", "") or "").strip()
    if custom:
        items.insert(
            0,
            {
                "key": "custom",
                "label": f"自定义命令（{custom}）",
                "available": True,
                "command": custom,
            },
        )
    return items


def default_editor() -> str:
    configured = str(getattr(settings, "strategy_editor", "auto") or "auto").strip().lower()
    available = detect_editors()
    if configured and configured not in {"auto", "none"}:
        return configured
    if configured == "none":
        return "none"
    for key in EDITOR_ORDER:
        if available.get(key):
            return key
    return "explorer"


def _spec_for(key: str) -> _EditorSpec | None:
    for spec in (*EDITORS, EXPLORER_SPEC):
        if spec.key == key:
            return spec
    return None


def _spawn(command: str, args: list[str], cwd: Path) -> None:
    """启动外部程序；Windows 下 .cmd/.bat 需要经 cmd.exe 才能执行。"""
    if os.name == "nt" and command.lower().endswith((".cmd", ".bat")):
        argv = ["cmd.exe", "/c", command, *args]
    else:
        argv = [command, *args]
    creationflags = 0
    if os.name == "nt" and Path(command).name.lower() not in ("explorer.exe", "explorer"):
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(  # noqa: S603 - 命令来自本地配置，非用户输入
        argv,
        cwd=str(cwd),
        creationflags=creationflags,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def open_in_editor(
    strategy: StrategySnapshot,
    *,
    editor: str | None = None,
    relative: str | None = None,
    launch: bool = True,
) -> dict[str, Any]:
    """用指定编辑器打开策略目录（或目录内的某个文件）。"""
    root = ensure(strategy)
    key = (editor or "").strip().lower() or default_editor()
    target = safe_path(root, relative) if relative else root
    if not target.exists():
        raise WorkspaceError(f"路径不存在：{relative}")

    catalog = {item["key"]: item for item in editor_catalog()}
    chosen = catalog.get(key)
    if chosen is None:
        raise WorkspaceError(f"未知的编辑器：{key}")
    if key == "none":
        return {
            "ok": True,
            "editor": "none",
            "label": "不启动程序",
            "path": str(target),
            "command": "",
            "message": "已按要求只返回路径，没有启动外部程序",
        }
    if not chosen["available"]:
        fallback = default_editor()
        if fallback != key and catalog.get(fallback, {}).get("available"):
            return {
                **open_in_editor(strategy, editor=fallback, relative=relative, launch=launch),
                "message": f"{chosen['label']} 未安装，已改用 {catalog[fallback]['label']}",
            }
        return {
            "ok": False,
            "editor": key,
            "label": chosen["label"],
            "path": str(target),
            "command": "",
            "message": f"没有找到 {chosen['label']}，可在设置里指定编辑器命令",
        }

    command = chosen["command"]
    spec = _spec_for(key)
    if key == "custom":
        template = command
        heading = template.replace("{path}", str(target))
        parts = heading.split()
        command, args = parts[0], parts[1:]
    else:
        args = [
            item.replace("{path}", str(target)) for item in (spec.args if spec else ("{path}",))
        ]
    if not launch:
        return {
            "ok": True,
            "editor": key,
            "label": chosen["label"],
            "path": str(target),
            "command": " ".join([command, *args]),
            "message": "未启动外部程序（launch=false）",
        }
    try:
        _spawn(command, args, root if root.is_dir() else root.parent)
    except OSError as exc:
        logger.warning("打开策略目录失败：{}", exc)
        return {
            "ok": False,
            "editor": key,
            "label": chosen["label"],
            "path": str(target),
            "command": command,
            "message": f"启动失败：{exc}",
        }
    return {
        "ok": True,
        "editor": key,
        "label": chosen["label"],
        "path": str(target),
        "command": " ".join([command, *args]),
        "message": f"已用 {chosen['label']} 打开",
    }


def relative_root() -> str:
    """相对 ``backend/`` 的展示路径（界面上更好读）。"""
    root = settings.strategy_root
    try:
        return root.relative_to(BASE_DIR).as_posix()
    except ValueError:  # pragma: no cover - 目录被改到 backend 之外
        return str(root)


__all__ = [
    "EDITABLE_FILES",
    "StrategySnapshot",
    "VersionSnapshot",
    "WorkspaceError",
    "append_debug_log",
    "archive",
    "default_editor",
    "detect_editors",
    "dir_for_id",
    "directory_name",
    "editor_catalog",
    "ensure",
    "list_entries",
    "open_in_editor",
    "read_file",
    "record_backtest",
    "relative_root",
    "root_for",
    "safe_path",
    "snapshot",
    "sync_many",
    "sync_meta",
    "sync_versions",
    "write_file",
]
