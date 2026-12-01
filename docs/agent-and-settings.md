# 设置页与 AI 问答

本文档说明「界面左下角设置按钮 + 配置项」「自然语言问答生成策略并回测」
「策略生成与回测的衔接方式」「配置信息的安全存储与生效机制」四件事的实现口径。

## 1. 设置入口与配置项

入口有两个，指向同一个路由：

- 左侧边栏**左下角**的「设置」按钮（位于数据模式标签上方）；
- 快速路由 `/settings`（`frontend/src/views/SettingsView.vue`）。

页面按分组渲染，配置项定义集中在
`backend/app/services/appconfig/schema.py` 的 `FIELDS`
（新增一项只需加一条 `FieldSpec`，前后端与文档无需改结构）。

### 1.1 数据通道（akshare 内置 + 可选 API Key）

| 配置项 | 键 | 类型 | 加密 | 作用 |
| --- | --- | --- | --- | --- |
| 启用 akshare 通道 | `akshare.enabled` | 开关 | 否 | 内置主通道，免费、无需密钥，覆盖六大市场 |
| akshare 站点偏好 | `akshare.prefer` | 枚举 | 否 | `auto` / `em`（东方财富优先）/ `sina`（新浪优先） |
| akshare 请求超时 | `akshare.timeout` | 浮点 | 否 | 单次取数超时（秒），超时后降级到下一个来源 |
| 全市场快照缓存 | `akshare.spot_ttl` | 浮点 | 否 | 搜索 / 列表页快照缓存秒数 |
| Fuyao API Key | `fuyao.api_key` | 密钥 | 是 | 同花顺 A 股日线；通过官方 `marketdb` Python SDK 取数，Key 在 <https://fuyao.aicubes.cn/admin/> 签发 |
| Fuyao SDK 超时 | `fuyao.timeout` | 浮点 | 否 | 传给官方 `RestProvider` 的单请求超时，默认 30 秒 |
| OANDA v20 Token | `oanda.token` | 密钥 | 是 | 外汇 / 贵金属 K 线与报价 |
| OANDA 账户 ID | `oanda.account_id` | 文本 | 是 | 可选，用于账户 pricing 实时报价 |
| OANDA 环境 | `oanda.env` | 枚举 | 否 | `practice` / `live` |
| Polygon.io API Key | `polygon.api_key` | 密钥 | 是 | 美股行情 |
| 启用 IB | `ib.enabled` | 开关 | 否 | 是否接入 Interactive Brokers |
| IB 主机 / 端口 / Client ID | `ib.host` / `ib.port` / `ib.client_id` | 文本 / 整数 | 否 | TWS 或 IB Gateway 连接参数 |

akshare 是默认的行情通道：免费、无需密钥，覆盖 A 股 / 期货 / 贵金属 / 外汇 / 美股 / 港股，
文档见 <https://akshare.akfamily.xyz/index.html>。
未填写的第三方源会被 `provider_status()` 标记为不可用并在行情链路中自动跳过，
链路依次尝试「本地行情库 → 已配置的第三方源 → akshare → 合成行情」。
Fuyao SDK 当前公开能力覆盖 A 股日线；分钟线、盘口和其它市场会按未命中处理并继续降级。

### 1.2 大模型（URL 与 API Key）

| 配置项 | 键 | 说明 |
| --- | --- | --- |
| 模型服务提供商 | `llm.provider` | 预设：OpenAI / DeepSeek / OpenCode Go / OpenRouter / 阿里云百炼 / Kimi / 智谱 / 硅基流动 / 火山方舟 / Groq / Together / Ollama / 自定义 |
| 接口地址（Base URL） | `llm.base_url` | OpenAI 兼容的根地址，例如 `https://api.openai.com/v1`；只填域名时自动补 `/v1` |
| API Key | `llm.api_key` | 加密存储，接口只回显掩码 |
| 模型名称 | `llm.model` | 传给接口 `model` 字段，需与网关支持的一致 |
| 采样温度 | `llm.temperature` | 生成代码建议 0 ~ 0.3 |
| 单次最大 Token | `llm.max_tokens` | 默认 4000 |
| 请求超时（秒） | `llm.timeout` | 默认 180 |

