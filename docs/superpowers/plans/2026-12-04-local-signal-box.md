# 本地信号盒子（Local Signal Box）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在平台内新增一个「本地信号盒子」通知渠道：与企业微信同级配置、原样接收同一条消息、可查看历史与当前消息，并让页面里的浏览器通知触发 Windows 右下角系统提示。

**Architecture:** 把本地盒子做成 `CHANNELS` 里的第 4 个投递渠道：消息在 `send_channel("local", text, meta=...)` 处落库到新表 `local_signal_messages`，通过 3 个只读/标记已读的 REST 接口供前端轮询；前端用 Pinia store 每 5 秒拉增量，抽屉里按企业微信原文渲染，新消息同时调用浏览器 `Notification` API 弹出（Windows 上即系统通知）。

**Tech Stack:** FastAPI + SQLAlchemy(async) + SQLite、Vue 3 + Pinia + Element Plus、浏览器 Notification API。

**Spec:** 本文件「需求」章节（原始需求：用户 2026-12-04 消息）。

## 需求

1. 设置页新增「本地信号盒子」区块，与企业微信**同一层级**（同一 group、相邻 section）。
2. 盒子能查看**历史消息**与**当前消息**（最新在前、未读标记、可翻页）。
3. 盒子收到的内容与发往企业微信的**完全一致**（同一条 `message` 字符串，含换行）。
4. 页面收到新消息时，浏览器通知要能弹出 **Windows 右下角系统提示**。
5. 不改变现有企业微信/邮件/飞书的任何行为；盒子关闭时不产生任何记录。

## Global Constraints

- 后端 Python 3.11，异步 SQLAlchemy；新表由 `init_db()` 的 `Base.metadata.create_all` 自动创建，不写迁移脚本。
- 所有面向用户的文案用中文；字段命名沿用现有风格（`notify_<channel>_<field>` / `notify.<channel>.<field>`）。
- 任何 `backend/` 代码改动后必须 `.\scripts\serve.ps1 restart -Target backend`，并确认 `GET /api/v1/system/info` 返回 200。
- 前端页面由 Vite dev（`127.0.0.1:5175`）提供，HMR 生效；提交前必须 `npm run typecheck` 通过。
- 消息体长度上限沿用企业微信口径：`2000` 字符（`send_wecom` 已截断，盒子保存原文即可）。
- 新渠道默认关闭（`notify_local_enabled: false`），避免升级后立刻写入数据。

## Review Focus

- **渠道关闭却仍在收货**：`notify.local.enabled=false` 时，任何路径（仿真推送、策略信号、手动重发）都不得写入 `local_signal_messages`——用户关掉开关的预期是"完全静默"。
- **多标签页重复弹窗**：同一浏览器开两个标签页时，两边都会轮询；只有 leader 标签页能弹系统通知，否则 Windows 会连弹两条。
- **历史无限增长**：长期运行后表会累积几万条；保存时必须按保留天数 + 条数上限裁剪，列表接口也必须分页。
- **通知权限被拒绝**：用户拒绝浏览器通知后，开关必须回到关闭态并给出说明，不能反复请求权限或抛未捕获异常。
- **长文本换行渲染**：企业微信消息是多行文本，抽屉里必须原样保留换行与缩进（`white-space: pre-wrap` + 等宽字体），否则"和企微一样"不成立。

---

### Task 1: 本地消息表与存取层

**Files:**
- Modify: `backend/app/db/models.py`（文件末尾新增模型）
- Create: `backend/app/services/notify/local_store.py`
- Test: `backend/tests/test_notify_local_box.py`

**Interfaces:**
- Consumes: `app.db.session.SessionFactory`、`app.db.models.Base`
- Produces:
  - `class LocalSignalMessage(Base)`，表名 `local_signal_messages`，字段 `id/kind/source/title/body/created_at/read_at`
  - `async def save_message(text: str, *, kind: str = "simulation", source: str = "") -> int`
  - `async def list_messages(*, limit: int = 50, before_id: int | None = None) -> list[LocalSignalMessage]`
  - `async def unread_count() -> int`
  - `async def latest_id() -> int`
  - `async def mark_read(*, ids: list[int] | None = None) -> int`（`ids=None` 表示全部已读）
  - `async def trim(*, keep_days: int = 30, max_rows: int = 1000) -> int`

- [ ] **Step 1: 写失败测试**

