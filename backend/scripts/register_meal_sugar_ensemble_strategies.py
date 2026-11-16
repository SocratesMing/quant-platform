"""把「豆粕多模型综合信号」与「白糖多模型综合信号」注册进策略平台并跑平台回测。

来源与口径
----------
- 策略源码（平台单文件版，合规沙箱：只用 numpy/pandas/math，无 import）：
    research/soybean_meal/platform/strategy_soybean_meal_ensemble.py
    research/white_sugar/platform/strategy_white_sugar_ensemble.py
- 行情：研究项目的比率后复权主连日线
    research/soybean_meal/data/raw/M_continuous.csv   （M0）
    research/white_sugar/data/raw/SR_continuous.csv  （SR0）
  写入本地行情库 backend/data/store/futures/<symbol>/1d.parquet（按 time 去重合并）；
- 回测：app.services.backtest.runner.execute + BacktestSpec（DomesticEventEngine，
  T 日收盘信号 → T+1 开盘成交；期货、允许做空、1 手 = 10 吨、保证金/手续费按研究口径）；
- 校验：平台策略在相同行情上的信号必须与研究项目综合信号逐日完全一致。

用法（在 backend 目录下）::

    .venv\\Scripts\\python.exe scripts/register_meal_sugar_ensemble_strategies.py
    .venv\\Scripts\\python.exe scripts/register_meal_sugar_ensemble_strategies.py --skip-store
    .venv\\Scripts\\python.exe scripts/register_meal_sugar_ensemble_strategies.py --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, ".")

import pandas as pd  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.db.models import StrategyVersion  # noqa: E402
from app.db.session import SessionFactory, init_db  # noqa: E402
from app.schemas.market import KlineBar, MarketKey, Period  # noqa: E402
from app.schemas.strategy import StrategyCreate, StrategyVersionCreate  # noqa: E402
from app.services.backtest.runner import BacktestSpec, execute  # noqa: E402
from app.services.market.store import get_store  # noqa: E402
from app.services.strategy import manager, workspace  # noqa: E402
from app.services.strategy.runtime import strategy_runtime  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent

CASES: list[dict[str, Any]] = [
    {
        "key": "soybean_meal",
        "name": "豆粕多模型综合信号 · M-ENSEMBLE",
        "symbol": "M0",
        "market": MarketKey.FUTURES,
        "code": REPO / "research/soybean_meal/platform/strategy_soybean_meal_ensemble.py",
        "research_dir": REPO / "research/soybean_meal",
        "csv": REPO / "research/soybean_meal/data/raw/M_continuous.csv",
        "description": (
            "豆粕（M）规则多模型综合信号：趋势/波段/震荡三模型加权投票（趋势 0.45/0.40/0.15，"
            "震荡 0.15/0.35/0.50），ADX/ER 识别行情状态，加权得分≥0.35 且至少 2 个模型同向才持仓；"
            "空头/多头/空仓均可。源码来自 research/soybean_meal，回测区间 2019-01-02 ~ 2026-11-06。"
        ),
        "tags": ["期货", "豆粕", "多模型", "综合信号"],
        "start": "2019-01-02",
        "initial_capital": 100_000.0,
        "position_pct": 0.06,
        "margin_rate": 0.07,
        "commission_per_lot": 0.03,
        "slippage_bps": 3.3,
        "store_source": "research:soybean_meal/M_continuous(ratio back-adjusted; akshare:sina:futures_zh_daily_sina contracts)",
    },
    {
        "key": "white_sugar",
        "name": "白糖多模型综合信号 · SR-ENSEMBLE",
        "symbol": "SR0",
        "market": MarketKey.FUTURES,
        "code": REPO / "research/white_sugar/platform/strategy_white_sugar_ensemble.py",
        "research_dir": REPO / "research/white_sugar",
        "csv": REPO / "research/white_sugar/data/raw/SR_continuous.csv",
        "description": (
            "白糖（SR）规则多模型综合信号：按 IS 夏普筛选后仅震荡模型入选（布林 15/2.0 + RSI14 均值回归，"
            "ADX<30 才启用），|得分|≥0.20 才给目标仓位；多空双向。源码来自 research/white_sugar，"
            "回测区间 2019-09-02 ~ 2026-11-06。"
        ),
        "tags": ["期货", "白糖", "多模型", "综合信号"],
        "start": "2019-09-02",
        "initial_capital": 100_000.0,
        "position_pct": 0.10,
        "margin_rate": 0.09,
        "commission_per_lot": 3.0,
        "slippage_bps": 1.0,
        "store_source": "research:white_sugar/SR_continuous(ratio back-adjusted; akshare:sina:futures_zh_daily_sina contracts)",
    },
]

END = "2026-11-06"
MULTIPLIER = 10.0
TICK_SIZE = 1.0


# --------------------------------------------------------------------------- 行情
def read_research_csv(case: dict[str, Any]) -> pd.DataFrame:
    frame = pd.read_csv(case["csv"])
    frame["date"] = pd.to_datetime(frame["date"]).dt.strftime("%Y-%m-%d")
    frame = frame[frame["date"] <= END].reset_index(drop=True)
    if frame.empty:
        raise RuntimeError(f"研究 CSV 无数据：{case['csv']}")
    for col in ("open", "high", "low", "close"):
        if col not in frame.columns:
            raise RuntimeError(f"研究 CSV 缺少列 {col}：{case['csv']}")
    return frame


def write_store(case: dict[str, Any], frame: pd.DataFrame) -> dict[str, Any]:
    store = get_store()
    symbol = case["symbol"]
    path = store.path_for(MarketKey.FUTURES, symbol, Period.D1)
    before = 0
    if path.exists():
        before = len(pd.read_parquet(path))

    def _amount(row: Any) -> float:
        vol = float(getattr(row, "volume", 0.0) or 0.0)
        close = float(row.close)
        return vol * MULTIPLIER * close

    bars = [
        KlineBar(
            time=f"{row.date}T00:00",
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=float(getattr(row, "volume", 0.0) or 0.0),
            amount=_amount(row),
            open_interest=float(getattr(row, "hold", 0.0) or 0.0),
        )
        for row in frame.itertuples(index=False)
    ]
    info = store.write(MarketKey.FUTURES, symbol, Period.D1, bars, case["store_source"])
    written = store.read(MarketKey.FUTURES, symbol, Period.D1)
    if not written:
        raise RuntimeError(f"写入后本地库读不到 {symbol}")
    written_frame = pd.DataFrame([bar.model_dump() for bar in written])
    written_frame["date"] = written_frame["time"].str[:10]
    merged = written_frame.merge(frame, on="date", how="inner", suffixes=("_store", "_csv"))
    if len(merged) != len(frame):
        raise RuntimeError(f"{symbol} 本地库与 CSV 日期不齐：{len(merged)} vs {len(frame)}")
    for column in ("open", "high", "low", "close"):
        gap = float((merged[f"{column}_store"] - merged[f"{column}_csv"]).abs().max())
        if gap > 1e-9:
            raise RuntimeError(f"{symbol} 本地库 {column} 与 CSV 不一致，最大偏差 {gap}")
    return {
        "symbol": symbol,
        "path": str(path),
        "rows_before": before,
        "rows_after": info.rows,
        "range_rows": len(frame),
        "start": str(written[0].time),
        "end": str(written[-1].time),
        "source": info.source,
        "max_abs_diff": 0.0,
    }


def to_platform_frame(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": frame["date"] + "T00:00",
            "open": frame["open"],
            "high": frame["high"],
            "low": frame["low"],
            "close": frame["close"],
            "volume": frame.get("volume", 0.0),
            "amount": 0.0,
            "open_interest": frame.get("hold", 0.0),
        }
    )


# --------------------------------------------------------------------------- 策略注册
async def ensure_strategy(session, case: dict[str, Any]) -> tuple[Any, dict[str, Any]]:  # noqa: ANN001
    code = case["code"].read_text(encoding="utf-8")
    namespace = strategy_runtime.load(code)
    params = strategy_runtime.default_params(namespace.param_specs)
    if not params:
        raise RuntimeError(f"{case['name']} 没有解析出参数（PARAMS 缺失？）")

    existing = await manager.get_strategy_by_name(session, case["name"])
    action = "reused"
    if existing is None:
        strategy = await manager.create_strategy(
            session,
            StrategyCreate(
                name=case["name"],
                description=case["description"],
                market=case["market"],
                symbol=case["symbol"],
                period=Period.D1,
                tags=case["tags"],
                params=params,
                code=code,
            ),
        )
        action = "created"
    else:
        strategy = existing
        latest = max(strategy.versions, key=lambda item: item.version_no) if strategy.versions else None
        if latest is None or latest.code != code:
            await manager.save_version(
                session,
                strategy,
                StrategyVersionCreate(code=code, params=params, note=f"同步 {case['code'].name}"),
            )
            action = "version_added"
        changed = False
        for attr, value in (
            ("description", case["description"]),
            ("market", case["market"].value),
            ("symbol", case["symbol"]),
            ("period", Period.D1.value),
            ("tags", case["tags"]),
        ):
            if getattr(strategy, attr) != value:
                setattr(strategy, attr, value)
                changed = True
        if changed:
            await session.commit()
        await session.refresh(strategy)

    strategy = await manager.get_strategy(session, strategy.id)
    version_rows = list(
        (await session.execute(select(StrategyVersion).where(StrategyVersion.strategy_id == strategy.id)))
        .scalars()
        .all()
    )
    snapshot = workspace.snapshot(strategy, code=code, versions=version_rows)
    root = await asyncio.to_thread(workspace.sync_versions, snapshot)
    return strategy, {
        "action": action,
        "strategy_id": strategy.id,
        "latest_version": strategy.latest_version,
        "version_count": len(version_rows),
        "params": dict(strategy.params),
        "code_bytes": len(code.encode("utf-8")),
        "workspace_dir": str(root),
        "workspace_files": sorted(
            str(item.relative_to(root)).replace("\\", "/") for item in root.rglob("*") if item.is_file()
        ),
    }


# --------------------------------------------------------------------------- 回测 / 校验
def build_spec(case: dict[str, Any], code: str, strategy_id: int, persist: bool) -> BacktestSpec:
    return BacktestSpec(
        code=code,
        market=case["market"],
        symbol=case["symbol"],
        period=Period.D1,
        params={},
        strategy_id=strategy_id,
        bars=5000,
        start=case["start"],
        end=END,
        adjust="none",
        name=case["name"],
        initial_capital=float(case["initial_capital"]),
        commission_rate=0.0,
        min_commission=0.0,
        slippage_bps=float(case["slippage_bps"]),
        stamp_duty=0.0,
        position_pct=float(case["position_pct"]),
        allow_short=True,
        contract_multiplier=MULTIPLIER,
        margin_rate=float(case["margin_rate"]),
        lot_size=1,
        tick_size=TICK_SIZE,
        t_plus_one=False,
        enforce_price_limit=False,
        commission_per_lot=float(case["commission_per_lot"]),
        close_today_commission_rate=0.0,
        engine="domestic",
        persist=persist,
    )


def research_baseline(case: dict[str, Any]) -> dict[str, Any]:
    path = case["research_dir"] / "output" / "backtest" / "metrics.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    rec = payload["models"]["ensemble"]
    metrics = rec["periods"].get("全样本") or {}
    return {
        "source": str(path.relative_to(REPO)).replace("\\", "/"),
        "sizing": "1 手 / 5 万本金，1 吨乘数 10（研究口径）",
        "metrics": {
            k: metrics.get(k)
            for k in ("ann", "mdd", "sharpe", "calmar", "win_rate", "profit_factor", "trades")
        },
    }


def platform_metrics(result: Any) -> dict[str, Any]:
    m = result.metrics.model_dump()
    return {
        "annual_return": m.get("annual_return"),
        "max_drawdown": m.get("max_drawdown"),
        "sharpe_ratio": m.get("sharpe_ratio"),
        "total_return": m.get("total_return"),
        "final_equity": m.get("final_equity"),
        "trade_count": m.get("trade_count"),
        "win_rate": m.get("win_rate"),
        "profit_factor": m.get("profit_factor"),
    }


def verify_signals(case: dict[str, Any], frame: pd.DataFrame) -> dict[str, Any]:
    """平台策略信号 vs 研究综合信号（研究 equity.csv 的 target 为 T+1 执行列，需 shift(-1)）。"""
    code = case["code"].read_text(encoding="utf-8")
    sig, namespace = strategy_runtime.generate_signals(code, to_platform_frame(frame))
    eq_path = case["research_dir"] / "output" / "backtest" / "ensemble" / "equity.csv"
    eq = pd.read_csv(eq_path)
    eq["date"] = pd.to_datetime(eq["date"]).dt.strftime("%Y-%m-%d")
    eq["raw_signal"] = eq["target"].shift(-1)  # target 列是「次日执行」列
    merged = pd.DataFrame({"date": frame["date"], "platform": sig.to_numpy()}).merge(
        eq[["date", "raw_signal"]], on="date", how="left"
    )
    valid = merged["raw_signal"].notna()
    mismatch = int(
        (merged.loc[valid, "platform"].astype(int) != merged.loc[valid, "raw_signal"].astype(int)).sum()
    )
    return {
        "checked_bars": int(valid.sum()),
        "mismatch_bars": mismatch,
        "identical": mismatch == 0,
        "params": {spec.name: spec.default for spec in namespace.param_specs},
    }


# --------------------------------------------------------------------------- 主流程
async def run_case(session, case: dict[str, Any], store_info: dict[str, Any] | None,  # noqa: ANN001
                   args: argparse.Namespace) -> dict[str, Any]:
    code = case["code"].read_text(encoding="utf-8")
    strategy, strategy_info = await ensure_strategy(session, case)
    print(
        f"[{case['key']}] strategy id={strategy_info['strategy_id']} action={strategy_info['action']} "
        f"v{strategy_info['latest_version']} dir={strategy_info['workspace_dir']}"
    )

    spec = build_spec(case, code, strategy.id, persist=not args.dry_run)
    result = await execute(session, spec)
    metrics = platform_metrics(result)
    curve = result.equity_curve
    print(
        f"[{case['key']}] backtest run={result.run_id} bars={len(curve)} "
        f"({curve[0].time[:10] if curve else '—'} → {curve[-1].time[:10] if curve else '—'}) "
        f"engine={result.engine}"
    )
    print(
        f"[{case['key']}] 年化 {metrics['annual_return']:+.2%} | 回撤 {metrics['max_drawdown']:.2%} | "
        f"Sharpe {metrics['sharpe_ratio']:.2f} | 交易 {metrics['trade_count']} 笔"
    )

    frame = read_research_csv(case)
    signal_check = verify_signals(case, frame)
    print(
        f"[{case['key']}] signal check: {signal_check['checked_bars']} bars, "
        f"mismatch={signal_check['mismatch_bars']} (identical={signal_check['identical']})"
    )

    # 平台策略列表校验
    total, items = await manager.list_strategies(session, keyword=case["symbol"], page_size=500)
    listed = [{"id": item.id, "name": item.name, "market": item.market, "symbol": item.symbol,
               "status": item.status} for item in items]

    payload = {
        "case": case["key"],
        "strategy_name": case["name"],
        "strategy_id": strategy_info["strategy_id"],
        "run_id": result.run_id,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "strategy": {
            "source": str(case["code"].relative_to(REPO)).replace("\\", "/"),
            "code_bytes": strategy_info["code_bytes"],
            "params": strategy_info["params"],
            "tags": case["tags"],
            "description": case["description"],
            "workspace": {
                "dir": strategy_info["workspace_dir"],
                "files": strategy_info["workspace_files"],
                "backtests_artifact": f"backtests/run-{result.run_id}.json",
                "logs_artifact": f"logs/run-{result.run_id}.log",
            },
        },
        "market_data": {
            "store": store_info,
            "research_csv": str(case["csv"].relative_to(REPO)).replace("\\", "/"),
            "adjust": "ratio（后复权主连，研究口径）",
        },
        "platform": {
            "entry": "app.services.backtest.runner.execute + BacktestSpec",
            "engine": result.engine,
            "status": result.status,
            "spec": {
                "market": spec.market.value,
                "symbol": spec.symbol,
                "period": spec.period.value,
                "start": spec.start,
                "end": spec.end,
                "initial_capital": spec.initial_capital,
                "position_pct": spec.position_pct,
                "allow_short": spec.allow_short,
                "contract_multiplier": spec.contract_multiplier,
                "margin_rate": spec.margin_rate,
                "commission_per_lot": spec.commission_per_lot,
                "slippage_bps": spec.slippage_bps,
                "persist": spec.persist,
            },
            "metrics": metrics,
            "bars": len(curve),
            "first_bar": curve[0].time if curve else "",
            "last_bar": curve[-1].time if curve else "",
            "trades": len(result.trades),
            "logs": result.logs,
            "error": result.error,
            "duration_ms": result.duration_ms,
        },
        "research_baseline": research_baseline(case),
        "signal_reproduction": signal_check,
        "platform_strategies_listed": {"total": total, "items": listed},
        "notes": [
            "平台回测仓位按 position_pct/margin_rate 折算手数（约 0.6~1.1 倍名义敞口），"
            "与研究项目「固定 1 手 / 5 万本金」的绝对收益不可直接比较，方向与净值形态应一致。",
            "平台行情库写入的是研究项目的比率后复权主连（最近一段为真实价格，历史段按换月比率缩放）；"
            "同一品种若被其它策略复用需注意复权口径。",
            "平台策略沙箱只允许 numpy/pandas/math，故 4 个 ML 模型（sklearn/torch）未上平台，仍在研究端输出观察信号。",
        ],
    }
    out = case["research_dir"] / "platform" / "platform_backtest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"[{case['key']}] output: {out}")
    return payload


async def main() -> None:
    parser = argparse.ArgumentParser(description="注册豆粕/白糖综合信号策略并跑平台回测")
    parser.add_argument("--dry-run", action="store_true", help="回测不落库（不产生 backtest_runs 记录）")
    parser.add_argument("--skip-store", action="store_true", help="跳过写本地行情库")
    args = parser.parse_args()

    await init_db()
    for case in CASES:
        frame = read_research_csv(case)
        store_info = None
        if not args.skip_store:
            store_info = write_store(case, frame)
            print(
                f"[{case['key']}] store {case['symbol']}: {store_info['rows_before']} → "
                f"{store_info['rows_after']} 根，{store_info['start'][:10]} ~ {store_info['end'][:10]}"
            )
        async with SessionFactory() as session:
            await run_case(session, case, store_info, args)


if __name__ == "__main__":
    asyncio.run(main())