提供商目录由后端 `app/services/agent/providers.py` 提供，设置页选中预设后会自动填入
Base URL 和常用模型，但二者始终可手动覆盖，因此也能接公司网关、vLLM、LM Studio、
One API 或任意 OpenAI Chat Completions 兼容地址。

- **OpenCode Go**：Base URL 为 `https://opencode.ai/inference/go/openai/v1`，
  支持 Go / Go Plus / Go Teams；模型使用 `kimi-k3`、`deepseek-v4.1-flash` 等 Console ID。
  请求会自动带稳定的 `x-opencode-session-id` 和平台 User-Agent。
- **Ollama**：默认 `http://127.0.0.1:11434/v1`，允许不填写 API Key。
- **自定义 URL**：可选择「自定义 / OpenAI 兼容」并填写完整根地址；
  本地 `localhost` / `127.0.0.1` 地址在省略协议时自动使用 `http`。

### 1.3 行情模式与 Agent 行为

| 配置项 | 键 | 默认 | 说明 |
| --- | --- | --- | --- |
| 行情模式 | `data.mode` | `live` | `live` 只用真实源；`auto` 仅允许界面降级；`sim` 只用合成行情 |
| 回测仅真实行情 | `data.backtest_real_only` | 开 | 模拟来源和来源不明的本地缓存不得进入正式回测 |
| 启动同步后再就绪 | `sync.block_startup` | 开 | 等最新 A 股/期货真实行情入库后才开放服务 |
| 历史行情起始日期 | `sync.history_start` | 空 | 日线首次下载 / 全量校准起点；留空表示上市以来或数据源最早数据 |
| 启用本地行情库 | `store.enabled` | 开 | 历史回测优先读本地 Parquet |
| 远程取数写穿 | `store.write_through` | 开 | 远程取数成功自动落库 |
| 启用问答 Agent | `agent.enabled` | 开 | 关闭后问答接口直接返回提示 |
| 生成后自动回测 | `agent.auto_backtest` | 开 | 关闭后只产出代码与参数 |
| 自动保存为策略 | `agent.auto_save_strategy` | 开 | 生成结果落成策略记录，可继续迭代 |
| 默认回测 K 线数 | `agent.default_bars` | 500 | Agent 未指定时的取数长度 |
| Agent 最大步数 | `agent.max_steps` | 25 | LangGraph 递归上限，限制工具调用轮次 |
| 启用仿真运行中心 | `strategy.simulation_enabled` | 开 | 关闭后仿真账户保留但不会自动恢复或执行 |
| 仿真调度轮询（秒） | `strategy.simulation_poll_seconds` | 15 | 后台检查到期账户的间隔 |
| 仿真行情拉取间隔（秒） | `strategy.simulation_market_refresh_seconds` | 1800 | 新建仿真账户默认每 30 分钟强制拉取最新行情并重跑；发布时可单独覆盖 |
| 仿真损益刷新（秒） | `strategy.simulation_pnl_refresh_seconds` | 1800 | 闲置账户盯市、损益与权益快照的默认间隔 |
| 仿真默认历史窗口 | `strategy.simulation_default_bars` | 800 | 策略求值时默认加载的 K 线根数 |

### 1.4 页面上的辅助操作

- **连通性自检**：数据源分组提供 akshare / Fuyao / OANDA / Polygon / IB 按钮，
  大模型分组提供「测试连通」。自检会真实发起一次最小请求
  （数据源取 5 根日线，大模型发一条 `ping`）并回显耗时与结果。
- **未保存提示**：字段右上角标签显示 `未保存 / 已保存 / 环境变量 / 默认值`，
  「保存并生效」按钮上显示待保存项数量。