```python
# backend/tests/test_notify_local_box.py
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

    assert await mark_read() >= 1
    assert await unread_count() == 0


async def test_local_store_trims_old_rows() -> None:
    await init_db()
    await save_message("【测试】旧消息", kind="test")
    assert await trim(keep_days=0) >= 1
    assert await list_messages(limit=5) == []
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend; .\.venv\Scripts\python.exe -m pytest tests/test_notify_local_box.py -q`
Expected: FAIL，`ModuleNotFoundError: app.services.notify.local_store`

- [ ] **Step 3: 建模并实现存取函数**

`LocalSignalMessage` 字段：`kind: String(16)`、`source: String(64)`、`title: String(128)`、`body: Text`、`created_at: DateTime(timezone=True)`（`index=True`，默认 `datetime.now`）、`read_at: DateTime(timezone=True) | None`。

`local_store.py` 要求：
- `save_message` 自己开 `SessionFactory()`；`title` 取第一行 `【…】` 去掉书名号，取不到则截前 40 字符；`body` 存原文；保存后调用 `trim(keep_days=settings.notify_local_keep_days)`。
- `list_messages` 按 `id desc`，`before_id` 用于翻页（`id < before_id`），`limit` 夹在 1..200。
- `mark_read` 只更新 `read_at IS NULL` 的行，返回更新条数。
- `trim` 删除 `created_at < now - keep_days` 的行，并在超过 `max_rows` 时删除最旧的溢出部分，返回删除条数。
- SQLite 写锁冲突时（`OperationalError` 含 `locked`）等待 50ms 重试一次。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend; .\.venv\Scripts\python.exe -m pytest tests/test_notify_local_box.py -q`
Expected: 2 passed

- [ ] **Step 5: 提交**

```bash
git add backend/app/db/models.py backend/app/services/notify/local_store.py backend/tests/test_notify_local_box.py
git commit -m "feat(notify): add local signal message store"
```

---

### Task 2: 把 local 接入通知渠道

**Files:**
- Modify: `backend/app/services/notify/channels.py:21-26,240-248`
- Modify: `backend/app/services/notify/service.py:32-41,134-142,189-198`
- Modify: `backend/app/services/simulation/signal_push.py:1155-1179`
- Modify: `backend/app/core/config.py`（notify 字段区）
- Test: `backend/tests/test_notify_local_box.py`

**Interfaces:**
- Consumes: Task 1 的 `save_message`
- Produces:
  - `CHANNELS = ("email", "feishu", "wecom", "local")`，`CHANNEL_LABELS["local"] = "本地信号盒子"`
  - `async def send_channel(channel: str, text: str, *, meta: dict[str, Any] | None = None) -> None`
  - `settings.notify_local_enabled: bool`、`settings.notify_local_keep_days: int`
  - `_channel_enabled` 增加 `"local": bool(settings.notify_local_enabled)`

- [ ] **Step 1: 写失败测试**

```python
import pytest
from app.core.config import settings
from app.services.notify.channels import send_channel


async def test_send_channel_local_persists_exact_text() -> None:
    await init_db()
    text = "【策略A · 收盘】2026-12-04\n开多｜仓位 20.00%｜价格 4.12"
    await send_channel("local", text, meta={"kind": "simulation", "source": "sim-1"})
    row = (await list_messages(limit=1))[0]
    assert row.body == text
    assert row.kind == "simulation"
    assert row.source == "sim-1"


async def test_local_channel_disabled_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    await init_db()
    monkeypatch.setattr(settings, "notify_local_enabled", False)
    from app.services.notify.service import enabled_channels

    assert "local" not in enabled_channels()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend; .\.venv\Scripts\python.exe -m pytest tests/test_notify_local_box.py -q -k local_channel or exact_text`
Expected: FAIL，`KeyError: 'local'` 或断言失败（`local` 不在 CHANNELS）

- [ ] **Step 3: 实现渠道接线**

- `channels.py`：`CHANNELS` 加 `"local"`，`CHANNEL_LABELS` 加 `"本地信号盒子"`；`send_channel` 增加 `meta` 关键字参数，`local` 分支调用 `save_message(text, kind=meta.get("kind","test"), source=meta.get("source",""))`，其它渠道忽略 `meta`。
- `service.py`：`_channel_enabled` 增加 local；`send_one` 调用改为 `send_channel(channel, text, meta={"kind": "strategy", "source": f"strategy-{strategy_id}"})`。
- `signal_push.py`：`_deliver(self, message, *, account_id: int = 0)`，内部 `send_channel(channel, message, meta={"kind": "simulation", "source": f"sim-{account_id}"})`；调用处（`push_account` 内 `await self._deliver(message)`）传 `account_id=account.id`。
- `core/config.py`：新增 `notify_local_enabled: bool = False`、`notify_local_keep_days: int = 30`。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend; .\.venv\Scripts\python.exe -m pytest tests/test_notify_local_box.py tests/test_notifications.py tests/test_simulation_runtime.py -q`
Expected: 全部 passed（现有企业微信用例不受影响）

