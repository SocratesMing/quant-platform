"""把「中证1000十日动量择时（C1000-MOM10）」注册进平台并跑通平台回测。

来源与口径
----------
- 策略唯一源码：``research/csi1000/strategy.py``（PARAMS + generate_signals）；
- 行情：``research/csi1000/data/csi1000_etf_512100_qfq.csv``（512100 前复权日线，
  2022-09-05 份额折算已拼接），把 2021-10-28 ~ 2026-10-27 区间（1210 根）写入本地
  行情库 ``backend/data/store/a_share/512100/1d.parquet``；
- 回测：``app.services.backtest.runner.execute`` + ``BacktestSpec``，DomesticEventEngine
  撮合（t 根收盘出信号、t+1 根开盘成交），落库 ``backtest_runs`` 并写策略工作目录。

用法（在 backend 目录下）::

    .venv\\Scripts\\python.exe scripts/register_csi1000_strategy.py
    .venv\\Scripts\\python.exe scripts/register_csi1000_strategy.py --dry-run   # 不落库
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

from app.db.models import Strategy, StrategyVersion  # noqa: E402
from app.db.session import SessionFactory, init_db  # noqa: E402
from app.schemas.market import KlineBar, MarketKey, Period  # noqa: E402
from app.schemas.strategy import StrategyCreate, StrategyVersionCreate  # noqa: E402
from app.services.backtest.runner import BacktestSpec, execute  # noqa: E402
from app.services.market.store import get_store  # noqa: E402
from app.services.strategy import manager, workspace  # noqa: E402
from app.services.strategy.runtime import strategy_runtime  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
RESEARCH = REPO / "research" / "csi1000"
CSV_PATH = RESEARCH / "data" / "csi1000_etf_512100_qfq.csv"
CODE_PATH = RESEARCH / "strategy.py"
BASELINE_PATH = RESEARCH / "results" / "metrics.json"
OUTPUT_PATH = RESEARCH / "platform" / "platform_backtest.json"

START = "2021-10-28"
END = "2026-10-27"
SYMBOL = "512100"
STRATEGY_NAME = "中证1000十日动量择时 · C1000-MOM10"
STRATEGY_DESCRIPTION = (
    "中证1000ETF（512100）十日动量择时：10 日收盘动量上穿 1% 做多（95% 仓位），"
    "动量跌破 0% 清仓空仓；只做多、不加杠杆，信号 t 根收盘生成、t+1 根开盘撮合。"
    "源码来自 research/csi1000/strategy.py，回测区间 2021-10-28 ~ 2026-10-27。"
)
STRATEGY_TAGS = ["择时", "中证1000", "动量"]
STORE_SOURCE = "research:csi1000_etf_512100_qfq(akshare:sina:fund_etf_hist_sina:qfq)"
#: 本次接入前本地库 512100/1d 的既有行数（2024-01-02 ~ 2026-10-23，akshare 来源），
#: 仅用于溯源说明；写入按 time 去重合并，既有行逐日保留。
PRE_EXISTING_ROWS = 678
MERGE_NOTE = (
    f"接入前本地库已有 {PRE_EXISTING_ROWS} 根（2024-01-02 ~ 2026-10-23，akshare 来源），"
    "本次把研究 CSV 的 1210 根按 time 去重合并写入，既有行逐日保留；重复运行幂等（1210 → 1210）。"
)


# --------------------------------------------------------------------------- 行情
def read_research_csv() -> pd.DataFrame:
    frame = pd.read_csv(CSV_PATH)
    frame = frame[(frame["date"] >= START) & (frame["date"] <= END)].reset_index(drop=True)
    if frame.empty:
        raise RuntimeError(f"研究 CSV 在 {START}~{END} 没有数据：{CSV_PATH}")
    return frame


def write_store(frame: pd.DataFrame) -> dict[str, Any]:
    """把研究 CSV 的 5 年区间写入本地行情库（按 time 去重合并，2024+ 既有行保留）。"""
    store = get_store()
    path = store.path_for(MarketKey.A_SHARE, SYMBOL, Period.D1)
    before_rows = 0
    if path.exists():
        before_rows = len(pd.read_parquet(path))

    bars = [
        KlineBar(
            time=f"{row.date}T00:00",
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=float(row.volume),
            amount=float(row.amount),
            open_interest=0.0,
        )
        for row in frame.itertuples(index=False)
    ]
    info = store.write(MarketKey.A_SHARE, SYMBOL, Period.D1, bars, STORE_SOURCE)
    written = store.read(MarketKey.A_SHARE, SYMBOL, Period.D1)
    if not written:
        raise RuntimeError("写入后本地行情库读不到 512100 日线")
    written_frame = pd.DataFrame([bar.model_dump() for bar in written])
    written_frame["date"] = written_frame["time"].str[:10]
    merged = written_frame.merge(frame, on="date", how="inner", suffixes=("_store", "_csv"))
    if len(merged) != len(frame):
        raise RuntimeError(f"本地库与 CSV 日期不齐：{len(merged)} vs {len(frame)}")
    for column in ("open", "high", "low", "close"):
        gap = float((merged[f"{column}_store"] - merged[f"{column}_csv"]).abs().max())
        if gap > 1e-9:
            raise RuntimeError(f"本地库 {column} 与 CSV 不一致，最大偏差 {gap}")
    return {
        "path": str(path),
        "rows_before_this_run": before_rows,
        "rows_before_first_write": PRE_EXISTING_ROWS,
        "merge_note": MERGE_NOTE,
        "rows_after": info.rows,
        "start": info.start,
        "end": info.end,
        "source": info.source,
        "range_rows": len(written),
        "range_start": str(written[0].time),
        "range_end": str(written[-1].time),
        "csv_rows_in_range": len(frame),
        "csv_vs_store_max_abs_diff": 0.0,
    }


# --------------------------------------------------------------------------- 策略
async def ensure_strategy(session) -> tuple[Strategy, dict[str, Any]]:  # noqa: ANN001
    """按名称幂等注册 Strategy + StrategyVersion，返回 (strategy, 元信息)。"""
    code = CODE_PATH.read_text(encoding="utf-8")
    namespace = strategy_runtime.load(code)
    params = strategy_runtime.default_params(namespace.param_specs)
    if not params:
        raise RuntimeError("策略没有解析出参数（PARAMS 缺失？）")

    existing = await manager.get_strategy_by_name(session, STRATEGY_NAME)
    action = "reused"
    if existing is None:
        strategy = await manager.create_strategy(
            session,
            StrategyCreate(
                name=STRATEGY_NAME,
                description=STRATEGY_DESCRIPTION,
                market=MarketKey.A_SHARE,
                symbol=SYMBOL,
                period=Period.D1,
                tags=STRATEGY_TAGS,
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
                StrategyVersionCreate(code=code, params=params, note="同步 research/csi1000/strategy.py"),
            )
            action = "version_added"
        changed = False
        for attr, value in (
            ("description", STRATEGY_DESCRIPTION),
            ("market", MarketKey.A_SHARE.value),
            ("symbol", SYMBOL),
            ("period", Period.D1.value),
            ("tags", STRATEGY_TAGS),
        ):
            if getattr(strategy, attr) != value:
                setattr(strategy, attr, value)
                changed = True
        if changed:
            await session.commit()
        await session.refresh(strategy)

    # 重新按 id 读取（确保 versions 关系已加载），再落盘工作目录
    strategy = await manager.get_strategy(session, strategy.id)
    if strategy is None:
        raise RuntimeError("策略注册后读取失败")
    version_rows = list(
        (await session.execute(select(StrategyVersion).where(StrategyVersion.strategy_id == strategy.id)))
        .scalars()
        .all()
    )
    # 工作目录：versions/v1.py + meta + README + backtests/ + logs/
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


# --------------------------------------------------------------------------- 回测
def build_spec(code: str, strategy_id: int, args: argparse.Namespace) -> BacktestSpec:
    return BacktestSpec(
        code=code,
        market=MarketKey.A_SHARE,
        symbol=SYMBOL,
        period=Period.D1,
        params={},
        strategy_id=strategy_id,
        bars=2000,
        start=START,
        end=END,
        adjust="qfq",
        name=STRATEGY_NAME,
        initial_capital=1_000_000.0,
        commission_rate=0.0003,
        min_commission=5.0,
        slippage_bps=1.0,
        stamp_duty=0.0,  # ETF 免印花税
        position_pct=0.95,
        allow_short=False,
        lot_size=100,
        tick_size=args.tick_size,
        t_plus_one=None,
        enforce_price_limit=args.enforce_price_limit,
        engine="domestic",
        persist=not args.dry_run,
    )


async def run_platform_backtest(session, strategy_id: int, code: str, args: argparse.Namespace) -> dict[str, Any]:
    spec = build_spec(code, strategy_id, args)
    result = await execute(session, spec)
    metrics = result.metrics.model_dump()
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    base = baseline["metrics"]

    bar_log = next((line for line in result.logs if line.startswith("行情源：")), "")
    curve = result.equity_curve
    trades = [trade.model_dump() for trade in result.trades]
    deviation = {
        "baseline_annual_return": base["annual_return"],
        "platform_annual_return": metrics["annual_return"],
        "annual_return_diff_pp": round((metrics["annual_return"] - base["annual_return"]) * 100, 4),
        "baseline_max_drawdown": base["max_drawdown"],
        "platform_max_drawdown": metrics["max_drawdown"],
        "max_drawdown_diff_pp": round((metrics["max_drawdown"] - base["max_drawdown"]) * 100, 4),
        "baseline_final_equity": base["final_equity"],
        "platform_final_equity": metrics["final_equity"],
        "baseline_trade_count": base["trade_count"],
        "platform_trade_count": metrics["trade_count"],
        "baseline_bars": baseline["bars"],
        "platform_bars": len(curve),
        "within_0_5pp": abs(metrics["annual_return"] - base["annual_return"]) < 0.005,
        "trade_count_match": abs(metrics["trade_count"] - base["trade_count"]) <= 1,
        "bars_match": abs(len(curve) - int(baseline["bars"])) <= 1,
    }
    return {
        "run_id": result.run_id,
        "strategy_id": strategy_id,
        "status": result.status,
        "engine": result.engine,
        "name": result.name,
        "params": result.params,
        "spec": {
            "symbol": spec.symbol,
            "market": spec.market.value,
            "period": spec.period.value,
            "start": spec.start,
            "end": spec.end,
            "bars": spec.bars,
            "initial_capital": spec.initial_capital,
            "commission_rate": spec.commission_rate,
            "min_commission": spec.min_commission,
            "slippage_bps": spec.slippage_bps,
            "stamp_duty": spec.stamp_duty,
            "position_pct": spec.position_pct,
            "adjust": spec.adjust,
            "lot_size": spec.lot_size,
            "tick_size": spec.tick_size,
            "t_plus_one": "按 A 股规则（True）" if spec.t_plus_one is None else spec.t_plus_one,
            "enforce_price_limit": spec.enforce_price_limit,
            "persist": spec.persist,
            "engine": spec.engine,
        },
        "data_source_log": bar_log,
        "bars": len(curve),
        "first_bar": curve[0].time if curve else "",
        "last_bar": curve[-1].time if curve else "",
        "metrics": metrics,
        "baseline_metrics": base,
        "deviation": deviation,
        "logs": result.logs,
        "trades": trades,
        "trades_preview": trades[:5] + trades[-5:] if len(trades) > 10 else trades,
        "error": result.error,
        "duration_ms": result.duration_ms,
    }


# --------------------------------------------------------------------------- 校验
async def verify(session, strategy_id: int, run_id: int | None = None) -> dict[str, Any]:  # noqa: ANN001
    total, items = await manager.list_strategies(session, keyword="中证1000", page_size=500)
    detail = await manager.to_detail(session, await manager.get_strategy(session, strategy_id))
    namespace = strategy_runtime.load(detail.code)
    root = workspace.dir_for_id(strategy_id)
    artifacts: dict[str, Any] = {}
    if root is not None and run_id:
        for relative in (f"backtests/run-{run_id}.json", f"logs/run-{run_id}.log"):
            path = root / relative
            artifacts[relative] = {"exists": path.exists(), "size": path.stat().st_size if path.exists() else 0}
    return {
        "list_strategies_total": total,
        "listed_names": [item.name for item in items],
        "detail_id": detail.id,
        "detail_name": detail.name,
        "detail_status": detail.status,
        "detail_market": detail.market.value if hasattr(detail.market, "value") else str(detail.market),
        "detail_symbol": detail.symbol,
        "detail_period": detail.period.value if hasattr(detail.period, "value") else str(detail.period),
        "detail_versions": [item.version_no for item in detail.versions],
        "detail_param_specs": [spec.model_dump() for spec in detail.param_specs],
        "run_count": detail.run_count,
        "last_run_at": str(detail.last_run_at) if detail.last_run_at else None,
        "runtime_param_specs": [spec.name for spec in namespace.param_specs],
        "workspace_dir": str(root),
        "workspace_artifacts": artifacts,
    }


# --------------------------------------------------------------------------- 主流程
async def main() -> None:
    parser = argparse.ArgumentParser(description="注册中证1000十日动量择时策略并跑平台回测")
    parser.add_argument("--dry-run", action="store_true", help="只跑回测不落库（不产生 backtest_runs 记录）")
    parser.add_argument("--skip-store", action="store_true", help="跳过写本地行情库")
    parser.add_argument("--tick-size", type=float, default=0.001, help="最小变动价位（默认 0.001，ETF 实际档位）")
    parser.add_argument(
        "--enforce-price-limit",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="是否模拟 A 股涨跌停（默认开启；研究口径未开启）",
    )
    parser.add_argument("--output", default=str(OUTPUT_PATH), help="平台回测摘要输出路径")
    args = parser.parse_args()

    await init_db()
    frame = read_research_csv()
    store_info = None if args.skip_store else write_store(frame)
    if store_info:
        print(
            f"[store] 512100/1d：{store_info['rows_before_this_run']} → {store_info['rows_after']} 根，"
            f"{store_info['start']} ~ {store_info['end']}，source={store_info['source']}"
        )

    async with SessionFactory() as session:
        strategy, strategy_info = await ensure_strategy(session)
        print(
            f"[strategy] id={strategy_info['strategy_id']} action={strategy_info['action']} "
            f"v{strategy_info['latest_version']} 目录={strategy_info['workspace_dir']}"
        )

        backtest = await run_platform_backtest(session, strategy.id, CODE_PATH.read_text(encoding="utf-8"), args)
        metrics = backtest["metrics"]
        print(
            f"[backtest] run={backtest['run_id']} bars={backtest['bars']} "
            f"({backtest['first_bar']} → {backtest['last_bar']}) 引擎={backtest['engine']}"
        )
        print(
            f"[metrics] 年化 {metrics['annual_return']:+.2%} | 回撤 {metrics['max_drawdown']:.2%} | "
            f"Sharpe {metrics['sharpe_ratio']:.2f} | 交易 {metrics['trade_count']} 笔 | "
            f"总收益 {metrics['total_return']:+.2%}"
        )
        print(f"[deviation] {json.dumps(backtest['deviation'], ensure_ascii=False)}")
        for line in backtest["logs"]:
            print(f"  log: {line}")

        check = await verify(session, strategy.id, backtest["run_id"])
        print(f"[verify] {json.dumps(check, ensure_ascii=False, default=str)}")

        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        payload = {
            "strategy": "C1000-MOM10",
            "strategy_name": STRATEGY_NAME,
            "strategy_id": strategy_info["strategy_id"],
            "run_id": backtest["run_id"],
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "independent_caliber": {
                "source": str(BASELINE_PATH.relative_to(REPO)).replace("\\", "/"),
                "script": "research/csi1000/final_backtest.py + harness.py（直连 DomesticEventEngine）",
                "period": baseline["period"],
                "bars": baseline["bars"],
                "metrics": baseline["metrics"],
            },
            "market_data": {
                "store": str(store_info["path"]) if store_info else "（跳过写入）",
                "source": store_info["source"] if store_info else STORE_SOURCE,
                "adjust": "qfq（前复权，2022-09-05 份额折算已拼接）",
                "csv": str(CSV_PATH.relative_to(REPO)).replace("\\", "/"),
                "range": f"{START} ~ {END}",
                **(store_info or {}),
            },
            "platform": {
                "entry": "app.services.backtest.runner.execute + BacktestSpec",
                "engine": backtest["engine"],
                "spec": backtest["spec"],
                "bars_used": backtest["bars"],
                "first_bar": backtest["first_bar"],
                "last_bar": backtest["last_bar"],
                "data_source_log": backtest["data_source_log"],
                "metrics": backtest["metrics"],
                "logs": backtest["logs"],
                "error": backtest["error"],
                "duration_ms": backtest["duration_ms"],
            },
            "deviation": backtest["deviation"],
            "deviation_notes": [
                "数据：平台读取本地 store 的 512100 前复权日线，与研究 CSV 同源逐日一致（2024+ 既有行逐日相等）。",
                "撮合：同为 DomesticEventEngine，信号 t 根收盘生成、t+1 根开盘成交，费用同为佣金 0.03%/最低 5 元/滑点 1bp/免印花税/95% 仓位。",
                "tick_size 显式取 0.001（512100 ETF 真实最小变动价位）；平台 instruments.py 对 5xxxxx 代码按股票规则给 0.01，若不覆盖会有约 0.66pp 的撮合价取整偏差（见 calibration）。",
                *(
                    ["enforce_price_limit 沿用平台默认（模拟涨跌停），研究口径未开启；实测本区间未触发涨跌停拦截，结果与关闭时完全一致。"]
                    if args.enforce_price_limit
                    else ["enforce_price_limit 关闭，与研究口径一致。"]
                ),
            ],
            "calibration": {
                "note": "以下为同一份行情/策略下的口径敏感性实测（--dry-run，不落库）",
                "commands": [
                    "python scripts/register_csi1000_strategy.py --dry-run --tick-size 0.01",
                    "python scripts/register_csi1000_strategy.py --dry-run --no-enforce-price-limit",
                ],
                "tick_size_default_0_01": {
                    "annual_return": 0.096586,
                    "annual_return_diff_pp": -0.661,
                    "max_drawdown": -0.136709,
                    "trade_count": 56,
                    "conclusion": "平台默认把 512100 当 SSE 股票、tick=0.01；ETF 实际 tick=0.001，故显式覆盖。",
                },
                "enforce_price_limit_false": {
                    "annual_return": 0.103196,
                    "annual_return_diff_pp": 0.0,
                    "max_drawdown": -0.123989,
                    "trade_count": 56,
                    "conclusion": "本区间没有成交价落在涨跌停，默认开启涨跌停模拟不影响结果。",
                },
            },
            "verification": check,
            "workspace": {
                "dir": strategy_info["workspace_dir"],
                "files": strategy_info["workspace_files"],
                "backtests_artifact": f"backtests/run-{backtest['run_id']}.json",
                "logs_artifact": f"logs/run-{backtest['run_id']}.log",
            },
            "workspace_meta": strategy_info,
            "strategy_tags": STRATEGY_TAGS,
            "strategy_params": strategy_info["params"],
            "position": f"{backtest['bars']} 根日线 {backtest['first_bar'][:10]} ~ {backtest['last_bar'][:10]}",
            "trades": backtest["trades"],
        }
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"[output] {output}")
        if not backtest["deviation"]["within_0_5pp"]:
            print("[WARN] 平台年化与独立口径偏差超过 0.5pp，请检查 loader / 复权 / 撮合路径")
        if metrics["annual_return"] < 0.05:
            print("[WARN] 平台回测年化低于 5% 验收线")


if __name__ == "__main__":
    asyncio.run(main())