- **清除**：点击字段右侧「清除」并保存，即删除该项配置并回落到环境变量 / 默认值。

## 2. 配置信息的安全存储

### 2.1 落盘结构

配置文件为 `backend/data/settings.json`：

```json
{
  "version": 1,
  "updated_at": "2026-09-18T23:16:31",
  "values":  { "llm.base_url": "https://api.openai.com/v1", "oanda.env": "practice" },
  "secrets": { "llm.api_key": "gAAAAA...", "polygon.api_key": "gAAAAA..." }
}
```

- 非敏感项（URL、模型名、枚举、开关、端口等）明文保存，便于排查；
- 敏感项一律进入 `secrets` 并以 **Fernet（AES-128-CBC + HMAC-SHA256）** 加密；
- 写入使用「临时文件 + 原子替换」，避免半截文件。

### 2.2 主密钥管理

优先级从高到低：

1. 环境变量 `QUANT_SECRET_KEY`（容器 / 生产推荐），经 SHA-256 派生为 Fernet key；
2. 本地密钥文件 `backend/data/.settings.key`，首次启动自动生成，并尽量设为仅当前用户可读。

密钥文件丢失或更换后，历史密文无法解密，此时该项按「未配置」处理（不会抛异常）；
页面的安全卡片会显示当前主密钥来源，便于确认。

### 2.3 明文暴露面控制

- `GET /api/v1/settings` **只回显掩码**（`sk-a****9f2c`）与 `configured` 标记，从不下发明文；
- 保存时若提交的敏感值恰好等于当前掩码，视为「未修改」而忽略，避免把掩码写成新密钥；
- 日志、异常信息中不打印密钥内容；
- 前端把密钥输入框设为密码类型，并只在用户真正编辑过的字段上提交。

> 这是「本地文件级」保护：避免密钥明文散落在配置文件中。
> 生产环境应把主密钥托管到 KMS / 系统钥匙串，并限制配置文件与密钥文件的访问权限。

## 3. 配置的生效机制

保存成功即热生效，**不需要重启后端**：

1. `AppConfigStore.update()` 校验并加密写入 `settings.json`；
2. `apply()` 把每一项写入全局 `Settings` 对象：
   - 已保存项取保存值；
   - 未保存项回落「环境变量 → 启动基线 / 默认值」，
     因此清除某项后不会残留旧值；
3. 依次失效运行时缓存：
   - `cache.invalidate()` 清空行情 TTL 缓存；
   - `market.registry.reset_adapters()` 丢弃已构建的行情适配器，
     下一次请求按新配置的 provider 重新组装取数链路；
   - `invalidate_agent_cache()` 丢弃 Deep Agent 实例，使新的模型 / URL / Key 立即用于下一轮问答。

行情通道的可用性判断（`akshare_source.availability()`、各 provider 的 `availability()`）
本身就在每次调用时读取全局 `Settings`，因此保存后 `/api/v1/data/providers`
的可用状态会立刻翻转。

## 4. AI 问答页

入口：左侧菜单「AI 问答」（路由 `/qa`，`frontend/src/views/AgentView.vue`）。

### 4.1 交互流程

1. **设定回测上下文**（可选）：市场、标的、周期、K 线数；留空则由 Agent 自行决定并在答复中说明。
2. **输入自然语言需求**：例如「用 RSI 做 EURUSD 小时级反转策略，超卖买入、回到中位卖出」；
   也可以点快捷示例。Enter 发送，Shift+Enter 换行。
3. **实时进度**：页面按 SSE 事件流渲染「理解需求 → 规划 → 调用工具（行情概览 / 代码校验 / 试跑回测）
   → 生成代码 → 自动回测」，工具调用与模型增量输出都会即时出现。
4. **产出展示**：自然语言说明 + 完整策略代码（含参数声明）+ 回测指标卡 + 收益 / 回撤曲线 +
   逐笔成交与日志。
