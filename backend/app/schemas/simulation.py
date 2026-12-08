"""策略运行中心：仿真发布、账户、订单、头寸与损益数据。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.core.config import settings
from app.schemas.market import KlineBar, MarketKey, Period

SimulationStatus = Literal["running", "stopped", "error", "superseded"]


class SimulationExecutionConfig(BaseModel):
    """发布时可重新设置的仿真执行参数。"""

    symbols: list[str] = Field(default_factory=list, description="组合策略候选池；单标的为空")
    auction_source: Literal["fuyao"] = Field(
        default="fuyao",
        description="A 股仿真统一使用 Fuyao 官方集合竞价快照",
    )
    external_scheduler: bool = Field(
        default=False,
        description="由外部周频任务生成完整信号并直接驱动仿真，内置轮询器跳过该账户",
    )
    poll_interval_seconds: int = Field(
        default_factory=lambda: settings.simulation_market_refresh_seconds,
        ge=10,
        le=86400,
        description="行情拉取与策略重跑间隔（秒），默认 1800 秒即 30 分钟",
    )
    snapshot_interval_seconds: int = Field(
        default_factory=lambda: settings.simulation_pnl_refresh_seconds,
        ge=30,
        le=86400,
        description="无新行情时的闲置盯市与权益快照间隔，默认 30 分钟",
    )
    history_bars: int = Field(
        default_factory=lambda: settings.simulation_default_history_bars,
        ge=50,
        le=5000,
    )
    position_pct: float = Field(default=0.95, gt=0, le=1)
    allow_short: bool = False
    signal_push_enabled: bool = Field(
        default=True,
        description="是否为该账户生成早盘、日盘收盘及适用夜盘信号并推送",
    )
    signal_push_morning: str = Field(
        default="",
        description="该账户的早盘信号时间（HH:MM）；留空使用全局配置",
    )
    signal_push_close: str = Field(
        default="",
        description="该账户的日盘收盘信号时间（HH:MM）；期货留空自动取收盘前10分钟",
    )
    signal_push_night: str = Field(
        default="",
        description="该账户的夜盘信号时间（HH:MM）；留空按期货品种自动识别",
    )
    signal_push_close_always: bool = Field(
        default=False,
        description="收盘目标未变化时仍强制推送；用于需要每日尾盘确认的策略",
    )
    signal_push_night_always: bool = Field(
        default=False,
        description="夜盘目标未变化时仍强制推送；仅对有夜盘的期货账户生效",
    )
    commission_rate: float | None = Field(default=None, ge=0, le=0.05)
    min_commission: float | None = Field(default=None, ge=0)
    slippage_bps: float = Field(default=1.0, ge=0, le=200)
    stamp_duty: float = Field(default=0.0005, ge=0, le=0.05)
    contract_multiplier: float | None = Field(default=None, gt=0)
    margin_rate: float | None = Field(default=None, gt=0, le=1)
    lot_size: int | None = Field(default=None, ge=1)
    tick_size: float | None = Field(default=None, gt=0)
    commission_per_lot: float = Field(default=0.0, ge=0)
    close_today_commission_rate: float = Field(default=0.0, ge=0, le=0.05)

    @field_validator("symbols")
    @classmethod
    def _unique_symbols(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(item.strip() for item in value if item.strip()))

    @field_validator("signal_push_morning", "signal_push_close", "signal_push_night")
    @classmethod
    def _clock_text(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        try:
            hour, minute = text.split(":", 1)
            hour_i, minute_i = int(hour), int(minute)
        except (TypeError, ValueError) as exc:
            raise ValueError("时间必须是 HH:MM 格式") from exc
        if not (0 <= hour_i <= 23 and 0 <= minute_i <= 59):
            raise ValueError("时间必须是 HH:MM 格式")
        return f"{hour_i:02d}:{minute_i:02d}"


class SimulationPublishRequest(BaseModel):
    account_name: str = Field(default="", max_length=160)
    notional_capital: float = Field(gt=0)
    params: dict[str, Any] = Field(default_factory=dict)
    execution: SimulationExecutionConfig = Field(default_factory=SimulationExecutionConfig)
    auto_start: bool = True


class SimulationReconfigureRequest(SimulationPublishRequest):
    """从运行中心基于当前仿真快照重新发布一个新账本。"""


class SimulationAccountRead(BaseModel):
    id: int
    name: str
    strategy_id: int | None = None
    backtest_run_id: int | None = None
    mode: Literal["simulation"] = "simulation"
    status: SimulationStatus
    auto_start: bool
    strategy_version_no: int = 0
    market: MarketKey
    symbol: str
    period: Period
    params: dict[str, Any] = Field(default_factory=dict)
    execution: dict[str, Any] = Field(default_factory=dict)
    notional_capital: float
    cash: float
    equity: float
    position_value: float
    margin_used: float
    realized_pnl: float
    unrealized_pnl: float
    total_pnl: float
    total_return: float
    total_fees: float
    last_targets: dict[str, float] = Field(default_factory=dict)
    last_market_time: str = ""
    last_signal_time: str = ""
    last_run_at: datetime | None = None
    next_run_at: datetime | None = None
    last_error: str = ""
    published_at: datetime | None = None
    updated_at: datetime | None = None
    position_count: int = 0
    order_count: int = 0
    signal_count: int = 0


class SimulationPositionRead(BaseModel):
    id: int
    symbol: str
    name: str = ""
    quantity: float
    available_quantity: float
    avg_price: float
    last_price: float
    market_value: float
    realized_pnl: float
    unrealized_pnl: float
    return_pct: float = 0.0
    trade_date: str = ""
    opened_at: datetime | None = None
    updated_at: datetime | None = None


class SimulationOrderRead(BaseModel):
    id: int
    order_ref: str
    symbol: str
    name: str = ""
    side: Literal["buy", "sell"]
    quantity: float
    order_type: str = "market"
    status: Literal["filled", "rejected", "submitted", "cancelled"]
    target_weight: float = 0.0
    requested_price: float = 0.0
    fill_price: float = 0.0
    notional: float = 0.0
    fee: float = 0.0
    realized_pnl: float = 0.0
    signal_time: str = ""
    reason: str = ""
    error: str = ""
    created_at: datetime
    filled_at: datetime | None = None


class SimulationSignalRead(BaseModel):
    id: int
    simulation_id: int
    signal_time: str
    market_time: str = ""
    source: str = ""
    targets: dict[str, float] = Field(default_factory=dict)
    prices: dict[str, float] = Field(default_factory=dict)
    details: dict[str, Any] = Field(default_factory=dict, description="逐标的名称/盈亏/持有时间等明细")
    slot: str = "bar"
    action: str = ""
    action_cn: str = ""
    changed: bool = False
    order_count: int = 0
    created_at: datetime


class SimulationSignalPushResponse(BaseModel):
    account_id: int
    slot: str
    action: str = ""
    action_cn: str = ""
    message: str = ""
    saved_path: str = ""
    dispatched: bool = False
    reason: str = ""
    channels: list[dict[str, Any]] = Field(default_factory=list)


class SimulationEquityPointRead(BaseModel):
    time: str
    cash: float
    equity: float
    position_value: float
    margin_used: float
    realized_pnl: float
    unrealized_pnl: float
    total_fees: float
    exposure: float


class SimulationLogRead(BaseModel):
    id: int
    level: str
    message: str
    created_at: datetime


class SimulationChartSymbol(BaseModel):
    """仿真策略关联的可查看 K 线品种。"""

    symbol: str
    name: str = ""
    position_quantity: float = 0.0
    avg_price: float = 0.0
    last_price: float = 0.0
    unrealized_pnl: float = 0.0
    order_count: int = 0
    target_weight: float = 0.0


class SimulationTradeMarker(BaseModel):
    """K 线图上的仿真买卖点标注（含成交价、成交量与对齐后的 K 线时间）。"""

    order_id: int
    order_ref: str
    symbol: str
    side: Literal["buy", "sell"]
    time: str
    signal_time: str = ""
    price: float
    quantity: float
    unit: str = ""
    notional: float = 0.0
    fee: float = 0.0
    realized_pnl: float = 0.0
    reason: str = ""


class SimulationKlineResponse(BaseModel):
    """仿真策略品种 K 线与买卖点数据。"""

    account_id: int
    market: MarketKey
    symbol: str
    name: str = ""
    period: Period
    adjust: str = "none"
    source: str = ""
    bars: list[KlineBar] = Field(default_factory=list)
    markers: list[SimulationTradeMarker] = Field(default_factory=list)
    symbols: list[SimulationChartSymbol] = Field(default_factory=list)


class SimulationPnlAnalysis(BaseModel):
    account_id: int
    interval: Literal["daily", "hourly"] = "daily"
    start: str = ""
    end: str = ""
    points: list[SimulationEquityPointRead] = Field(default_factory=list)
    total_return: float = 0.0
    max_drawdown: float = 0.0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    total_fees: float = 0.0
    current_exposure: float = 0.0
    gross_exposure: float = 0.0
    net_exposure: float = 0.0
    winning_positions: int = 0
    losing_positions: int = 0


class SimulationSummary(BaseModel):
    total: int = 0
    running: int = 0
    stopped: int = 0
    error: int = 0
    total_notional: float = 0.0
    total_equity: float = 0.0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    total_pnl: float = 0.0
    position_count: int = 0
    order_count: int = 0
    signal_count: int = 0
    last_run_at: datetime | None = None


class LiveTradingStatus(BaseModel):
    available: bool = False
    status: str = "not_configured"
    reason: str = "实盘交易暂未接入"


class SimulationPublishResponse(BaseModel):
    account: SimulationAccountRead
    superseded_id: int | None = None
    warning: str = ""


class SimulationSignalPushUpdate(BaseModel):
    """原地更新仿真账户的信号发送开关与可选推送选项（不重建账本）。"""

    enabled: bool = Field(description="是否开启该仿真策略的信号发送")
    close_always: bool | None = Field(default=None, description="收盘目标不变时是否仍强制推送")
    night_always: bool | None = Field(default=None, description="夜盘目标不变时是否仍强制推送")
    morning_time: str | None = Field(default=None, description="早盘信号时间 HH:MM，空串回退全局")
    close_time: str | None = Field(default=None, description="收盘信号时间 HH:MM，空串回退默认")
    night_time: str | None = Field(default=None, description="夜盘信号时间 HH:MM，空串按品种自动")

    @field_validator("morning_time", "close_time", "night_time")
    @classmethod
    def _validate_clock(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return ""
        try:
            hour, minute = text.split(":", 1)
            hour_i, minute_i = int(hour), int(minute)
        except (TypeError, ValueError) as exc:
            raise ValueError("时间必须是 HH:MM 格式") from exc
        if not (0 <= hour_i <= 23 and 0 <= minute_i <= 59):
            raise ValueError("时间必须是 HH:MM 格式")
        return f"{hour_i:02d}:{minute_i:02d}"
