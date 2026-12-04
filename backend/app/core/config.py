"""全局配置。所有可调项均可通过环境变量覆盖（前缀 QUANT_）。"""

from __future__ import annotations

import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"

#: 统一配置文件；可用环境变量 QUANT_CONFIG_FILE 指向别处。
CONFIG_FILE = Path(os.environ.get("QUANT_CONFIG_FILE") or (BASE_DIR / "config.yaml"))

_log = logging.getLogger("quant.config")

#: 允许在 config.yaml 中写相对路径的字段，统一相对 backend/ 解析。
_PATH_FIELDS = (
    "store_dir",
    "strategy_dir",
    "settings_file",
    "secret_key_file",
    "symbols_cache_file",
    "simulation_signal_outbox",
)


class Settings(BaseSettings):
    """应用配置。"""

    model_config = SettingsConfigDict(
        env_prefix="QUANT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- 基础信息 ---
    app_name: str = "Quant Research Platform"
    app_version: str = "0.1.0"
    debug: bool = False
    api_prefix: str = "/api/v1"

    # --- 服务 ---
    host: str = "127.0.0.1"
    port: int = 8081
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5175",
            "http://127.0.0.1:5175",
            "http://localhost:4175",
            "http://127.0.0.1:4175",
            # 兼容旧端口
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )

    # --- 数据库 ---
    database_url: str = f"sqlite+aiosqlite:///{(DATA_DIR / 'quant.db').as_posix()}"
    db_echo: bool = False

    # --- 行情 ---
    data_mode: Literal["auto", "live", "sim"] = "live"
    market_data_source: Literal["auto", "akshare", "fuyao", "oanda", "polygon", "ib"] = "auto"
    market_data_fallback: bool = True
    market_source_a_share: Literal["inherit", "auto", "akshare", "fuyao"] = "inherit"
    market_source_futures: Literal["inherit", "auto", "akshare"] = "inherit"
    market_source_metals: Literal["inherit", "auto", "akshare", "oanda", "ib"] = "inherit"
    market_source_forex: Literal["inherit", "auto", "akshare", "oanda", "ib"] = "inherit"
    market_source_us_stock: Literal["inherit", "auto", "akshare", "polygon", "ib"] = "inherit"
    market_source_hk_stock: Literal["inherit", "auto", "akshare"] = "inherit"
    quote_cache_ttl: float = 3.0
    kline_cache_ttl: float = 300.0
    symbol_cache_ttl: float = 600.0
    orderbook_cache_ttl: float = 2.0
    quote_push_interval: float = 2.0
    akshare_timeout: float = 20.0
    default_kline_limit: int = 500

    # akshare data channel (built-in, free, no API key required)
    akshare_enabled: bool = True
    akshare_prefer: Literal["auto", "em", "sina"] = "auto"
    akshare_spot_ttl: float = 60.0

    # --- 标的信息本地缓存 ---
    symbols_cache_file: Path = DATA_DIR / "cache" / "symbols.parquet"
    symbols_refresh_hours: int = 24
    symbols_max: int = 30_000

    # --- 定时同步 ---
    sync_on_startup: bool = True
    sync_block_startup: bool = True
    startup_sync_required: bool = True
    startup_required_markets: list[str] = Field(default_factory=lambda: ["a_share", "futures"])
    startup_sync_timeout_seconds: float = 300.0
    sync_interval_minutes: int = 60
    sync_ingest_history: bool = True
    sync_refresh_symbols: bool = True
    #: 留空表示从上市日 / 数据源最早可得日期开始；格式 YYYY-MM-DD。
    history_start_date: str = ""
    sync_bars: int = 2000
    sync_concurrency: int = 4
    #: qfq / hfq 序列即使尾部增量正常，也定期全量校准，处理除权除息导致的
    #: 历史价格整体重算。0 表示禁用定期校准。
    sync_full_refresh_days: int = 7
    sync_markets: list[str] = Field(
        default_factory=lambda: [
            "a_share",
            "futures",
            "metals",
            "forex",
            "us_stock",
            "hk_stock",
        ]
    )
    #: 除各市场默认品种外，额外纳入定时同步的 A 股代码（ETF / 指数 / 仿真标的）。
    sync_extra_symbols: list[str] = Field(default_factory=list)

    # --- A 股市场全景 ---
    ashare_cache_ttl: float = 60.0
    #: 超过 ashare_cache_ttl 后仍可先返回旧值的时长（stale-while-revalidate）。
    #: 取值够大就能保证首屏永远命中缓存，后台再慢慢刷新。
    ashare_stale_ttl: float = 1800.0

    # --- 取数并发 ---
    #: akshare 取数线程数。调大可让多个区块真正并行，但上游可能限流，默认 6。
    akshare_workers: int = 6
    #: 启动后在后台预热行情缓存（A 股全景 + 各市场情绪），避免首个用户请求等取数。
    prewarm_on_startup: bool = True
    #: 预热比服务启动延后多少秒，先把端口让出来。
    prewarm_delay_seconds: float = 1.0
    #: 把最慢的快照（A 股全景 / 各市场情绪）落盘，重启后先返回上一份数据。
    snapshot_persist_enabled: bool = True
    #: 落盘快照最长可用多久；超过就丢掉，避免展示过期太久的数据。
    snapshot_persist_max_age_hours: float = 72.0

    # --- 回测 ---
    backtest_engine: Literal["domestic", "fast", "nautilus"] = "domestic"
    backtest_require_real_data: bool = True
    backtest_max_concurrency: int = 2
    backtest_worker_lease_seconds: float = 60.0
    #: true 适合本地单进程；生产可关闭并由 `python -m app.worker` 单独消费队列。
    backtest_embedded_worker: bool = True
    #: true 时定时同步与仿真调度嵌入 Web 进程；设为 false 可交由 `python -m app.worker` 独立承载。
    embedded_background_workers: bool = True
    default_initial_capital: float = 1_000_000.0
    default_commission_rate: float = 0.0003
    default_slippage_bps: float = 1.0
    default_min_commission: float = 5.0
    risk_free_rate: float = 0.02
    trading_days_per_year: int = 252

    # --- 策略仿真运行中心 ---
    simulation_enabled: bool = True
    simulation_poll_seconds: float = 15.0
    #: 新建仿真账户默认每 30 分钟强制拉取最新行情并重跑策略。
    simulation_market_refresh_seconds: int = 1800
    simulation_pnl_refresh_seconds: int = 1800
    simulation_default_history_bars: int = 800

    # --- 仿真策略早盘 / 日盘收盘 / 夜盘信号推送 ---
    #: 是否生成仿真信号；期货日盘与夜盘时间按品种自动识别。
    simulation_signal_push_enabled: bool = True
    #: 早盘信号时间（交易所本地时间，HH:MM），默认开盘前 5 分钟。
    simulation_signal_morning_time: str = "08:55"
    #: A 股 / 非期货账户的收盘信号时间；期货默认在对应时段收盘前 10 分钟。
    simulation_signal_close_time: str = "15:05"
    #: 周末与交易所休市日不发送信号。
    simulation_signal_weekdays_only: bool = True
    #: 信号全文落盘目录（即使未配置推送渠道也会写入，便于审计与排查）。
    simulation_signal_outbox: Path = DATA_DIR / "signal_outbox"

    # --- 本地行情库 ---
    store_enabled: bool = True
    store_dir: Path = DATA_DIR / "store"
    store_write_through: bool = True
    store_daily_staleness_days: int = 5
    store_intraday_staleness_hours: float = 48.0

    # --- 第三方数据源（留空则自动跳过，不影响其它源）---
    oanda_token: str = ""
    oanda_account_id: str = ""
    oanda_env: Literal["practice", "live"] = "practice"
    polygon_api_key: str = ""
    fuyao_api_key: str = ""
    fuyao_timeout: float = 30.0
    ib_enabled: bool = False
    ib_host: str = "127.0.0.1"
    ib_port: int = 7497
    ib_client_id: int = 11
    ib_timeout: float = 15.0

    # --- LLM (OpenAI-compatible endpoint) ---
    llm_provider: str = "custom"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_temperature: float = 0.2
    llm_max_tokens: int = 4000
    llm_timeout: float = 180.0

    # --- 信号推送 ---
    notify_enabled: bool = False
    notify_api_token: str = ""
    notify_email_enabled: bool = False
    notify_email_smtp_host: str = ""
    notify_email_smtp_port: int = 587
    notify_email_security: Literal["starttls", "ssl", "none"] = "starttls"
    notify_email_username: str = ""
    notify_email_password: str = ""
    notify_email_from: str = ""
    notify_email_recipients: str = ""
    notify_email_subject_prefix: str = "[量化信号]"
    notify_feishu_enabled: bool = False
    notify_feishu_webhook_url: str = ""
    notify_feishu_secret: str = ""
    notify_wecom_enabled: bool = False
    notify_wecom_webhook_url: str = ""
    #: 本地信号盒子：与企业微信同级的站内渠道，消息落库供页面回看。
    notify_local_enabled: bool = False
    notify_local_keep_days: int = 30

    # --- QA agent (built-in deepagents) ---
    agent_enabled: bool = True
    agent_max_steps: int = 25
    agent_auto_backtest: bool = True
    agent_auto_save_strategy: bool = True
    agent_default_bars: int = 500

    # --- Local secure settings storage ---
    secret_key: str = ""
    settings_file: Path = DATA_DIR / "settings.json"
    secret_key_file: Path = DATA_DIR / ".settings.key"

    # --- 策略沙箱 ---
    strategy_max_code_bytes: int = 200_000
    strategy_exec_timeout: float = 30.0

    # --- 策略工作目录 ---
    #: 每个策略一个子目录，代码 / 版本 / 回测产物都落在这里。
    strategy_dir: Path = DATA_DIR / "strategies"
    #: 开发调试时「打开目录」用什么编辑器：auto / explorer / vscode / cursor / pycharm / none。
    strategy_editor: str = "auto"
    #: 自定义编辑器命令模板（{path} 会被替换成目录或文件路径）；填了优先于 strategy_editor。
    strategy_editor_command: str = ""

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: Any,
        env_settings: Any,
        dotenv_settings: Any,
        file_secret_settings: Any,
    ) -> tuple[Any, ...]:
        """优先级：显式入参 > 环境变量 QUANT_* > config.yaml > .env > 默认值。"""
        return (
            init_settings,
            env_settings,
            _yaml_settings_source(settings_cls),
            dotenv_settings,
            file_secret_settings,
        )

    @property
    def data_dir(self) -> Path:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        return DATA_DIR

    @property
    def store_path(self) -> Path:
        self.store_dir.mkdir(parents=True, exist_ok=True)
        return self.store_dir

    @property
    def symbols_path(self) -> Path:
        self.symbols_cache_file.parent.mkdir(parents=True, exist_ok=True)
        return self.symbols_cache_file

    @property
    def strategy_root(self) -> Path:
        """策略工作目录根路径（相对路径按 ``backend/`` 解析，可在设置页改）。"""
        root = Path(str(self.strategy_dir)).expanduser()
        if not root.is_absolute():
            root = BASE_DIR / root
        root.mkdir(parents=True, exist_ok=True)
        return root