- [ ] **Step 5: 提交**

```bash
git add backend/app/services/notify backend/app/services/simulation/signal_push.py backend/app/core/config.py backend/tests/test_notify_local_box.py
git commit -m "feat(notify): deliver signals into local box channel"
```

---

### Task 3: 盒子读取 API

**Files:**
- Modify: `backend/app/schemas/notify.py`
- Modify: `backend/app/api/v1/notifications.py`
- Test: `backend/tests/test_notify_local_box.py`

**Interfaces:**
- Consumes: Task 1 的 `list_messages / unread_count / latest_id / mark_read`
- Produces（HTTP，前缀 `/api/v1`）:
  - `GET /notifications/local?limit=50&before_id=` → `{"items": [LocalSignalMessageRead], "unread": int, "has_more": bool}`
  - `GET /notifications/local/unread` → `{"unread": int, "latest_id": int}`
  - `POST /notifications/local/read` body `{"ids": [int] | null, "all": bool}` → `{"updated": int, "unread": int}`

- [ ] **Step 1: 写失败测试**

```python
import httpx


async def test_local_box_api_lists_and_marks_read(client: httpx.AsyncClient) -> None:
    await save_message("【测试 · 收盘】2026-12-04\n空仓", kind="test")
    payload = (await client.get("/notifications/local?limit=20")).json()
    assert payload["items"][0]["title"] == "测试 · 收盘"
    assert payload["unread"] >= 1

    unread = (await client.get("/notifications/local/unread")).json()
    assert unread["latest_id"] == payload["items"][0]["id"]

    result = (await client.post("/notifications/local/read", json={"all": True})).json()
    assert result["unread"] == 0
```

`client` fixture 复制自 `tests/test_settings_and_agent.py:86-92`（`httpx.ASGITransport(app=app)`、`base_url="http://test/api/v1"`）。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend; .\.venv\Scripts\python.exe -m pytest tests/test_notify_local_box.py -q -k api_lists`
Expected: FAIL，`404 Not Found`

- [ ] **Step 3: 实现 schema 与路由**

- `schemas/notify.py` 新增：`LocalSignalMessageRead(id:int, kind:str, source:str, title:str, body:str, created_at:datetime, read_at:datetime|None)`、`LocalSignalListResponse(items:list[...], unread:int, has_more:bool)`、`LocalUnreadResponse(unread:int, latest_id:int)`、`LocalReadRequest(ids:list[int]|None=None, all:bool=False)`、`LocalReadResponse(updated:int, unread:int)`。
- `notifications.py` 三个路由：列表（`limit` 夹在 1..200，`has_more = len(items) == limit`）；未读计数；标记已读（`all=true` 调 `mark_read()`，否则 `mark_read(ids=payload.ids or [])`）。
- 这三个接口**不加 Bearer 校验**（与 `/settings` 等本地页面接口一致），写在现有 `publish_signal` 之后。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend; .\.venv\Scripts\python.exe -m pytest tests/test_notify_local_box.py -q`
Expected: passed

- [ ] **Step 5: 提交**

```bash
git add backend/app/schemas/notify.py backend/app/api/v1/notifications.py backend/tests/test_notify_local_box.py
git commit -m "feat(api): expose local signal box read endpoints"
```

---

### Task 4: 设置项（与企业微信同级）

**Files:**
- Modify: `backend/app/services/appconfig/schema.py:862-887`（企业微信字段之后插入）
- Modify: `backend/app/services/appconfig/store.py:250-285`（渠道校验）
- Modify: `backend/app/services/appconfig/probe.py:23-32`
- Modify: `backend/app/schemas/appconfig.py:117-128`（`SettingsTestRequest.target`）
- Test: `backend/tests/test_notify_local_box.py`

