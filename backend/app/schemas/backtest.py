"""回测相关结构。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.market import MarketKey, Period

BacktestStatus = Literal["pending", "running", "success", "failed"]
EngineName = Literal["portfolio", "domestic", "fast", "nautilus"]


class BacktestRequest(BaseModel):
    """回测入参。除策略外其余字段均有合理默认值，保证「一键回测」可用。"""

    strategy_id: int | None = None
    name: str = ""
    code: str | None = Field(default=None, description="不传 strategy_id 时可直接回测一段代码")
    params: dict[str, Any] = Field(default_factory=dict)

    market: MarketKey = MarketKey.A_SHARE
    symbol: str = "600519"
    symbols: list[str] = Field(default_factory=list, description="多标的组合回测的候选池")
    period: Period = Period.D1

    start: str | None = Field(default=None, description="YYYY-MM-DD，缺省为最近 N 根 K 线")
    end: str | None = None
    bars: int = Field(default=500, ge=50, le=5000)

    initial_capital: float = Field(default=1_000_000.0, gt=0)
    commission_rate: float | None = Field(
        default=None, ge=0, le=0.05, description="按成交额收取的手续费率；缺省按市场规则"
    )
    min_commission: float | None = Field(default=None, ge=0, description="最低佣金；缺省按市场规则")
    slippage_bps: float = Field(default=1.0, ge=0, le=200, description="滑点，单位基点")
    stamp_duty: float | None = Field(
        default=None, ge=0, le=0.05, description="卖出印花税；缺省按品种规则（ETF 免印花税）"
    )
    position_pct: float = Field(default=0.95, gt=0, le=1, description="单次开仓资金占比")
    allow_short: bool = False
    contract_multiplier: float | None = Field(default=None, gt=0, description="期货合约乘数；缺省按品种规则")
    margin_rate: float | None = Field(default=None, gt=0, le=1, description="期货保证金率；缺省按品种规则")
    lot_size: int | None = Field(default=None, ge=1, description="股票/期货最小交易单位")
    tick_size: float | None = Field(default=None, gt=0, description="最小变动价位")
    t_plus_one: bool | None = Field(default=None, description="是否启用 T+1；缺省按市场规则")
    price_limit_pct: float | None = Field(default=None, ge=0, le=0.5, description="涨跌停比例")
    commission_per_lot: float = Field(default=0.0, ge=0, description="期货每手固定手续费")
    close_today_commission_rate: float = Field(default=0.0, ge=0, le=0.05, description="平今额外费率")
    enforce_price_limit: bool = Field(default=True, description="是否模拟 A 股涨跌停")
    engine: EngineName = "domestic"

    @model_validator(mode="after")
    def _check_source(self) -> BacktestRequest:
        if self.strategy_id is None and not self.code:
            raise ValueError("strategy_id 与 code 至少提供一个")
        return self


class BacktestMetrics(BaseModel):
    initial_capital: float = 0.0
    final_equity: float = 0.0
    total_return: float = 0.0
    annual_return: float = 0.0
    benchmark_return: float = 0.0
    excess_return: float = 0.0
    annual_volatility: float = 0.0
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    calmar_ratio: float = 0.0
    max_drawdown: float = 0.0
    max_drawdown_duration: int = 0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    trade_count: int = 0
    avg_win: float = 0.0
    avg_loss: float = 0.0
    avg_holding_bars: float = 0.0
    turnover: float = 0.0
    total_commission: float = 0.0


class EquityPoint(BaseModel):
    time: str
    equity: float
    benchmark: float = 0.0
    drawdown: float = 0.0
    position: float = 0.0


class TradeRecord(BaseModel):
    symbol: str = ""
    name: str = ""
    sector: str = ""
    open_time: str
    close_time: str
    direction: str = "long"
    open_price: float
    close_price: float
    size: float
    pnl: float
    return_pct: float = 0.0
    commission: float = 0.0
    holding_bars: int = 0
    exit_reason: str = ""


class BacktestResult(BaseModel):
    run_id: int | None = None
    name: str = ""
    strategy_id: int | None = None
    factor_id: int | None = None
    strategy_version_no: int | None = None
    symbols: list[str] = Field(default_factory=list)
    status: BacktestStatus = "success"
    engine: str = "domestic"
    market: MarketKey
    symbol: str
    period: Period
    params: dict[str, Any] = Field(default_factory=dict)
    metrics: BacktestMetrics = Field(default_factory=BacktestMetrics)
    equity_curve: list[EquityPoint] = Field(default_factory=list)
    trades: list[TradeRecord] = Field(default_factory=list)
    logs: list[str] = Field(default_factory=list)
    error: str | None = None
    duration_ms: float = 0.0
    created_at: datetime | None = None


class BacktestRunSummary(BaseModel):
    run_id: int
    name: str = ""
    strategy_id: int | None = None
    factor_id: int | None = None
    strategy_version_no: int | None = None
    engine: str = "domestic"
    market: MarketKey
    symbol: str
    period: Period
    status: BacktestStatus
    total_return: float = 0.0
    sharpe_ratio: float = 0.0
    max_drawdown: float = 0.0
    trade_count: int = 0
    duration_ms: float = 0.0
    created_at: datetime | None = None
    #: live=运行中心有运行中的仿真账户；published=已发布但当前未运行；none=未发布。
    live_status: str = "none"

    model_config = {"from_attributes": True}