def read_config_file(settings_cls: type[BaseSettings] | None = None) -> dict[str, Any]:
    """读取 config.yaml，只保留 Settings 认识的键（未知键给出告警）。"""
    if not CONFIG_FILE.exists():
        return {}
    try:
        raw = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        _log.warning("解析 %s 失败，已忽略：%s", CONFIG_FILE, exc)
        return {}
    if not isinstance(raw, dict):
        _log.warning("%s 内容不是映射，已忽略", CONFIG_FILE)
        return {}

    known = set((settings_cls or Settings).model_fields)
    data: dict[str, Any] = {}
    unknown: list[str] = []
    for key, value in raw.items():
        name = str(key)
        if name in known:
            data[name] = value
        else:
            unknown.append(name)
    if unknown:
        _log.warning("config.yaml 中存在未知配置项：%s", ", ".join(sorted(unknown)))
    return data


def _yaml_settings_source(settings_cls: type[BaseSettings]) -> Any:
    """pydantic-settings 自定义来源：把 config.yaml 作为统一配置入口。"""

    def source() -> dict[str, Any]:
        return read_config_file(settings_cls)

    return source


@lru_cache
def get_settings() -> Settings:
    config = Settings()
    for name in _PATH_FIELDS:
        value = getattr(config, name, None)
        if isinstance(value, Path) and not value.is_absolute():
            setattr(config, name, (BASE_DIR / value).resolve())
    config.data_dir.mkdir(parents=True, exist_ok=True)
    return config


settings = get_settings()