**Interfaces:**
- Consumes: Task 2 的 `settings.notify_local_enabled`、Task 3 的 store
- Produces:
  - `FieldSpec("notify.local.enabled", label="启用本地信号盒子", kind="bool", default=False, provider="local", section="本地信号盒子")`
  - `FieldSpec("notify.local.keep_days", label="消息保留天数", kind="int", default=30, provider="local", section="本地信号盒子")`
  - `probe("local")` → `probe_channel("local")`，返回 `(True, "本地信号盒子测试消息已发送", {...})`
  - `SettingsTestTarget` 联合类型加入 `"local"`

- [ ] **Step 1: 写失败测试**

```python
async def test_settings_exposes_local_box_next_to_wecom(client: httpx.AsyncClient, isolated_config) -> None:
    view = (await client.get("/settings")).json()
    fields = {field["key"]: field for group in view["groups"] for field in group["fields"]}
    assert fields["notify.local.enabled"]["section"] == "本地信号盒子"
    assert fields["notify.local.enabled"]["provider"] == "local"
    assert fields["notify.wecom.enabled"]["section"] == "企业微信"


async def test_local_box_can_be_the_only_enabled_channel(client: httpx.AsyncClient, isolated_config) -> None:
    response = await client.put(
        "/settings",
        json={"values": {"notify.enabled": True, "notify.api_token": "t", "notify.local.enabled": True}},
    )
    assert response.status_code == 200
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend; .\.venv\Scripts\python.exe -m pytest tests/test_notify_local_box.py -q -k settings_exposes or only_enabled`
Expected: FAIL，`KeyError: 'notify.local.enabled'`

- [ ] **Step 3: 实现配置项**

- `schema.py`：在企业微信两个 FieldSpec 之后追加本地盒子两个字段（section 文案必须严格是 `本地信号盒子`，这样设置页自动排在「企业微信」之后）。
- `store.py`：`any((email, feishu, wecom, local))`，报错文案改为「至少需要开启邮件、飞书、企业微信或本地信号盒子中的一个渠道」；`local` 无需额外校验，`keep_days` 必须 ≥ 1。
- `probe.py`：`if target in {"email", "feishu", "wecom", "local"}`。
- `schemas/appconfig.py`：`Literal[...]` 加 `"local"`。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend; .\.venv\Scripts\python.exe -m pytest tests/test_notify_local_box.py tests/test_settings_and_agent.py -q`
Expected: passed

- [ ] **Step 5: 提交**

```bash
git add backend/app/services/appconfig backend/app/schemas/appconfig.py backend/tests/test_notify_local_box.py
git commit -m "feat(settings): add local signal box channel beside wecom"
```

---

### Task 5: 前端类型、接口与轮询 store

**Files:**
- Modify: `frontend/src/types/index.ts`（文件末尾追加）
- Modify: `frontend/src/api/modules/system.ts:52-65`
- Modify: `frontend/src/api/index.ts`
- Create: `frontend/src/utils/signalBox.ts`
- Create: `frontend/src/stores/signalBox.ts`
- Test: `frontend/tests/signalBox.test.ts`

**Interfaces:**
- Consumes: Task 3 的三个接口
- Produces:
  - `interface LocalSignalMessage { id: number; kind: string; source: string; title: string; body: string; created_at: string; read_at: string | null }`
  - `interface LocalSignalList { items: LocalSignalMessage[]; unread: number; has_more: boolean }`
  - `signalBoxApi.list({ limit?, before_id? })`、`.unread()`、`.read({ ids?, all? })`
  - `splitSignalMessage(text: string): { title: string; body: string }`
  - `electLeader(now: number, stored: { at: number; tab: string }, tabId: string): boolean`
  - `canShowDesktopToast(enabled: boolean, permission: string): boolean`
  - `useSignalBoxStore()`：`items/unread/latestId/open/loading/desktop/start()/stop()/refresh()/loadMore()/markRead(id)/markAllRead()/setOpen(v)/enableDesktop()`

- [ ] **Step 1: 写失败测试**

```ts
// frontend/tests/signalBox.test.ts
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { canShowDesktopToast, electLeader, splitSignalMessage } from '../src/utils/signalBox.ts'

