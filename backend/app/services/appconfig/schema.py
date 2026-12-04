"""可配置项的字段注册表。

每一项描述「界面字段 -> ``app.core.config.Settings`` 属性」的映射，
同时声明它是否属于敏感信息（需要加密落盘、界面掩码回显）。
新增一个可配置项只需要在这里加一条 ``FieldSpec``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

FieldKind = Literal["str", "bool", "int", "float", "enum", "date"]

GROUP_ORDER = ("datasource", "market", "sync", "strategy", "llm", "notify", "agent")

GROUP_META: dict[str, dict[str, str]] = {
    "datasource": {
        "label": "数据设置 · 数据源",
        "description": (
            "内置 akshare 通道（免费、无需密钥）为默认行情来源；"
            "Fuyao（同花顺）/ OANDA / Polygon / IB 为可选增强源，未配置时自动跳过。"
        ),
    },
    "llm": {
        "label": "大模型设置",
        "description": (
            "支持 OpenAI、DeepSeek、OpenCode Go、OpenRouter、通义千问、Kimi、GLM、"
            "硅基流动、本地 Ollama 与自定义 OpenAI 兼容地址。"
        ),
    },
    "notify": {
        "label": "推送通知",
        "description": (
            "策略产生新的目标仓位后，可并行发送到邮件、飞书自定义机器人和企业微信群机器人。"
            "敏感凭据使用与其它配置相同的 Fernet 加密存储。"
        ),
    },
    "market": {
        "label": "数据设置 · 行情与本地库",
        "description": "控制取数模式与本地 Parquet 行情库的读写。",
    },
    "sync": {
        "label": "数据设置 · 自动同步",
        "description": "默认在服务就绪前拉取最新真实行情，之后按间隔定时同步。",
    },
    "strategy": {
        "label": "策略与仿真",
        "description": (
            "每个策略一个独立目录（strategy.py / versions / backtests / logs），"
            "并可控制策略运行中心的后台仿真循环。"
        ),
    },
    "agent": {
        "label": "问答与回测",
        "description": "控制内置 deepagents 问答页的自动回测与策略保存行为。",
    },
}


@dataclass(frozen=True)
class FieldSpec:
    key: str
    label: str
    group: str
    target: str
    kind: FieldKind
    secret: bool = False
    default: Any = None
    choices: tuple[Any, ...] = field(default_factory=tuple)
    placeholder: str = ""
    description: str = ""
    provider: str = ""
    section: str = ""


FIELDS: tuple[FieldSpec, ...] = (
    # ------------------------------------------------------------ 数据源
    FieldSpec(
        key="datasource.primary",
        label="全局主行情数据源",
        group="datasource",
        target="market_data_source",
        kind="enum",
        default="auto",
        choices=("auto", "akshare", "fuyao", "oanda", "polygon", "ib"),
        description=(
            "统一控制实时报价、K 线、盘口、自选、同步入库与回测的主数据源；"
            "auto=按市场自动择优（已配置增强源优先、AkShare 兜底）。"
        ),
        section="统一行情数据源路由",
    ),
    FieldSpec(
        key="datasource.fallback",
        label="主源异常时自动降级到备用源",
        group="datasource",
        target="market_data_fallback",
        kind="bool",
        default=True,
        description="开启后，主数据源暂不可用或不支持分钟级周期时自动切换到备用通道；关闭则严格只用所选主源。",
        section="统一行情数据源路由",
    ),
    FieldSpec(
        key="datasource.market.a_share",
        label="A 股数据源",
        group="datasource",
        target="market_source_a_share",
        kind="enum",
        default="inherit",
        choices=("inherit", "auto", "akshare", "fuyao"),
        description="inherit=跟随全局主数据源；可单独为 A 股指定 AkShare 或 Fuyao。",
        section="分市场数据源覆盖",
    ),
    FieldSpec(
        key="datasource.market.futures",
        label="国内期货数据源",
        group="datasource",
        target="market_source_futures",
        kind="enum",
        default="inherit",
        choices=("inherit", "auto", "akshare"),
        description="inherit=跟随全局；国内期货主力连续统一使用 AkShare 通道。",
        section="分市场数据源覆盖",
    ),
    FieldSpec(
        key="datasource.market.metals",
        label="贵金属数据源",
        group="datasource",
        target="market_source_metals",
        kind="enum",
        default="inherit",
        choices=("inherit", "auto", "akshare", "oanda", "ib"),
        description="支持 AkShare、OANDA 或 Interactive Brokers。",
        section="分市场数据源覆盖",
    ),
    FieldSpec(
        key="datasource.market.forex",
        label="外汇数据源",
        group="datasource",
        target="market_source_forex",
        kind="enum",
        default="inherit",
        choices=("inherit", "auto", "akshare", "oanda", "ib"),
        description="支持 AkShare、OANDA 或 Interactive Brokers。",
        section="分市场数据源覆盖",
    ),
    FieldSpec(
        key="datasource.market.us_stock",
        label="美股数据源",
        group="datasource",
        target="market_source_us_stock",
        kind="enum",
        default="inherit",
        choices=("inherit", "auto", "akshare", "polygon", "ib"),
        description="支持 AkShare、Polygon.io 或 Interactive Brokers。",
        section="分市场数据源覆盖",
    ),
    FieldSpec(
        key="datasource.market.hk_stock",
        label="港股数据源",
        group="datasource",
        target="market_source_hk_stock",
        kind="enum",
        default="inherit",
        choices=("inherit", "auto", "akshare"),
        description="支持 AkShare 港股通道。",
        section="分市场数据源覆盖",
    ),
    FieldSpec(
        key="akshare.enabled",
        label="启用 akshare 通道",
        group="datasource",
        target="akshare_enabled",
        kind="bool",
        default=True,
        description="akshare 是内置的免费数据通道，覆盖 A 股 / 期货 / 贵金属 / 外汇 / 美股 / 港股。",
        provider="akshare",
        section="AkShare · 内置免费通道",
    ),
    FieldSpec(
        key="akshare.prefer",
        label="akshare 站点偏好",
        group="datasource",
        target="akshare_prefer",
        kind="enum",
        default="auto",
        choices=("auto", "em", "sina"),
        description="auto=按内置顺序；em=东方财富优先；sina=新浪优先（同一标的可多站点互为备份）。",
        provider="akshare",
        section="AkShare · 内置免费通道",
    ),
    FieldSpec(
        key="akshare.timeout",
        label="akshare 请求超时（秒）",
        group="datasource",
        target="akshare_timeout",
        kind="float",
        default=20.0,
        description="所有 akshare 同步取数调用的超时保护，超时后链路自动降级到下一个来源。",
        provider="akshare",
        section="AkShare · 内置免费通道",
    ),
    FieldSpec(
        key="akshare.spot_ttl",
        label="全市场快照缓存（秒）",
        group="datasource",
        target="akshare_spot_ttl",
        kind="float",
        default=60.0,
        description="搜索 / 列表页用的全市场快照缓存时长，调大可减少对上游站点的请求。",
        provider="akshare",
        section="AkShare · 内置免费通道",
    ),
    FieldSpec(
        key="akshare.workers",
        label="行情取数并发（线程数）",
        group="datasource",
        target="akshare_workers",
        kind="int",
        default=6,
        description=(
            "akshare 每个接口都是同步阻塞调用，调大可让多个区块真正并行；"
            "调小可降低被上游限流的概率。生效需重启服务。"
        ),
        provider="akshare",
        section="AkShare · 内置免费通道",
    ),
    FieldSpec(
        key="oanda.token",
        label="OANDA v20 Token",
        group="datasource",
        target="oanda_token",
        kind="str",
        secret=True,
        placeholder="个人访问令牌",
        description="覆盖外汇 / 贵金属，纯 HTTP，无需额外依赖。",
        provider="oanda",
        section="OANDA · 外汇与贵金属",
    ),
    FieldSpec(
        key="oanda.account_id",
        label="OANDA 账户 ID",
        group="datasource",
        target="oanda_account_id",
        kind="str",
        placeholder="例如 101-004-1234567-001",
        description="可选；填写后实时报价走账户 pricing 接口，否则退回分钟线。",
        provider="oanda",
        section="OANDA · 外汇与贵金属",
    ),
    FieldSpec(
        key="oanda.env",
        label="OANDA 环境",
        group="datasource",
        target="oanda_env",
        kind="enum",
        default="practice",
        choices=("practice", "live"),
        description="practice 为模拟环境，接入实盘前请保持 practice。",
        provider="oanda",
        section="OANDA · 外汇与贵金属",
    ),
    FieldSpec(
        key="polygon.api_key",
        label="Polygon.io API Key",
        group="datasource",
        target="polygon_api_key",
        kind="str",
        secret=True,
        placeholder="Polygon dashboard 中的 API Key",
        description="覆盖美股；免费档仅提供 EOD 聚合数据。",
        provider="polygon",
        section="Polygon.io · 美股行情",
    ),
    FieldSpec(
        key="fuyao.api_key",
        label="Fuyao API Key",
        group="datasource",
        target="fuyao_api_key",
        kind="str",
        secret=True,
        placeholder="在同花顺 Fuyao API Key 管理页签发",
        description=(
            "通过官方 marketdb Python SDK 接入同花顺 A 股行情；"
            "获取地址 https://fuyao.aicubes.cn/admin/。Key 加密保存，只回显掩码。"
        ),
        provider="fuyao",
        section="Fuyao · 同花顺金融数据",
    ),
    FieldSpec(
        key="fuyao.timeout",
        label="Fuyao SDK 请求超时（秒）",
        group="datasource",
        target="fuyao_timeout",
        kind="float",
        default=30.0,
        description="传给官方 SDK RestProvider 的 HTTP 超时；SDK 内置限流、退避与业务错误处理。",
        provider="fuyao",
        section="Fuyao · 同花顺金融数据",
    ),
    FieldSpec(
        key="ib.enabled",
        label="启用 Interactive Brokers",
        group="datasource",
        target="ib_enabled",
        kind="bool",
        default=False,
        description="需要本机运行 TWS 或 IB Gateway，并安装 ib_async 可选依赖。",
        provider="ib",
        section="Interactive Brokers · TWS / Gateway",
    ),
    FieldSpec(
        key="ib.host",
        label="IB 主机",
        group="datasource",
        target="ib_host",
        kind="str",
        default="127.0.0.1",
        provider="ib",
        section="Interactive Brokers · TWS / Gateway",
    ),
    FieldSpec(
        key="ib.port",
        label="IB 端口",
        group="datasource",
        target="ib_port",
        kind="int",
        default=7497,
        description="TWS 模拟 7497 / 实盘 7496；IB Gateway 为 4002 / 4001。",
        provider="ib",
        section="Interactive Brokers · TWS / Gateway",
    ),
    FieldSpec(
        key="ib.client_id",
        label="IB Client ID",
        group="datasource",
        target="ib_client_id",
        kind="int",
        default=11,
        provider="ib",
        section="Interactive Brokers · TWS / Gateway",
    ),
    # ------------------------------------------------------------ 策略工作目录
    FieldSpec(
        key="strategy.dir",
        label="策略工作目录",
        group="strategy",
        target="strategy_dir",
        kind="str",
        default="data/strategies",
        placeholder="./data/strategies",
        description=(
            "每个策略一个子目录：strategy.py（当前代码）、versions/（历史版本）、"
            "backtests/（回测快照）、logs/（日志）。相对路径按 backend/ 解析；"
            "改到新目录后，旧目录里的文件不会自动搬移。"
        ),
    ),
    FieldSpec(
        key="strategy.editor",
        label="「打开目录」用的编辑器",
        group="strategy",
        target="strategy_editor",
        kind="enum",
        default="auto",
        choices=("auto", "vscode", "cursor", "pycharm", "explorer", "none"),
        description=(
            "策略面板左侧「打开目录」调用谁：auto=自动探测（VS Code → Cursor → PyCharm → 资源管理器），"
            "none=只复制路径不启动程序。"
        ),
    ),
    FieldSpec(
        key="strategy.editor_command",
        label="自定义编辑器命令",
        group="strategy",
        target="strategy_editor_command",
        kind="str",
        placeholder="code-insiders {path}",
        description="填了优先于上面的选择；{path} 会替换成策略目录（或目录内文件）路径。",
    ),
    FieldSpec(
        key="strategy.simulation_enabled",
        label="启用策略仿真运行中心",
        group="strategy",
        target="simulation_enabled",
        kind="bool",
        default=True,
        description="关闭后已发布账户保留但不会自动运行；重新开启并启动服务后恢复 auto_start 账户。",
    ),
    FieldSpec(
        key="strategy.simulation_poll_seconds",
        label="仿真调度轮询间隔（秒）",
        group="strategy",
        target="simulation_poll_seconds",
        kind="float",
        default=15.0,
        description="后台检查到期仿真账户的间隔；单个账户的实际求值频率由其发布参数控制。",
    ),
    FieldSpec(
        key="strategy.simulation_market_refresh_seconds",
        label="仿真行情拉取间隔（秒）",
        group="strategy",
        target="simulation_market_refresh_seconds",
        kind="int",
        default=1800,
        description="新建仿真账户默认每轮强制拉取最新行情并重跑的间隔，默认 30 分钟；发布时可单独覆盖。",
    ),
    FieldSpec(
        key="strategy.simulation_pnl_refresh_seconds",
        label="仿真损益刷新间隔（秒）",
        group="strategy",
        target="simulation_pnl_refresh_seconds",
        kind="int",
        default=1800,
        description="运行中账户在无新行情时的盯市、损益与权益快照周期，默认 30 分钟。",
    ),
    FieldSpec(
        key="strategy.simulation_default_bars",
        label="仿真默认历史窗口",
        group="strategy",
        target="simulation_default_history_bars",
        kind="int",
        default=800,
        description="策略求值时默认加载的 K 线根数，发布时仍可按账户覆盖。",
    ),
    # ------------------------------------------------------------ 大模型
    FieldSpec(
        key="llm.provider",
        label="模型服务提供商",
        group="llm",
        target="llm_provider",
        kind="enum",
        default="custom",
        choices=(
            "openai",
            "deepseek",
            "opencode_go",
            "openrouter",
            "dashscope",
            "moonshot",
            "zhipu",
            "siliconflow",
            "volcengine",
            "groq",
            "together",
            "ollama",
            "custom",
        ),
        description="选择预设后自动填入 Base URL 和常用模型，也可继续修改为自定义地址。",
    ),
    FieldSpec(
        key="llm.base_url",
        label="接口地址（Base URL）",
        group="llm",
        target="llm_base_url",
        kind="str",
        placeholder="https://api.openai.com/v1",
        description="OpenAI Chat Completions 兼容根地址；选预设会填入默认值，仍可覆盖为公司网关、代理或本地服务。",
    ),
    FieldSpec(
        key="llm.api_key",
        label="API Key",
        group="llm",
        target="llm_api_key",
        kind="str",
        secret=True,
        placeholder="sk-...",
        description="加密存储，接口只回显掩码；留空保存即清除。",
    ),
    FieldSpec(
        key="llm.model",
        label="模型名称",
        group="llm",
        target="llm_model",
        kind="str",
        default="gpt-4o-mini",
        placeholder="gpt-4o-mini / qwen-plus / deepseek-chat ...",
        description="传给接口的 model 字段；可从提供商建议选择，也可直接输入网关实际模型 ID / 接入点。",
    ),
    FieldSpec(
        key="llm.temperature",
        label="采样温度",
        group="llm",
        target="llm_temperature",
        kind="float",
        default=0.2,
        description="生成策略代码建议保持 0 ~ 0.3，降低随机性。",
    ),
    FieldSpec(
        key="llm.max_tokens",
        label="单次最大 Token",
        group="llm",
        target="llm_max_tokens",
        kind="int",
        default=4000,
    ),
    FieldSpec(
        key="llm.timeout",
        label="请求超时（秒）",
        group="llm",
        target="llm_timeout",
        kind="float",
        default=180.0,
    ),
    # ------------------------------------------------------------ 行情
    FieldSpec(
        key="data.mode",
        label="行情模式",
        group="market",
        target="data_mode",
        kind="enum",
        default="live",
        choices=("auto", "live", "sim"),
        description="live=只使用真实源（生产默认）；auto=失败才降级合成；sim=仅离线演示。",
    ),
    FieldSpec(
        key="data.backtest_real_only",
        label="回测仅允许真实行情",
        group="market",
        target="backtest_require_real_data",
        kind="bool",
        default=True,
        description="开启后模拟行情和来源不明的本地缓存都会被正式回测拒绝。",
    ),
    FieldSpec(
        key="store.enabled",
        label="启用本地行情库",
        group="market",
        target="store_enabled",
        kind="bool",
        default=True,
    ),
    FieldSpec(
        key="store.write_through",
        label="远程取数写穿到本地库",
        group="market",
        target="store_write_through",
        kind="bool",
        default=True,
    ),
    FieldSpec(
        key="symbols.refresh_hours",
        label="标的字典刷新周期（小时）",
        group="market",
        target="symbols_refresh_hours",
        kind="int",
        default=24,
        description="超过该时长自动重新拉取全部股票 / 期货品种信息并写入 parquet 缓存。",
    ),
    FieldSpec(
        key="ashare.cache_ttl",
        label="A 股市场全景缓存（秒）",
        group="market",
        target="ashare_cache_ttl",
        kind="float",
        default=60.0,
        description="涨停板 / 资金 / 板块快照的缓存时长，避免频繁请求上游。",
    ),
    FieldSpec(
        key="ashare.stale_ttl",
        label="A 股全景过期后再用旧值的时长（秒）",
        group="market",
        target="ashare_stale_ttl",
        kind="float",
        default=1800.0,
        description=(
            "缓存过期但在这段时间内时，接口先返回上一份数据、后台再刷新，"
            "页面不会出现长时间转圈。设为 0 则过期即重新取数。"
        ),
    ),
    FieldSpec(
        key="market.prewarm",
        label="启动后预热行情缓存",
        group="market",
        target="prewarm_on_startup",
        kind="bool",
        default=True,
        description="服务起来后在后台把 A 股全景与各市场情绪先算一遍，首个访问者不用等取数。",
    ),
    FieldSpec(
        key="market.persist_snapshot",
        label="把行情快照落盘并在启动时复用",
        group="market",
        target="snapshot_persist_enabled",
        kind="bool",
        default=True,
        description=(
            "A 股全景与各市场情绪写入 data/cache/*.json；重启后先返回上一份数据"
            "（页面会显示数据时间），后台再刷新。"
        ),
    ),
    # ------------------------------------------------------------ 自动同步
    FieldSpec(
        key="sync.on_startup",
        label="启动时自动同步",
        group="sync",
        target="sync_on_startup",
        kind="bool",
        default=True,
        description="服务启动前拉取一次标的字典与历史行情；必需市场失败时拒绝就绪。",
    ),
    FieldSpec(
        key="sync.block_startup",
        label="启动同步完成后再就绪",
        group="sync",
        target="sync_block_startup",
        kind="bool",
        default=True,
        description="开启时等待最新 A 股/期货数据入库；关闭会恢复后台同步并牺牲就绪时的新鲜度保证。",
    ),
    FieldSpec(
        key="sync.interval_minutes",
        label="同步间隔（分钟）",
        group="sync",
        target="sync_interval_minutes",
        kind="int",
        default=60,
        description="默认每 60 分钟同步一次全部数据；设为 0 表示只做启动同步。",
    ),
    FieldSpec(
        key="sync.refresh_symbols",
        label="同步标的字典",
        group="sync",
        target="sync_refresh_symbols",
        kind="bool",
        default=True,
    ),
    FieldSpec(
        key="sync.ingest_history",
        label="同步历史行情入库",
        group="sync",
        target="sync_ingest_history",
        kind="bool",
        default=True,
        description="把各市场默认品种的日线增量写入本地 parquet 行情库。",
    ),
    FieldSpec(
        key="sync.history_start",
        label="历史行情起始日期",
        group="sync",
        target="history_start_date",
        kind="date",
        default="",
        placeholder="留空 = 股票上市以来 / 数据源最早数据",
        description=(
            "首次下载和全量校准时使用。留空时，日线从股票上市日或数据源最早可得日期开始；"
            "已有本地序列的日常同步仍使用增量水位。"
        ),
    ),
    FieldSpec(
        key="sync.bars",
        label="单品种回补 K 线数",
        group="sync",
        target="sync_bars",
        kind="int",
        default=2000,
        description="增量同步的安全上限；首次全量下载会自动放宽到完整历史上限。",
    ),
    FieldSpec(
        key="sync.concurrency",
        label="同步并发数",
        group="sync",
        target="sync_concurrency",
        kind="int",
        default=4,
        description="并发拉取品种数量，过高可能触发上游限流。",
    ),
    # ------------------------------------------------------------ 信号推送
    FieldSpec(
        key="notify.enabled",
        label="启用信号推送",
        group="notify",
        target="notify_enabled",
        kind="bool",
        default=False,
        description="仅对状态为运行中的策略启用自动推送；回测不会发送历史信号。",
    ),
    FieldSpec(
        key="notify.api_token",
        label="发布 API Token",
        group="notify",
        target="notify_api_token",
        kind="str",
        secret=True,
        placeholder="至少设置一个高强度随机字符串",
        description=(
            "外部策略调用信号发布 API 时必须携带 Authorization: Bearer <Token>。启用推送前必须配置。"
        ),
    ),
    FieldSpec(
        key="notify.simulation.enabled",
        label="启用仿真时段信号",
        group="notify",
        target="simulation_signal_push_enabled",
        kind="bool",
        default=True,
        section="仿真信号",
        description=(
            "运行中的仿真账户按交易时段记录信号，目标变化时才自动推送；手动立即推送不受限制。"
            "期货日盘和夜盘按品种在收盘前10分钟触发，无夜盘品种自动跳过。"
        ),
    ),
    FieldSpec(
        key="notify.simulation.morning_time",
        label="早盘信号时间",
        group="notify",
        target="simulation_signal_morning_time",
        kind="str",
        default="08:55",
        placeholder="08:55",
        section="仿真信号",
        description="交易所本地时间，HH:MM；建议设在开盘前 5 分钟。",
    ),
    FieldSpec(
        key="notify.simulation.close_time",
        label="A 股 / 非期货收盘信号时间",
        group="notify",
        target="simulation_signal_close_time",
        kind="str",
        default="15:05",
        placeholder="15:05",
        section="仿真信号",
        description="交易所本地时间，HH:MM；期货日盘与夜盘按品种自动识别。",
    ),
    FieldSpec(
        key="notify.simulation.weekdays_only",
        label="仅交易日发送",
        group="notify",
        target="simulation_signal_weekdays_only",
        kind="bool",
        default=True,
        section="仿真信号",
        description="按交易所日历跳过周末与节假日。",
    ),
    FieldSpec(
        key="notify.email.enabled",
        label="启用邮件推送",
        group="notify",
        target="notify_email_enabled",
        kind="bool",
        default=False,
        provider="email",
        section="邮件",
    ),
    FieldSpec(
        key="notify.email.smtp_host",
        label="SMTP 主机",
        group="notify",
        target="notify_email_smtp_host",
        kind="str",
        placeholder="smtp.example.com",
        provider="email",
        section="邮件",
    ),
    FieldSpec(
        key="notify.email.smtp_port",
        label="SMTP 端口",
        group="notify",
        target="notify_email_smtp_port",
        kind="int",
        default=587,
        provider="email",
        section="邮件",
        description="STARTTLS 常用 587，SSL 常用 465；请以邮件服务商说明为准。",
    ),
    FieldSpec(
        key="notify.email.security",
        label="连接安全模式",
        group="notify",
        target="notify_email_security",
        kind="enum",
        default="starttls",
        choices=("starttls", "ssl", "none"),
        provider="email",
        section="邮件",
    ),
    FieldSpec(
        key="notify.email.username",
        label="SMTP 用户名",
        group="notify",
        target="notify_email_username",
        kind="str",
        placeholder="通常与发件地址相同",
        provider="email",
        section="邮件",
    ),
    FieldSpec(
        key="notify.email.password",
        label="SMTP 密码 / 授权码",
        group="notify",
        target="notify_email_password",
        kind="str",
        secret=True,
        placeholder="邮箱授权码或 SMTP 密码",
        provider="email",
        section="邮件",
    ),
    FieldSpec(
        key="notify.email.from",
        label="发件地址",
        group="notify",
        target="notify_email_from",
        kind="str",
        placeholder="signals@example.com",
        provider="email",
        section="邮件",
    ),
    FieldSpec(
        key="notify.email.recipients",
        label="收件人",
        group="notify",
        target="notify_email_recipients",
        kind="str",
        placeholder="me@example.com, team@example.com",
        provider="email",
        section="邮件",
        description="多个地址使用英文逗号分隔。",
    ),
    FieldSpec(
        key="notify.email.subject_prefix",
        label="邮件主题前缀",
        group="notify",
        target="notify_email_subject_prefix",
        kind="str",
        default="[量化信号]",
        provider="email",
        section="邮件",
    ),
    FieldSpec(
        key="notify.feishu.enabled",
        label="启用飞书推送",
        group="notify",
        target="notify_feishu_enabled",
        kind="bool",
        default=False,
        provider="feishu",
        section="飞书",
    ),
    FieldSpec(
        key="notify.feishu.webhook_url",
        label="飞书机器人 Webhook",
        group="notify",
        target="notify_feishu_webhook_url",
        kind="str",
        secret=True,
        placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/...",
        provider="feishu",
        section="飞书",
    ),
    FieldSpec(
        key="notify.feishu.secret",
        label="飞书签名 Secret",
        group="notify",
        target="notify_feishu_secret",
        kind="str",
        secret=True,
        placeholder="机器人开启签名校验时填写",
        provider="feishu",
        section="飞书",
        description="可选；留空表示机器人未开启签名校验。",
    ),
    FieldSpec(
        key="notify.wecom.enabled",
        label="启用企业微信推送",
        group="notify",
        target="notify_wecom_enabled",
        kind="bool",
        default=False,
        provider="wecom",
        section="企业微信",
    ),
    FieldSpec(
        key="notify.wecom.webhook_url",
        label="企业微信机器人 Key（支持多群）",
        group="notify",
        target="notify_wecom_webhook_url",
        kind="str",
        secret=True,
        placeholder="交易群=key1;研究群=key2",
        provider="wecom",
        section="企业微信",
        description=(
            "官方 send 地址已固定，这里只保存机器人 key。单个群直接填 key；"
            "多个群用英文分号分隔，也可写 群名称=key。旧版完整 Webhook 仍兼容，"
            "新信号会并行发送到所有已配置群。"
        ),
    ),
    FieldSpec(
        key="notify.local.enabled",
        label="启用本地信号盒子",
        group="notify",
        target="notify_local_enabled",
        kind="bool",
        default=False,
        provider="local",
        section="本地信号盒子",
        description=(
            "站内通知渠道：与企业微信收到同一条信号文案，消息落库后可随时回看，"
            "并可在浏览器弹出桌面通知（Windows 右下角）。"
        ),
    ),
    FieldSpec(
        key="notify.local.keep_days",
        label="消息保留天数",
        group="notify",
        target="notify_local_keep_days",
        kind="int",
        default=30,
        provider="local",
        section="本地信号盒子",
        description="超过该天数的本地消息会自动清理；最多保留 1000 条。",
    ),
    # ------------------------------------------------------------ Agent
    FieldSpec(
        key="agent.enabled",
        label="启用问答 Agent",
        group="agent",
        target="agent_enabled",
        kind="bool",
        default=True,
    ),
    FieldSpec(
        key="agent.auto_backtest",
        label="生成后自动回测",
        group="agent",
        target="agent_auto_backtest",
        kind="bool",
        default=True,
        description="关闭后问答只产出策略代码与参数，由用户手动触发回测。",
    ),
    FieldSpec(
        key="agent.auto_save_strategy",
        label="自动保存为策略",
        group="agent",
        target="agent_auto_save_strategy",
        kind="bool",
        default=True,
        description="把生成的代码落成策略记录，可在策略管理 / 回测中心继续迭代。",
    ),
    FieldSpec(
        key="agent.default_bars",
        label="默认回测 K 线数",
        group="agent",
        target="agent_default_bars",
        kind="int",
        default=500,
    ),
    FieldSpec(
        key="agent.max_steps",
        label="Agent 最大步数",
        group="agent",
        target="agent_max_steps",
        kind="int",
        default=25,
        description="LangGraph 递归上限，限制工具调用轮次，避免跑飞。",
    ),
)

FIELD_MAP: dict[str, FieldSpec] = {spec.key: spec for spec in FIELDS}

GROUPS: tuple[dict[str, object], ...] = tuple(
    {
        "key": group,
        "label": GROUP_META[group]["label"],
        "description": GROUP_META[group]["description"],
        "fields": tuple(spec for spec in FIELDS if spec.group == group),
    }
    for group in GROUP_ORDER
)


def coerce(spec: FieldSpec, raw: Any) -> Any:
    """把界面传来的原始值转换成 Settings 期望的类型。"""
    if spec.kind == "bool":
        if isinstance(raw, str):
            return raw.strip().lower() in {"1", "true", "yes", "on"}
        return bool(raw)
    if spec.kind == "int":
        return int(raw)
    if spec.kind == "float":
        return float(raw)
    text = "" if raw is None else str(raw).strip()
    if spec.kind == "date":
        if not text:
            return ""
        try:
            date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"{spec.label} 必须是 YYYY-MM-DD 格式") from exc
        return text
    if spec.kind == "enum":
        choices = tuple(str(item) for item in spec.choices)
        if choices and text not in choices:
            raise ValueError(f"{spec.label} 只能是 {' / '.join(choices)}")
    return text
