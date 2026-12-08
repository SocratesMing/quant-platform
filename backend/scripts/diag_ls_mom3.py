"""诊断 LS-MOM3 仿真账户（id=7）为何持续空仓（v2）。

v1 的教训：账户实盘链路里 000300 取数失败，市场基准实际用的是候选池等权代理
（source 里的 proxy:equal_weight），所以诊断必须按「代理基准」复现，否则日期会被
卡在 000300 本地最后一天（2026-11-17）。

三层证据：
A. 完整日线 + 代理基准：最近 12 个交易日逐日漏斗，看策略本身能不能选出票；
B. 仿真实际口径：09:25/15:00 竞价快照顶替当日 K 线后，各条件还过不过；
C. 若改用 T-1 收盘信号（signal_lag_bars=1）：今天开盘会买什么。
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd
import talib

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


from app.db.models import SimulationAccount, Strategy  # noqa: E402
from app.db.session import SessionFactory  # noqa: E402
from app.schemas.market import MarketKey, Period  # noqa: E402
from app.services.backtest.loader import _equal_weight_frame  # noqa: E402
from app.services.market.auction import auction_service  # noqa: E402
from app.services.market.store import get_store  # noqa: E402
from app.services.strategy.runtime import strategy_runtime  # noqa: E402

ACCOUNT_ID = 7
LIMIT = 800
BENCH = "000300"
CODE = ""


def load_frame(symbol: str) -> pd.DataFrame | None:
    bars = get_store().read(MarketKey.A_SHARE, symbol, Period.D1, "qfq", limit=LIMIT)
    if not bars:
        return None
    rows = [bar.model_dump() if hasattr(bar, "model_dump") else asdict(bar) for bar in bars]
    frame = pd.DataFrame(rows)
    keep = ["time", "open", "high", "low", "close", "volume", "amount"]
    return frame[[column for column in keep if column in frame.columns]]


def auction_row(snapshot) -> dict:
    return {
        "time": f"{snapshot.trade_date}T15:00",
        "open": snapshot.auction_price,
        "high": max(snapshot.pre_close_price, snapshot.auction_price),
        "low": min(snapshot.pre_close_price, snapshot.auction_price),
        "close": snapshot.auction_price,
        "volume": snapshot.auction_volume,
        "amount": snapshot.auction_amount,
    }


def analysis(
    frames: dict[str, pd.DataFrame],
    market: pd.DataFrame,
    params: dict,
    limit_buffer: float = 0.005,
) -> dict:
    ns = strategy_runtime.load(CODE, use_cache=True).globals
    prep, limit_pct, board_ok = ns["_prep"], ns["_limit_pct"], ns["_board_ok"]

    bench = prep(market)
    dates = bench.index
    bench_close = bench["close"].astype(float)
    bench_ma20 = pd.Series(
        talib.SMA(bench_close.to_numpy(dtype="float64"), timeperiod=20), index=dates
    )
    regime = bench_close > bench_ma20

    vol_min = float(params["vol_ratio_min"])
    pos_min = float(params["close_pos_min"])
    rsi_min, rsi_max = float(params["rsi_min"]), float(params["rsi_max"])
    mom_min, mom_max = float(params["mom5_min"]), float(params["mom5_max"])
    atr_min, atr_max = float(params["atr_min"]), float(params["atr_max"])
    min_amount = float(params["min_amount"])

    rows: dict[str, pd.DataFrame] = {}
    for symbol, raw in frames.items():
        if not board_ok(symbol) or raw is None or len(raw) < 30:
            continue
        data = prep(raw).reindex(dates)
        close = data["close"].astype(float).ffill()
        high = data["high"].astype(float).fillna(close)
        low = data["low"].astype(float).fillna(close)
        volume = data["volume"].astype(float).fillna(0.0)
        amount = data["amount"].astype(float).fillna(0.0)
        close_values = close.to_numpy(dtype="float64")
        high_values = high.to_numpy(dtype="float64")
        low_values = low.to_numpy(dtype="float64")
        vol_values = volume.to_numpy(dtype="float64")

        prev_close = close.shift(1)
        pct = limit_pct(symbol)
        limit_up = (prev_close * (1 + pct)).round(2)
        limit_down = (prev_close * (1 - pct)).round(2)
        limit_up_cut = (limit_up * (1 - limit_buffer)).round(2)
        limit_down_cut = (limit_down * (1 + limit_buffer)).round(2)
        not_limit = (close < limit_up_cut) & (close > limit_down_cut) & (high > low)

        vol_ma5 = pd.Series(talib.SMA(vol_values, timeperiod=5), index=dates).shift(1)
        conds = {
            "amount_ok": amount >= min_amount,
            "not_limit": not_limit,
            "trend_ok": (close > pd.Series(talib.SMA(close_values, 5), index=dates))
            & (pd.Series(talib.SMA(close_values, 5), index=dates)
               > pd.Series(talib.SMA(close_values, 10), index=dates))
            & (close > pd.Series(talib.SMA(close_values, 20), index=dates)),
            "macd_ok": pd.Series(talib.MACD(close_values, 12, 26, 9)[2], index=dates) > 0,
            "vol_ok": (volume / vol_ma5.replace(0, np.nan)) >= vol_min,
            "pos_ok": ((close - low) / (high - low).replace(0, np.nan)) >= pos_min,
            "rsi_lo": pd.Series(talib.RSI(close_values, 6), index=dates) >= rsi_min,
            "rsi_hi": pd.Series(talib.RSI(close_values, 6), index=dates) <= rsi_max,
            "mom_lo": (close / close.shift(5).replace(0, np.nan) - 1.0) >= mom_min,
            "mom_hi": (close / close.shift(5).replace(0, np.nan) - 1.0) <= mom_max,
            "atr_lo": (
                pd.Series(talib.ATR(high_values, low_values, close_values, 14), index=dates)
                / close.replace(0, np.nan)
            )
            >= atr_min,
            "atr_hi": (
                pd.Series(talib.ATR(high_values, low_values, close_values, 14), index=dates)
                / close.replace(0, np.nan)
            )
            <= atr_max,
        }
        frame = pd.DataFrame(conds).fillna(False)
        frame["eligible"] = frame.all(axis=1)
        frame["vol_ratio"] = volume / vol_ma5.replace(0, np.nan)
        frame["close_pos"] = (close - low) / (high - low).replace(0, np.nan)
        frame["rsi6"] = pd.Series(talib.RSI(close_values, 6), index=dates)
        frame["mom5"] = close / close.shift(5).replace(0, np.nan) - 1.0
        frame["ma20_dev"] = close / pd.Series(
            talib.SMA(close_values, 20), index=dates
        ).replace(0, np.nan) - 1.0
        frame["atr_pct"] = pd.Series(
            talib.ATR(high_values, low_values, close_values, 14), index=dates
        ) / close.replace(0, np.nan)
        frame["amount"] = amount
        rows[symbol] = frame

    long = pd.concat(rows.values(), keys=rows.keys(), names=["symbol", "date"])
    return {"long": long, "regime": regime, "ma20": bench_ma20, "close": bench_close}


CONDS = [
    "amount_ok",
    "not_limit",
    "trend_ok",
    "macd_ok",
    "vol_ok",
    "pos_ok",
    "rsi_lo",
    "rsi_hi",
    "mom_lo",
    "mom_hi",
    "atr_lo",
    "atr_hi",
]


def run_strategy(frames, market, params) -> dict[str, float]:
    weights, _ = strategy_runtime.generate_portfolio_weights(CODE, frames, market, params)
    last = weights.iloc[-1]
    return {s: round(float(v), 4) for s, v in last.items() if float(v) > 1e-12}


async def main() -> None:
    global CODE
    async with SessionFactory() as session:
        account = await session.get(SimulationAccount, ACCOUNT_ID)
        strategy = await session.get(Strategy, account.strategy_id)
        params = dict(account.params or {})
        CODE = account.code_snapshot or strategy.versions[-1].code
        account_name = account.name
        symbols = list(
            dict.fromkeys(str(item) for item in (account.execution or {}).get("symbols") or [])
        )
    params.pop("universe", None)
    print(json.dumps({"account": account_name, "symbols": len(symbols), "params": params}, ensure_ascii=False))

    frames = {}
    for symbol in symbols:
        frame = load_frame(symbol)
        if frame is not None and len(frame) >= 30:
            frames[symbol] = frame
    proxy = _equal_weight_frame(frames)
    bench = load_frame(BENCH)
    print(
        json.dumps(
            {
                "frames": len(frames),
                "proxy_days": int(proxy.shape[0]),
                "proxy_last": str(proxy["time"].iloc[-1]),
                "hs300_last": str(bench["time"].iloc[-1]) if bench is not None else None,
            },
            ensure_ascii=False,
        )
    )

    info = analysis(frames, proxy, params)
    long = info["long"]
    dates = sorted(long.index.get_level_values("date").unique())
    print("\n=== A. 完整日线口径（代理基准）：最近 12 个交易日 ===")
    for date in dates[-12:]:
        row = long.xs(pd.Timestamp(date), level="date")
        print(
            f"{pd.Timestamp(date).date()}  宇宙={len(row):3d}  过筛={int(row['eligible'].sum()):2d}  "
            f"risk_on={bool(info['regime'].loc[date])}  最紧条件="
            + json.dumps(
                sorted(
                    {name: int(row[name].sum()) for name in CONDS}.items(),
                    key=lambda item: item[1],
                )[:4],
                ensure_ascii=False,
            )
        )

    print("\n=== B. 最近 3 个交易日逐条件通过数 ===")
    for date in dates[-3:]:
        row = long.xs(pd.Timestamp(date), level="date")
        print(f"{pd.Timestamp(date).date()}  " + json.dumps({c: int(row[c].sum()) for c in CONDS + ['eligible']}, ensure_ascii=False))

    print("\n=== C. 市场状态 ===")
    for date in dates[-12:]:
        hs = ""
        if bench is not None:
            bench_dates = pd.to_datetime(bench["time"]).dt.normalize()
            if pd.Timestamp(date) in set(bench_dates.tail(30)):
                sub = bench[bench_dates <= pd.Timestamp(date)]
                if len(sub) >= 20:
                    closes = sub["close"].astype(float)
                    ma20 = closes.tail(20).mean()
                    hs = f"  hs300={closes.iloc[-1]:.2f}/ma20={ma20:.2f} risk_on={bool(closes.iloc[-1] > ma20)}"
        print(
            f"{pd.Timestamp(date).date()}  proxy_close={info['close'].loc[date]:.4f} "
            f"ma20={info['ma20'].loc[date]:.4f} risk_on={bool(info['regime'].loc[date])}{hs}"
        )

    # ---------- C2. 完整日线口径下，最近 6 个交易日「本应买什么」 ----------
    print("\n=== C2. 完整日线口径下的当日选股（前 5）===")
    for date in dates[-6:]:
        cutoff = pd.Timestamp(date)
        sub_frames = {}
        for symbol, frame in frames.items():
            frame_dates = pd.to_datetime(frame["time"]).dt.normalize()
            part = frame[frame_dates <= cutoff]
            if len(part) >= 30:
                sub_frames[symbol] = part
        sub_proxy = _equal_weight_frame(sub_frames)
        picks = run_strategy(sub_frames, sub_proxy, params)
        risk_on = bool(info["regime"].loc[cutoff])
        ordered = sorted(picks.items(), key=lambda item: -item[1])[:5]
        print(
            f"{cutoff.date()}  risk_on={risk_on}  目标={ordered if ordered else '空仓'}"
            + ("" if risk_on or not ordered else "（市场闸门关闭，实际不会开仓）")
        )

    if "picks" in sys.argv:
        return

    # ---------- D. 仿真实际口径 ----------
    print("\n=== D. 仿真实际口径：集合竞价 bar 顶替当日 ===")
    try:
        snapshots = auction_service.fetch_sync(symbols, stage="final")
    except Exception as exc:  # noqa: BLE001
        print("竞价快照获取失败：", type(exc).__name__, exc)
        return
    sample = next(iter(snapshots.values()))
    trade_date = pd.Timestamp(sample.trade_date)
    print(
        json.dumps(
            {
                "returned": len(snapshots),
                "trade_date": sample.trade_date,
                "signal_time": sample.signal_time,
                "sample": {
                    "symbol": sample.symbol,
                    "auction_price": sample.auction_price,
                    "auction_volume": sample.auction_volume,
                    "auction_amount": sample.auction_amount,
                    "implied_shares": round(sample.auction_amount / sample.auction_price, 1),
                    "amount_over_price_div_volume": round(
                        sample.auction_amount / sample.auction_price / max(sample.auction_volume, 1), 2
                    ),
                },
            },
            ensure_ascii=False,
        )
    )

    live_frames, units = {}, []
    for symbol, snapshot in snapshots.items():
        frame = frames.get(symbol)
        if frame is None:
            continue
        frame_dates = pd.to_datetime(frame["time"]).dt.normalize()
        trimmed = frame[frame_dates < trade_date]
        if trimmed.empty:
            continue
        live_frames[symbol] = pd.concat([trimmed, pd.DataFrame([auction_row(snapshot)])], ignore_index=True)
        same = frame[frame_dates == trade_date]
        if not same.empty:
            units.append(
                (
                    float(snapshot.auction_volume),
                    float(same["volume"].iloc[-1]),
                    float(snapshot.auction_amount),
                    float(same["amount"].iloc[-1]),
                )
            )
    if units:
        vols = np.array([item[0] / max(item[1], 1) for item in units])
        amts = np.array([item[2] / max(item[3], 1) for item in units])
        print(
            f"竞价量/全天量 中位 {float(np.median(vols)):.5%}；竞价额/全天额 中位 {float(np.median(amts)):.3%}；竞价额中位 {float(np.median([u[2] for u in units])):,.0f} 元"
        )

    live_proxy = proxy[pd.to_datetime(proxy["time"]).dt.normalize() < trade_date]
    last_close = float(live_proxy["close"].iloc[-1])
    live_proxy = pd.concat(
        [
            live_proxy,
            pd.DataFrame(
                [
                    {
                        "time": f"{sample.trade_date}T15:00",
                        "open": last_close,
                        "high": last_close,
                        "low": last_close,
                        "close": last_close,
                        "volume": float(live_proxy["volume"].iloc[-1]),
                        "amount": float(live_proxy["amount"].iloc[-1]),
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    print("仿真口径最后一根 K 线:", trade_date.date(), "目标:", run_strategy(live_frames, live_proxy, params) or "空仓")
    live_long = analysis(live_frames, live_proxy, params)["long"]
    live_day = live_long.xs(sorted(live_long.index.get_level_values("date").unique())[-1], level="date")
    print(
        "竞价口径通过数："
        + json.dumps({c: int(live_day[c].sum()) for c in CONDS + ["eligible"]}, ensure_ascii=False)
    )
    print(
        "竞价口径指标中位：vol_ratio={:.5f}（阈值 {}） amount={:,.0f}（阈值 {:,.0f}） close_pos={:.2f} mom5={:.2%}".format(
            float(live_day["vol_ratio"].median()),
            params["vol_ratio_min"],
            float(live_day["amount"].median()),
            params["min_amount"],
            float(live_day["close_pos"].median()),
            float(live_day["mom5"].median()),
        )
    )

    # ---------- E. lag=1 ----------
    print("\n=== E. 若用 T-1 收盘信号（signal_lag_bars=1，模拟「今天开盘买昨天尾盘选出的票」）===")
    prev_frames = {}
    for symbol, frame in frames.items():
        frame_dates = pd.to_datetime(frame["time"]).dt.normalize()
        prev = frame[frame_dates < trade_date]
        if len(prev) >= 30:
            prev_frames[symbol] = prev
    prev_proxy = _equal_weight_frame(prev_frames)
    weights, _ = strategy_runtime.generate_portfolio_weights(
        CODE, prev_frames, prev_proxy, {**params, "signal_lag_bars": 1}
    )
    for offset in range(1, 6):
        row = weights.iloc[-offset]
        picks = {s: round(float(v), 4) for s, v in row.items() if float(v) > 1e-12}
        print(f"信号日 {weights.index[-offset].date()} 目标: {picks or '空仓'}")


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