describe('signal box helpers', () => {
  it('splits the first bracketed line as title and keeps body newlines', () => {
    const { title, body } = splitSignalMessage(
      '【尾盘强势·三日持有 · 收盘】2026-12-04\n600176 中国巨石：持有\n  └ 成本 30.00',
    )
    assert.equal(title, '尾盘强势·三日持有 · 收盘')
    assert.equal(body, '600176 中国巨石：持有\n  └ 成本 30.00')
  })

  it('elects a single leader tab for desktop toasts', () => {
    assert.equal(electLeader(20_000, { at: 19_000, tab: 'a' }, 'a'), true)
    assert.equal(electLeader(20_000, { at: 19_000, tab: 'b' }, 'a'), false)
    assert.equal(electLeader(20_000, { at: 0, tab: 'b' }, 'a'), true)
  })

  it('never toasts when the switch is off or permission is denied', () => {
    assert.equal(canShowDesktopToast(true, 'granted'), true)
    assert.equal(canShowDesktopToast(true, 'denied'), false)
    assert.equal(canShowDesktopToast(true, 'default'), false)
    assert.equal(canShowDesktopToast(false, 'granted'), false)
  })
})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd frontend; npm test`
Expected: FAIL，`Cannot find module '../src/utils/signalBox.ts'`

- [ ] **Step 3: 实现 utils、api、store**

- `utils/signalBox.ts`：`LEADER_TTL_MS = 12_000`；`splitSignalMessage` 用 `/^【(.+?)】/` 提取标题，body 为去掉首行标题后的剩余文本（`trimEnd()`，保留内部换行）；`electLeader` 规则：`stored.tab === tabId` → true；`now - stored.at > LEADER_TTL_MS` → true；否则 false；`canShowDesktopToast(enabled, permission)` 返回 `enabled && permission === 'granted'`。
- `api/modules/system.ts`：`signalBoxApi` 三个方法走 `request`，列表带 `params`。
- `api/index.ts`：导出 `signalBoxApi`。
- `stores/signalBox.ts`：`POLL_MS = 5000`；`start()` 立即 `refresh()` 并 `setInterval`；`refresh()` 拉 `/local?limit=50`，把 `id > latestId` 且未读的条目在 `canShowDesktopToast(this.desktop, Notification?.permission ?? 'denied')` 与 `electLeader(...)` 都为真时逐条 `new Notification(title, { body, tag: 'local-signal-<id>' })`；轮询时写入 leader 心跳（`localStorage 'qp.signalbox.leader'` = `{at, tab}`）；`enableDesktop()` 调 `Notification.requestPermission()`，拒绝时 `desktop=false` 并返回 `false`；`desktop` 初值读 `localStorage 'qp.signalbox.desktop'`。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd frontend; npm test && npm run typecheck`
Expected: 全部通过

- [ ] **Step 5: 提交**

```bash
git add frontend/src/types/index.ts frontend/src/api frontend/src/utils/signalBox.ts frontend/src/stores/signalBox.ts frontend/tests/signalBox.test.ts
git commit -m "feat(web): add signal box api, polling store and toast helpers"
```

---

### Task 6: 抽屉 UI、设置入口与全局挂载

**Files:**
- Create: `frontend/src/components/SignalBoxDrawer.vue`
- Modify: `frontend/src/views/SettingsView.vue:644-683`（section 头部按钮）、`SettingsView.vue` script
- Modify: `frontend/src/App.vue:144-152,280`
- Test: 手工验证（见 Step 4），类型检查作为门禁

**Interfaces:**
- Consumes: Task 5 的 `useSignalBoxStore`
- Produces: `<SignalBoxDrawer />` 全局组件（自带 `el-drawer`，绑定 `store.open`）

- [ ] **Step 1: 实现抽屉组件**

`SignalBoxDrawer.vue`：
- `<el-drawer :model-value="store.open" size="560px" @update:model-value="store.setOpen($event)">`，标题「本地信号盒子」，副标题显示未读数。
- 头部操作：`全部已读`（`store.markAllRead()`）、`刷新`、`桌面通知` 开关（`store.enableDesktop()`）。
- 列表：`v-for="item in store.items"`，左侧未读圆点（`item.read_at === null`），标题 + `kind` 标签（仿真/策略/测试）+ 时间，正文用 `<pre class="body">{{ item.body }}</pre>`，样式 `white-space: pre-wrap; font-family: var(--qp-font-mono); max-height: 260px; overflow: auto`。
- 点击条目调用 `store.markRead(item.id)`；底部「加载更早」按钮调用 `store.loadMore()`（`has_more` 为 false 时隐藏）。
- 空态：「还没有消息。开启后，仿真和策略信号会在这里留档。」
- 底部提示文案：「桌面通知需要浏览器授权；Windows 若未弹出，请在系统设置 → 通知中允许浏览器通知。」

- [ ] **Step 2: 接入设置页（与企业微信同级）**

在 `SettingsView.vue` 的 `.section-actions` 内新增按钮（放在测试按钮之前）：

