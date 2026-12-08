"""重算「剔除贴涨停」后的选股，并审计历史成交里有多少笔是买不进的封板票。

只读本地 parquet + 数据库回测记录。用法：
    python audit_limit_filter.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

import diag_ls_mom3 as diag  # noqa: E402

from app.db.models import BacktestRun, SimulationAccount, Strategy  # noqa: E402
from app.db.session import SessionFactory  # noqa: E402
from app.schemas.market import MarketKey, Period  # noqa: E402
from app.services.market.store import get_store  # noqa: E402
from app.services.strategy.runtime import strategy_runtime  # noqa: E402

CODE_PATH = Path(__file__).resolve().parent / "strategy.py"
RUN_ID = 67
ACCOUNT_ID = 7
OLD_RULE = 0.0
NEW_RULE = 0.005


def load_frame(symbol: str, limit: int = 800) -> pd.DataFrame | None:
    bars = get_store().read(MarketKey.A_SHARE, symbol, Period.D1, "qfq", limit=limit)
    if not bars:
        return None
    rows = [bar.model_dump() if hasattr(bar, "model_dump") else asdict(bar) for bar in bars]
    frame = pd.DataFrame(rows)
    return frame[["time", "open", "high", "low", "close", "volume", "amount"]]


def equal_weight(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    close = pd.DataFrame(
        {symbol: frame.set_index("time")["close"].astype(float) for symbol, frame in frames.items()}
    ).sort_index()
    base = close.apply(lambda column: column.dropna().iloc[0] if column.notna().any() else None)
    proxy = close.div(base.replace(0, pd.NA)).mean(axis=1).ffill()
    volume = pd.DataFrame(
        {symbol: frame.set_index("time")["volume"].astype(float) for symbol, frame in frames.items()}
    ).sort_index().mean(axis=1).reindex(close.index).fillna(0.0)
    return pd.DataFrame(
        {
            "time": close.index,
            "open": proxy.to_numpy(),
            "high": proxy.to_numpy(),
            "low": proxy.to_numpy(),
            "close": proxy.to_numpy(),
            "volume": volume.to_numpy(),
            "amount": (volume * 0.0).to_numpy(),
        }
    )


def score_top(long: pd.DataFrame, day: str, top_n: int = 5) -> list[tuple[str, float]]:
    row = long.xs(pd.Timestamp(day), level="date")
    ranks = row[["vol_ratio", "close_pos", "mom5", "ma20_dev", "rsi6", "atr_pct"]].rank(pct=True)
    score = (
        0.35 * ranks["vol_ratio"]
        + 0.25 * ranks["close_pos"]
        + 0.20 * ranks["mom5"]
        + 0.10 * ranks["ma20_dev"]
        + 0.10 * ranks["rsi6"]
        - 0.05 * ranks["atr_pct"]
    )
    picked = score[row["eligible"].astype(bool)].sort_values(ascending=False).head(top_n)
    return [(symbol, round(float(value), 4)) for symbol, value in picked.items()]


def limit_distance(frame: pd.DataFrame, day: str, symbol: str) -> tuple[float, float, bool] | None:
    data = frame.copy()
    data["d"] = pd.to_datetime(data["time"]).dt.strftime("%Y-%m-%d")
    index = data.index[data["d"] == day]
    if len(index) == 0 or index[0] == 0:
        return None
    position = index[0]
    close = float(data.loc[position, "close"])
    high = float(data.loc[position, "high"])
    prev = float(data.loc[position - 1, "close"])
    pct = 0.20 if symbol.startswith(("300", "301")) else 0.10
    limit = round(prev * (1 + pct), 2)
    return close, limit, high >= limit - 1e-6


async def load_context() -> tuple[list[str], list[dict], list[str]]:
    async with SessionFactory() as session:
        account = await session.get(SimulationAccount, ACCOUNT_ID)
        universe = [str(item) for item in (account.execution or {}).get("symbols") or []]
        run = await session.get(BacktestRun, RUN_ID)
        trades = list(run.trades or []) if run is not None else []
        run_symbols = [str(item) for item in (run.symbols or [])] if run is not None else []
    return universe, trades, run_symbols


def main() -> None:
    code = CODE_PATH.read_text(encoding="utf-8")
    namespace = strategy_runtime.load(code)
    params = strategy_runtime.default_params(namespace.param_specs)
    print("默认参数:", json.dumps(params, ensure_ascii=False))
    diag.CODE = code

    universe, trades, run_symbols = asyncio.run(load_context())
    frames = {}
    for symbol in dict.fromkeys([*universe, *run_symbols]):
        frame = load_frame(symbol)
        if frame is not None and len(frame) >= 30:
            frames[symbol] = frame
    print("候选池:", len(frames), " 回测成交:", len(trades))

    proxy = equal_weight(frames)
    long_old = diag.analysis(frames, proxy, params, limit_buffer=OLD_RULE)["long"]
    long_new = diag.analysis(frames, proxy, params, limit_buffer=NEW_RULE)["long"]

    for day in ("2026-11-27", "2026-11-30"):
        old = score_top(long_old, day)
        new = score_top(long_new, day)
        row_old = long_old.xs(pd.Timestamp(day), level="date")
        row_new = long_new.xs(pd.Timestamp(day), level="date")
        print(
            f"\n{day}  过筛 旧={int(row_old['eligible'].sum())} 新={int(row_new['eligible'].sum())}"
        )
        print("  旧规则:", old)
        print("  新规则:", new)
        print("  被剔除:", sorted(set(s for s, _ in old) - set(s for s, _ in new)))

    # 审计历史成交：买入日收盘距涨停的距离
    rows = []
    for trade in trades:
        if str(trade.get("direction")) != "long":
            continue
        symbol = str(trade.get("symbol") or "")
        day = str(trade.get("open_time") or "")[:10]
        frame = frames.get(symbol)
        if frame is None or not day:
            continue
        info = limit_distance(frame, day, symbol)
        if info is None:
            continue
        close, limit, touched = info
        rows.append(
            {
                "symbol": symbol,
                "day": day,
                "distance_pct": (limit - close) / limit * 100,
                "touched": touched,
                "pnl": float(trade.get("pnl") or 0.0),
            }
        )
    audit = pd.DataFrame(rows)
    if audit.empty:
        print("\n没有可审计的成交")
        return
    total_pnl = float(audit["pnl"].sum())
    print(f"\n=== 历史成交审计（{len(audit)} 笔，合计盈亏 {total_pnl:,.0f}）===")
    for buffer in (0.001, 0.003, 0.005, 0.01):
        hit = audit[audit["distance_pct"] <= buffer * 100]
        print(
            f"买入日距涨停 <= {buffer:.1%}: {len(hit):3d} 笔 ({len(hit)/len(audit):5.1%})，"
            f"触及涨停 {int(hit['touched'].sum()):2d} 笔，盈亏 {hit['pnl'].sum():>10,.0f} "
            f"(占总盈亏 {hit['pnl'].sum()/total_pnl:6.1%})"
        )
    near = audit.sort_values("distance_pct").head(10)
    print("\n最贴近涨停的 10 笔买入:")
    for _, row in near.iterrows():
        print(
            f"  {row['day']}  {row['symbol']}  距涨停 {row['distance_pct']:.2f}%  "
            f"触及涨停={bool(row['touched'])}  盈亏 {row['pnl']:,.0f}"
        )


if __name__ == "__main__":
    main()
