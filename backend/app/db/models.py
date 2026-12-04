"""策略、版本、回测等持久化模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class Strategy(Base, TimestampMixin):
    """一个策略实体，代码内容放在 StrategyVersion 中做版本管理。"""

    __tablename__ = "strategies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    market: Mapped[str] = mapped_column(String(32), default="a_share", nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    period: Mapped[str] = mapped_column(String(32), default="1d", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    latest_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    archived: Mapped[bool] = mapped_column(default=False, nullable=False)

    versions: Mapped[list[StrategyVersion]] = relationship(
        back_populates="strategy",
        cascade="all, delete-orphan",
        order_by="StrategyVersion.version_no.desc()",
        lazy="selectin",
    )
    runs: Mapped[list[BacktestRun]] = relationship(
        back_populates="strategy",
        cascade="all, delete-orphan",
        lazy="noload",
    )


class Factor(Base, TimestampMixin):
    """可复用的单标的因子定义。

    表达式只使用平台提供的 OHLCV 上下文和受控的 pandas / numpy 函数；
    因子回测结果仍统一写入 ``BacktestRun`` 并保留 ``factor_id`` 关联。
    """

    __tablename__ = "factors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    expression: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(String(16), default="zscore", nullable=False)
    market: Mapped[str] = mapped_column(String(32), default="a_share", nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), default="000001", nullable=False)
    period: Mapped[str] = mapped_column(String(32), default="1d", nullable=False)
    adjust: Mapped[str] = mapped_column(String(8), default="qfq", nullable=False)
    window: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    long_threshold: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    short_threshold: Mapped[float] = mapped_column(Float, default=-1.0, nullable=False)
    allow_short: Mapped[bool] = mapped_column(default=False, nullable=False)
    bars: Mapped[int] = mapped_column(Integer, default=500, nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)


class StrategyVersion(Base):
    """策略代码快照。每次保存即生成一个新版本，可回滚。"""

    __tablename__ = "strategy_versions"
    __table_args__ = (UniqueConstraint("strategy_id", "version_no", name="uq_strategy_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[int] = mapped_column(
        ForeignKey("strategies.id", ondelete="CASCADE"), index=True, nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    code: Mapped[str] = mapped_column(Text, default="", nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )

    strategy: Mapped[Strategy] = relationship(back_populates="versions")


class BacktestRun(Base):
    """一次回测任务及其结果快照。"""

    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[int | None] = mapped_column(
        ForeignKey("strategies.id", ondelete="SET NULL"), index=True, nullable=True
    )
    factor_id: Mapped[int | None] = mapped_column(
        ForeignKey("factors.id", ondelete="SET NULL"), index=True, nullable=True
    )
    strategy_version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    code_snapshot: Mapped[str] = mapped_column(Text, default="", nullable=False)
    symbols: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    engine: Mapped[str] = mapped_column(String(32), default="domestic", nullable=False)
    market: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    period: Mapped[str] = mapped_column(String(32), default="1d", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    equity_curve: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    drawdown_curve: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    trades: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    logs: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    strategy: Mapped[Strategy | None] = relationship(back_populates="runs")


class BacktestJob(Base):
    """持久化回测队列任务；完整结果仍存放在 BacktestRun。"""

    __tablename__ = "backtest_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("backtest_runs.id", ondelete="SET NULL"), index=True, nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.now, nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SimulationAccount(Base, TimestampMixin):
    """一个发布到仿真环境的策略实例。

    每次发布都会生成新账户，旧账户标记为 superseded 并保留订单 / 头寸 /
    损益历史；这样调整名义本金或运行参数不会污染原仿真账本。
    """

    __tablename__ = "simulation_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    strategy_id: Mapped[int | None] = mapped_column(
        ForeignKey("strategies.id", ondelete="SET NULL"), index=True, nullable=True
    )
    backtest_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("backtest_runs.id", ondelete="SET NULL"), index=True, nullable=True
    )
    mode: Mapped[str] = mapped_column(String(16), default="simulation", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="stopped", index=True, nullable=False)
    auto_start: Mapped[bool] = mapped_column(default=True, nullable=False)

    strategy_version_no: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    code_snapshot: Mapped[str] = mapped_column(Text, default="", nullable=False)
    market: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    period: Mapped[str] = mapped_column(String(32), default="1d", nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    execution: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    notional_capital: Mapped[float] = mapped_column(Float, nullable=False)
    cash: Mapped[float] = mapped_column(Float, nullable=False)
    equity: Mapped[float] = mapped_column(Float, nullable=False)
    position_value: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    margin_used: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    unrealized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_fees: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    last_targets: Mapped[dict[str, float]] = mapped_column(JSON, default=dict, nullable=False)
    last_market_time: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    last_signal_time: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.now, nullable=False
    )


class SimulationPosition(Base):
    """仿真账户的净头寸；数量为带方向的合约 / 股数。"""

    __tablename__ = "simulation_positions"
    __table_args__ = (
        UniqueConstraint("simulation_id", "symbol", name="uq_simulation_position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_id: Mapped[int] = mapped_column(
        ForeignKey("simulation_accounts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    quantity: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    available_quantity: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    avg_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    last_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    market_value: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    unrealized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    trade_date: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.now, onupdate=datetime.now, nullable=False
    )


class SimulationOrder(Base):
    """仿真成交记录。当前撮合模型为行情价即时成交，保留订单生命周期字段。"""

    __tablename__ = "simulation_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_id: Mapped[int] = mapped_column(
        ForeignKey("simulation_accounts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    order_ref: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    order_type: Mapped[str] = mapped_column(String(16), default="market", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="filled", index=True, nullable=False)
    target_weight: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    requested_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    fill_price: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    notional: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    fee: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    signal_time: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    reason: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.now, nullable=False
    )
    filled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SimulationSignal(Base):
    """Persisted strategy target plans for one simulation account."""

    __tablename__ = "simulation_signals"
    __table_args__ = (
        UniqueConstraint(
            "simulation_id",
            "signal_time",
            name="uq_simulation_signal_time",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_id: Mapped[int] = mapped_column(
        ForeignKey("simulation_accounts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    signal_time: Mapped[str] = mapped_column(String(64), nullable=False)
    market_time: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    source: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    targets: Mapped[dict[str, float]] = mapped_column(JSON, default=dict, nullable=False)
    prices: Mapped[dict[str, float]] = mapped_column(JSON, default=dict, nullable=False)
    #: 逐标的明细：名称、持仓数量/成本、参考价、盈亏、持有时间等（平仓信号重点展示）。
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    #: bar=策略日线求值；morning=早盘；close=日盘收盘；night=期货夜盘。
    slot: Mapped[str] = mapped_column(String(16), default="bar", nullable=False)
    #: open_long / open_short / close / hold / flat；多标的混合时为 mixed。
    action: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    changed: Mapped[bool] = mapped_column(default=False, nullable=False)
    order_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.now, nullable=False
    )


class SimulationEquityPoint(Base):
    """仿真账户权益快照，用于分时 / 分段持仓损益分析。"""

    __tablename__ = "simulation_equity_points"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_id: Mapped[int] = mapped_column(
        ForeignKey("simulation_accounts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    time: Mapped[str] = mapped_column(String(64), nullable=False)
    cash: Mapped[float] = mapped_column(Float, nullable=False)
    equity: Mapped[float] = mapped_column(Float, nullable=False)
    position_value: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    margin_used: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    unrealized_pnl: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    total_fees: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    exposure: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.now, nullable=False
    )


class SimulationLog(Base):
    """仿真执行日志。"""

    __tablename__ = "simulation_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simulation_id: Mapped[int] = mapped_column(
        ForeignKey("simulation_accounts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    level: Mapped[str] = mapped_column(String(16), default="info", nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.now, nullable=False
    )


class SignalNotificationState(Base):
    """Last successfully delivered target for one strategy/channel combination."""

    __tablename__ = "signal_notification_states"
    __table_args__ = (
        UniqueConstraint(
            "strategy_id",
            "market",
            "symbol",
            "channel",
            name="uq_signal_notification_state",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[int] = mapped_column(
        ForeignKey("strategies.id", ondelete="CASCADE"), index=True, nullable=False
    )
    market: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    delivered_target: Mapped[int | None] = mapped_column(Integer, nullable=True)
    delivered_signal_time: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )


class SyncRun(Base):
    """一次数据同步任务的可恢复状态与最终摘要。"""

    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    reason: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    force: Mapped[bool] = mapped_column(default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    stage: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.now, nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WatchItem(Base, TimestampMixin):
    """自选品种：按市场分类展示，行情由 /watchlist/quotes 实时补充。"""

    __tablename__ = "watch_items"
    __table_args__ = (UniqueConstraint("market", "symbol", name="uq_watch_market_symbol"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    market: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class QaSession(Base, TimestampMixin):
    """一次问答会话（同一个 thread_id 下的多轮对话）。"""

    __tablename__ = "qa_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    thread_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    market: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    symbol: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    period: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    turn_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    preview: Mapped[str] = mapped_column(Text, default="", nullable=False)

    turns: Mapped[list[QaTurnRecord]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="QaTurnRecord.seq",
        lazy="selectin",
    )


class QaTurnRecord(Base):
    """问答会话里的一轮记录：问题 + 助手产出（策略代码 / 回测结果的完整快照）。"""

    __tablename__ = "qa_turns"
    __table_args__ = (UniqueConstraint("session_id", "seq", name="uq_qa_turn_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("qa_sessions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    question: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="done", nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, nullable=False
    )

    session: Mapped[QaSession] = relationship(back_populates="turns")

class LocalSignalMessage(Base):
    """本地信号盒子的一条消息：与企业微信推送同文，供页面回看。"""

    __tablename__ = "local_signal_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16), default="simulation", nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.now, nullable=False, index=True
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