```vue
<el-button
  v-if="section.key === '本地信号盒子'"
  size="small"
  type="primary"
  plain
  @click="signalBox.setOpen(true)"
>
  打开信号盒子
  <el-badge v-if="signalBox.unread" :value="signalBox.unread" class="box-badge" />
</el-button>
```

script 中 `import { useSignalBoxStore } from '@/stores/signalBox'` 并 `const signalBox = useSignalBoxStore()`。

- [ ] **Step 3: 全局挂载与轮询**

`App.vue`：`import { useSignalBoxStore } from '@/stores/signalBox'`、`const signalBox = useSignalBoxStore()`；`onMounted` 里 `signalBox.start()`，`onBeforeUnmount` 里 `signalBox.stop()`；模板根节点追加 `<SignalBoxDrawer />`。

- [ ] **Step 4: 类型检查与手工验收**

Run: `cd frontend; npm run typecheck && npm test`
Expected: 通过

手工验收（后端已重启）：
1. 打开 `http://127.0.0.1:5175/settings` → 通知组内「本地信号盒子」出现在「企业微信」之后。
2. 开启「启用本地信号盒子」并保存，点该区块的「测试本地信号盒子」。
3. 打开「信号盒子」抽屉 → 看到测试消息，换行与缩进保持原样。
4. 抽屉里打开「桌面通知」并允许权限 → 再次点测试 → Windows 右下角出现系统通知。
5. 两个标签页同时打开时，只有先获得 leader 的标签页弹通知。

- [ ] **Step 5: 提交**

```bash
git add frontend/src/components/SignalBoxDrawer.vue frontend/src/views/SettingsView.vue frontend/src/App.vue
git commit -m "feat(web): add local signal box drawer and settings entry"
```

---

### Task 7: 端到端联调与文档

**Files:**
- Modify: `backend/config.yaml:186-202`（notify 配置区，补充本地盒子两行）
- Modify: `README.md`（「信号推送」章节补一段「本地信号盒子」）
- Test: 手工 + 接口验证

**Interfaces:**
- Consumes: Task 1–6 全部
- Produces: 可交付的验收记录

- [ ] **Step 1: 补配置与文档**

`config.yaml` 追加：

```yaml
notify_local_enabled: false        # 本地信号盒子：消息落库并在页面查看/弹桌面通知
notify_local_keep_days: 30         # 本地消息保留天数（超出自动清理）
```

`README.md` 在通知渠道说明后补：盒子与企业微信同级、收到的内容完全一致、桌面通知依赖浏览器授权与 Windows 通知设置。

- [ ] **Step 2: 重启后端并探活**

Run: `.\scripts\serve.ps1 restart -Target backend`
Expected: 输出「就绪：/api/v1/system/info 200」

- [ ] **Step 3: 端到端验证**

```powershell
# 1) 触发一条真实仿真推送（账户 7），确认落库
Invoke-RestMethod -Method Post 'http://127.0.0.1:8081/api/v1/runtime/simulations/7/push-signal?slot=close&evaluate=false' | Out-Null
# 2) 读取盒子（应看到该消息，body 与 outbox txt 完全一致）
$box = Invoke-RestMethod 'http://127.0.0.1:8081/api/v1/notifications/local?limit=5'
$box.items[0] | ConvertTo-Json -Depth 4
```

Expected: `items[0].body` 与 `backend/data/signal_outbox/sim-7/<当日>-close.txt` 内容逐字符一致（`Compare-Object` 无差异）。

- [ ] **Step 4: 提交**

```bash
git add backend/config.yaml README.md
git commit -m "docs: document local signal box channel"
```

---

## 自查记录

- 需求 1 → Task 4 + Task 6 Step 2；需求 2 → Task 3 + Task 6 Step 1；需求 3 → Task 2 Step 1 断言 `body == text` + Task 7 Step 3 逐字符比对；需求 4 → Task 5 `electLeader`/Notification + Task 6 Step 4 手工验收；需求 5 → Task 2 关闭态测试 + 现有 notifications 用例回归。
- Review Focus 五条分别落在：Task 2 关闭态测试、Task 5 leader 测试、Task 1 trim 测试、Task 5 `canShowDesktopToast` 拒绝分支测试、Task 6 样式约束与 Task 5 换行断言。
- 类型一致性：后端 `LocalSignalMessageRead` 字段与前端 `LocalSignalMessage` 一一对应；`send_channel(meta=...)` 在三处调用点签名一致。
