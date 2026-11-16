"""每日三时点信号生成器：开仓 / 观望 / 加仓 / 平仓。

用法（仓库根目录，backend venv）：
    # 历史回放某一天（数据来自已缓存的 5 分钟面板）
    backend/.venv/Scripts/python.exe research/csi1000/intraday/signal_today.py --date 2026-11-06

    # 最近一个交易日
    backend/.venv/Scripts/python.exe research/csi1000/intraday/signal_today.py

    # 实时（交易时段运行，用 akshare 拉当日 5 分钟线；若失败回退到缓存）
    backend/.venv/Scripts/python.exe research/csi1000/intraday/signal_today.py --live

规则与回测完全一致（见 research/intraday/research/intraday_backtest.py）：
- 09:30 用开盘价、11:30 用上午收盘价、14:55 用 14:55 价，判断 mom10 / ma20 / day_chg；
- 平仓：level>0 且 (mom10<0 或 P<ma20) 且 T+1 可卖；开仓：level=0 且 mom10>1% 且当日上涨；
- 加仓：0<level<3 且 mom10>2.5% 且 P>开盘 且当日上涨；
- 其余观望。09:30 决策→开盘成交，11:30→13:00 开盘成交，14:55→收盘集合竞价成交。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
RESEARCH = BASE / "research" / "intraday_backtest.py"
LOG_FILE = BASE / "signals_live_log.csv"
PARAMS = {"entry_thr": 0.01, "add_thr": 0.025, "exit_thr": 0.0}

SLOT_LABELS = {"0930": "09:30 开盘集合竞价后", "1130": "11:30 上午收盘后", "1455": "14:55 收盘集合竞价前"}


def load_backtest_module():
    spec = importlib.util.spec_from_file_location("intraday_backtest", RESEARCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_points(code: str = "512100") -> pd.DataFrame:
    points = pd.read_csv(DATA / f"decision_points_{code}.csv", parse_dates=["date"])
    return points.sort_values("date").reset_index(drop=True)


def decide(level: int, buy_dates: list, today, slot: str, price: float, prev_close: float,
           close_10: float, closes_19: list[float], open_0930: float, params: dict) -> dict:
    """单个时点的动作决策（与回测状态机同规则）。"""
    entry_thr, add_thr, exit_thr = params["entry_thr"], params["add_thr"], params["exit_thr"]
    mom10 = price / close_10 - 1 if close_10 and close_10 == close_10 else float("nan")
    ma20 = (sum(closes_19) + price) / (len(closes_19) + 1) if closes_19 else float("nan")
    day_chg = price / prev_close - 1 if prev_close and prev_close == prev_close else float("nan")
    sellable = sum(1 for d in buy_dates if d < today)
    before = level
    action = "观望"
    reason = ""
    if level > 0 and (mom10 < exit_thr or price < ma20) and sellable > 0:
        level -= sellable
        buy_dates = buy_dates[sellable:]
        action = "平仓"
        reason = "动量转负" if mom10 < exit_thr else "跌破MA20"
    elif level > 0 and (mom10 < exit_thr or price < ma20) and sellable == 0:
        action = "观望"
        reason = "T+1限制，当日买入不可卖"
    elif level == 0 and mom10 > entry_thr and day_chg > 0:
        level = 1
        buy_dates = [*buy_dates, today]
        action = "开仓"
        reason = f"mom10={mom10:+.2%}>阈值且当日上涨"
    elif 0 < level < 3 and mom10 > add_thr and price > open_0930 and day_chg > 0:
        level += 1
        buy_dates = [*buy_dates, today]
        action = "加仓"
        reason = f"momentum={mom10:+.2%}强且强于开盘"
    return {
        "date": today,
        "slot": slot,
        "action": action,
        "level_before": before,
        "level_after": level,
        "price": round(price, 4),
        "mom10": round(mom10, 5) if mom10 == mom10 else None,
        "ma20": round(ma20, 4) if ma20 == ma20 else None,
        "day_chg": round(day_chg, 5) if day_chg == day_chg else None,
        "reason": reason,
        "buy_dates": buy_dates,
    }


def replay(day=None, code: str = "512100") -> tuple[pd.DataFrame, dict]:
    """历史回放：用已缓存面板重放状态机，输出指定日（默认最后一日）的三时点信号。"""
    module = load_backtest_module()
    points = load_points(code)
    log, _, state = module.run_signal_state(points, PARAMS)
    if day is None:
        day = points["date"].iloc[-1]
    else:
        day = pd.Timestamp(day)
    rows = log[log["date"] == day].copy()
    return rows, state


def fetch_live_points(code: str = "512100") -> pd.DataFrame | None:
    """用 akshare 拉当日 5 分钟线，合成今日三时点行；失败返回 None。"""
    try:
        import akshare as ak

        raw = ak.fund_etf_hist_min_em(symbol=code, period="5", adjust="")
    except Exception as exc:  # noqa: BLE001
        print(f"[live] akshare 拉取失败：{type(exc).__name__}: {exc}")
        return None
    if raw is None or raw.empty:
        return None
    raw = raw.rename(columns={"时间": "datetime", "开盘": "open", "收盘": "close"})
    raw["datetime"] = pd.to_datetime(raw["datetime"])
    raw["date"] = raw["datetime"].dt.normalize()
    today = raw["date"].max()
    day = raw[raw["date"] == today].sort_values("datetime")
    at = {row.datetime.strftime("%H:%M"): row for row in day.itertuples()}
    first = day.iloc[0]

    def price_of(hhmm: str, field: str = "close"):
        row = at.get(hhmm)
        return float(getattr(row, field)) if row is not None else float("nan")

    row = {
        "date": today,
        "open_0930": float(first.open),
        "price_1130": price_of("11:30"),
        "open_1300": price_of("13:05", "open"),
        "price_1455": price_of("14:55"),
        "close_1500": price_of("15:00"),
        "vol_5m_sum": float(day["成交量"].sum()) if "成交量" in day.columns else 0.0,
        "amount_5m_sum": float(day["成交额"].sum()) if "成交额" in day.columns else 0.0,
        "bars": int(len(day)),
    }
    return pd.DataFrame([row])


def signals_for_today(live: bool = False, code: str = "512100") -> list[dict]:
    module = load_backtest_module()
    history = load_points(code)
    if live:
        today_points = fetch_live_points(code)
        if today_points is None or today_points.empty:
            print("[live] 无法获取实时数据，回退到最近一个交易日的缓存信号")
            live = False
        else:
            today = today_points["date"].iloc[0]
            if today in set(history["date"]):
                history = history[history["date"] < today]
            _, _, state = module.run_signal_state(history, PARAMS)
            level, buy_dates = state["level"], state["buy_dates"]
            row = today_points.iloc[0]
            prev_close = history["close_1500"].iloc[-1]
            close_10 = history["close_1500"].iloc[-10] if len(history) >= 10 else float("nan")
            closes_19 = list(history["close_1500"].iloc[-19:])
            results = []
            for slot, price in (
                ("0930", row["open_0930"]),
                ("1130", row["price_1130"]),
                ("1455", row["price_1455"]),
            ):
                if price != price:  # NaN：尚未到该时点
                    results.append({"slot": slot, "action": "待定", "reason": "尚未到该时点/无数据"})
                    continue
                decision = decide(level, buy_dates, today, slot, float(price), prev_close, close_10,
                                  closes_19, float(row["open_0930"]), PARAMS)
                level = decision["level_after"]
                buy_dates = decision["buy_dates"]
                results.append(decision)
            return results
    # 回放模式
    log, _ = replay(day=None, code=code)
    return log.to_dict("records")


def format_report(rows: list[dict], code: str = "512100") -> str:
    if not rows:
        return "无信号"
    date = rows[0].get("date")
    lines = [f"=== 中证1000ETF（{code}）三时点信号 · {pd.Timestamp(date).date()} ==="]
    for row in rows:
        slot = row.get("slot")
        label = SLOT_LABELS.get(slot, slot)
        if row.get("action") == "待定":
            lines.append(f"{label}: 待定（{row.get('reason')}）")
            continue
        lines.append(
            f"{label}: {row['action']}  | 仓位 {row['level_before']}→{row['level_after']} 档 "
            f"| 价格 {row['price']} | mom10 {row['mom10']:+.2%} | 当日 {row['day_chg']:+.2%} | {row.get('reason', '')}"
        )
    return "\n".join(lines)


def append_log(rows: list[dict]) -> None:
    if not rows or LOG_FILE.exists() is False and all(r.get("action") == "待定" for r in rows):
        return
    frame = pd.DataFrame([{k: v for k, v in row.items() if k != "buy_dates"} for row in rows])
    frame["generated_at"] = datetime.now().isoformat(timespec="seconds")
    header = not LOG_FILE.exists()
    frame.to_csv(LOG_FILE, mode="a", header=header, index=False, encoding="utf-8-sig")


def main() -> None:
    parser = argparse.ArgumentParser(description="中证1000ETF 三时点信号")
    parser.add_argument("--date", default=None, help="回放日期 YYYY-MM-DD（默认最近一个交易日）")
    parser.add_argument("--live", action="store_true", help="实时模式：用 akshare 拉当日 5 分钟线")
    parser.add_argument("--code", default="512100")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()

    if args.date:
        rows, _ = replay(pd.Timestamp(args.date), args.code)
        rows = rows.to_dict("records")
        for row in rows:
            if row["action"] == "平仓":
                row["reason"] = "动量转负" if (row.get("mom10") or 0) < PARAMS["exit_thr"] else "跌破MA20"
            elif row["action"] == "开仓":
                row["reason"] = "mom10 高于阈值且当日上涨"
            elif row["action"] == "加仓":
                row["reason"] = "动量强且强于今日开盘"
            elif row["action"] == "观望" and row["level_before"] > 0 and row["sellable"] == 0:
                row["reason"] = "T+1限制，当日买入不可卖"
            else:
                row["reason"] = ""
    elif args.live:
        rows = signals_for_today(live=True, code=args.code)
    else:
        rows = signals_for_today(live=False, code=args.code)

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
    else:
        print(format_report(rows, args.code))
    append_log(rows)


if __name__ == "__main__":
    main()
