"""策略运行中心：仿真发布、账户、订单、头寸与损益数据。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.core.config import settings
from app.schemas.market import MarketKey, Period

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
    poll_interval_seconds: int = Field(default=60, ge=10, le=86400)
    snapshot_interval_seconds: int = Field(
        default=1800,
        ge=30,
        le=86400,
        description="自动损益刷新与权益快照的默认间隔，平台定时任务为 30 分钟",
    )
    history_bars: int = Field(
        default_factory=lambda: settings.simulation_default_history_bars,
        ge=50,
        le=5000,
    )
    position_pct: float = Field(default=0.95, gt=0, le=1)
    allow_short: bool = False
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
    changed: bool = False
    order_count: int = 0
    created_at: datetime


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


class SimulationPnlAnalysis(BaseModel):
    account_id: int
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