5. **后续操作**：「复制」代码；「策略面板」跳到 `/strategies/{id}/panel` 继续调参；
   「回测中心」带 `strategy_id` 跳到回测页复跑或改费用参数。

多轮对话：后端使用 LangGraph `MemorySaver` 按 `thread_id` 保存上下文，
同一页面内追问（例如「把慢线改成 60 再回测」）会复用上一轮上下文；
点「新建会话」会重置 `thread_id`（开一条新线索，旧记录保留在历史列表里）。

### 4.2 历史会话

每一次问答（无论走 Agent、规则兜底还是中断报错）都会落库，刷新页面、重启服务后仍在：

- 表结构：`qa_sessions`（一个 `thread_id` 一条会话，存标题 / 最近市场标的 / 轮次 / 预览），
  `qa_turns`（会话里的每一轮，`payload` 是问题 + 代码 + 校验结果 + 回测快照的完整 JSON），
  唯一约束 `(session_id, seq)`。
- 写入时机：SSE 流结束时由 `app/services/agent/history.py` 的 `QaRecorder` 汇总落库；
  用户中途关页面（客户端断开）时用 `asyncio.shield` 把写库放到后台跑完，
  已产生的半截结果同样会保留。落库失败只记日志，不影响问答本身。
- 接口：`GET /agent/sessions`（列表，按更新时间倒序）、`GET /agent/sessions/{id}`（含全部轮次）、
  `DELETE /agent/sessions/{id}`（删单条）、`DELETE /agent/sessions`（清空）。
- 前端：问答页左侧「历史会话」面板展示标题 / 预览 / 轮次 / 时间，点击即回读整段对话并
  恢复该会话的市场、标的与周期，可直接接着追问；hover 右侧垃圾桶删单条，
  表头「清空」删除全部。输入框内右下角的圆形按钮发送（Enter 同效），
  下方小字提示「Enter 发送 · Shift+Enter 换行」。

### 4.3 事件流

`POST /api/v1/agent/chat` 以 `text/event-stream` 返回，每个事件是一行 `data: {json}`：

| `type` | 关键字段 | 前端表现 |
| --- | --- | --- |
| `stage` | `stage`, `label` | 进度条目 |
| `session` | `thread_id` | 记录多轮会话 |
| `tool` | `tool`, `status`, `detail` | 工具调用条目（进行中 / 完成） |
| `token` | `text` | 生成过程中的增量文本 |
| `code` | `code`, `validated`, `param_specs` | 代码卡片与参数标签 |
| `strategy` | `id`, `name`, `market`, `symbol`, `period` | 策略跳转入口 |
| `backtest` | `run_id`, `metrics`, `equity_curve`, `trades`, `logs` | 指标卡、曲线、成交、日志 |
| `message` | `content`, `mode` | 最终说明（`mode=agent` 或 `fallback`） |
| `warning` / `error` | `message` | 黄色 / 红色提示 |
| `done` | — | 结束本轮 |

## 5. 策略生成与回测的衔接

### 5.1 策略代码契约

Agent 产出的代码必须满足平台现有约定（与策略面板 / 回测中心完全一致）：

```python
from akquant import IntParam, Strategy


class AkQuantStrategy(Strategy):
    fast = IntParam(5, ge=2, le=120, title="快线周期")

    @classmethod
    def evaluate_signals(cls, df, params):
        # df: time/open/high/low/close/volume/amount/open_interest
        # 返回与 df.index 对齐的目标仓位：1 做多 / 0 空仓 / -1 做空
        return signal

    def on_bar(self, bar):
        # AKQuant 原生回测 / paper 仿真入口
        ...
```

沙箱只允许导入 `akquant` / `numpy` / `pandas` / `talib` / `math` / `typing`，禁止文件、网络与子进程；
MA、EMA、RSI、MACD、BOLL、KDJ、ATR、CCI、WILLR 等标准技术指标必须通过
`talib` 计算，不能用 pandas `rolling` / `ewm` / `pct_change` 自行重写。
参数使用 AKQuant 内联 `IntParam` / `FloatParam` / `BoolParam` 声明，
`evaluate_signals` 是平台信号预览与既有国内撮合引擎的兼容入口。
`domestic` 引擎把信号平移一根 K 线、在下一根开盘成交，并按 A 股/期货账户规则
计算保证金、费用与净值。策略本身仍不能引入未来函数；A 股/期货正式回测默认拒绝
模拟行情。

### 5.2 内置 deepagents 与工具

系统在 `pyproject.toml` 中固定依赖 `deepagents`，运行时由
`app/services/agent/service.py::build_agent()` 通过
`create_deep_agent(model=..., tools=..., system_prompt=..., checkpointer=MemorySaver())`
构造，并缓存于进程内（配置变更时失效重建）。

除 Deep Agents 自带的规划 / 文件系统 / 子任务工具外，平台注册了 4 个量化工具
（`app/services/agent/tools.py`）：

| 工具 | 作用 |
| --- | --- |
| `list_markets` | 列出市场、默认品种、可用周期 |
| `get_market_overview` | 取一段真实 K 线并返回趋势 / 波动 / 区间统计，供选参数参考 |
| `validate_strategy_code` | 按契约校验代码，返回参数声明或错误清单（Agent 必须迭代到通过） |
| `preview_backtest` | 用统一回测内核试跑（不落库），返回核心指标供 Agent 自检 |

### 5.3 编排流水线（确定性衔接）

模型输出不直接作为回测输入，而是经过编排层固定流程：

```
用户自然语言
  → Deep Agent（理解 + 写代码 + 工具自检，流式上报）
  → 解析最终代码（```python 代码块，兜底取工具调用参数）
  → 服务端二次校验 strategy_runtime.load()
  → 自动保存策略（Strategy + StrategyVersion，代码与默认参数入库）
  → 调用统一回测内核 services/backtest/runner.execute()
      load_bars → strategy_runtime.generate_signals → FastVectorEngine
      → BacktestRun 落库（equity_curve / trades / metrics / logs）
  → 以 SSE 事件回传代码、策略 ID、run_id 与指标
```

关键点：`runner.execute()` 就是回测中心 `POST /api/v1/backtests` 使用的同一段内核，
因此「问答页生成的策略」与「手动回测」在撮合口径、费用处理、指标算法、结果持久化上完全同源，
问答产出的 `run_id` 可以直接在回测中心查询、复跑与对比。

### 5.4 降级与错误处理

| 情况 | 行为 |
| --- | --- |
| 未配置大模型 API Key | 按关键词匹配内置模板（均线 / RSI / 突破 / 动量），走同一条校验 + 回测 + 落库流程，并在事件流中给出 `warning` 与说明 |
| 大模型调用失败 / 超时 | 捕获异常并降级到上述规则模板，提示失败原因 |
| 生成的代码校验不通过 | 发送 `error` 事件并终止本轮，不落库、不回测 |
| 回测失败（数据为空 / 策略异常） | 发送 `error` 事件；若已保存策略则保留策略记录，便于在策略面板继续修改 |
| Agent 被关闭 | 直接返回提示，引导到设置页开启 |

## 6. 接口清单

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/settings` | 读取配置（敏感项掩码） |
| PUT | `/api/v1/settings` | 保存配置并热生效（`values` 增量提交，`clear` 显式清除） |
| POST | `/api/v1/settings/test` | 连通性自检（`llm` / `akshare` / `fuyao` / `oanda` / `polygon` / `ib`） |
| GET | `/api/v1/agent/status` | Agent 状态（框架版本、模型、是否已配置、自动回测开关） |
| POST | `/api/v1/agent/chat` | SSE：问答 → 生成策略 → 自动回测 |
