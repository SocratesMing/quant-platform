"""生猪（LH）每日交易信号 + 中文日报。"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lh import indicators as ind  # noqa: E402
from lh.continuous import load_continuous  # noqa: E402
from lh.strategy import Params, generate_signals  # noqa: E402

ACTION_CN = {
    "open_long": "开多",
    "open_short": "开空",
    "close": "平仓",
    "hold_long": "持有不动（多头）",
    "hold_short": "持有不动（空头）",
    "flat": "空仓",
}
POS_CN = {1: "多头", -1: "空头", 0: "空仓"}


def action_from(prev: int, target: int) -> str:
    if target == prev:
        return "flat" if target == 0 else ("hold_long" if target > 0 else "hold_short")
    if target == 0:
        return "close"
    return "open_long" if target > 0 else "open_short"


def build_snapshot(df: pd.DataFrame, idx: int, params: Params):
    targets, sub_targets, scores = generate_signals(df, params)
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    adx14, pdi, mdi = ind.adx(high, low, close, 14)
    atr14 = ind.atr(high, low, close, 14)
    er20 = ind.er(close, 20)
    prev_target = int(targets[idx - 1]) if idx > 0 else 0
    target = int(targets[idx])
    action = action_from(prev_target, target)
    regime = "趋势" if adx14[idx] >= params.adx_trend and er20[idx] >= params.er_trend else "震荡"
    return {
        "date": str(df["date"].iloc[idx]),
        "main_contract": str(df.get("main_contract", pd.Series([""] * len(df))).iloc[idx]),
        "price": round(float(close[idx]), 2),
        "open": round(float(df["open"].iloc[idx]), 2),
        "high": round(float(high[idx]), 2),
        "low": round(float(low[idx]), 2),
        "volume": float(df["volume"].iloc[idx]),
        "hold": float(df["hold"].iloc[idx]) if "hold" in df else None,
        "target": target,
        "prev_target": prev_target,
        "action": action,
        "action_cn": ACTION_CN[action],
        "regime": regime,
        "adx": round(float(adx14[idx]), 2),
        "pdi": round(float(pdi[idx]), 2),
        "mdi": round(float(mdi[idx]), 2),
        "er20": round(float(er20[idx]), 3),
        "atr": round(float(atr14[idx]), 2),
        "atr_pct": round(float(atr14[idx] / close[idx] * 100), 2),
        "sub_targets": {k: int(v[idx]) for k, v in sub_targets.items()},
        "sub_scores": {k: round(float(v[idx]), 3) for k, v in scores.items()},
        "target_series": targets,
        "params": {
            "enter_threshold": params.enter_threshold,
            "min_agree": params.min_agree,
            "adx_trend": params.adx_trend,
            "trend_filter_n": params.trend_filter_n,
        },
    }


def render_markdown(snap: dict, df: pd.DataFrame, idx: int, history: int = 10) -> str:
    lines = [
        f"# 生猪（LH）多模型信号日报 · {snap['date']}",
        "",
        f"- 主力合约：**{snap['main_contract']}**",
        f"- 收盘价：**{snap['price']:,.0f} 元/吨**",
        f"- 目标仓位：**{POS_CN[snap['target']]}（{snap['target']:+d}）**",
        f"- 今日信号：**{snap['action_cn']}**（上一目标 {POS_CN[snap['prev_target']]} → 目标 {POS_CN[snap['target']]}）",
        f"- 行情状态：**{snap['regime']}**（ADX14 {snap['adx']:.1f} / ER20 {snap['er20']:.2f}）",
        f"- ATR14：{snap['atr']:,.1f}（{snap['atr_pct']:.2f}%）",
        "",
        "## 子模型",
        "",
        "| 模型 | 目标 | 得分 |",
        "| --- | --- | ---: |",
    ]
    names = {"trend": "趋势", "swing": "波段", "momentum": "动量", "oscillation": "震荡"}
    for key, label in names.items():
        if key in snap["sub_targets"]:
            lines.append(
                f"| {label} | {POS_CN[snap['sub_targets'][key]]} | {snap['sub_scores'][key]:+.3f} |"
            )
    lines += ["", "## 最近信号", "", "| 日期 | 收盘 | 目标 | 动作 |", "| --- | ---: | --- | --- |"]
    targets = snap["target_series"]
    start = max(0, idx - history + 1)
    for i in range(start, idx + 1):
        prev = int(targets[i - 1]) if i > 0 else 0
        act = ACTION_CN[action_from(prev, int(targets[i]))]
        lines.append(
            f"| {df['date'].iloc[i]} | {float(df['close'].iloc[i]):,.0f} | "
            f"{POS_CN[int(targets[i])]} | {act} |"
        )
    lines += [
        "",
        "> 信号基于日线收盘数据，T 日收盘后生成、T+1 开盘执行；期货有杠杆，本报告仅供研究，不构成投资建议。",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=None, help="历史日期 YYYY-MM-DD；默认最新")
    parser.add_argument("--no-report", action="store_true")
    args = parser.parse_args()

    df = load_continuous(ROOT / "data" / "raw" / "LH_continuous.csv")
    if df.empty:
        raise SystemExit("连续合约为空，请先运行 scripts/build_continuous.py")
    if args.date:
        matched = df.index[df["date"] == args.date].tolist()
        if not matched:
            raise SystemExit(f"没有 {args.date} 的数据")
        idx = matched[0]
    else:
        idx = len(df) - 1

    snap = build_snapshot(df, idx, Params())
    targets = snap.pop("target_series")

    out = ROOT / "output" / "signals"
    out.mkdir(parents=True, exist_ok=True)
    payload = dict(snap)
    payload["generated_at"] = datetime.now().isoformat(timespec="seconds")
    (out / "latest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    hist_path = out / "history.csv"
    row = {
        "date": snap["date"],
        "main_contract": snap["main_contract"],
        "price": snap["price"],
        "target": snap["target"],
        "prev_target": snap["prev_target"],
        "action": snap["action"],
        "action_cn": snap["action_cn"],
        "regime": snap["regime"],
        "adx": snap["adx"],
        "er20": snap["er20"],
        "atr_pct": snap["atr_pct"],
    }
    hist = pd.read_csv(hist_path) if hist_path.exists() else pd.DataFrame()
    hist = pd.concat([hist, pd.DataFrame([row])], ignore_index=True)
    hist.drop_duplicates(subset=["date"], keep="last").to_csv(hist_path, index=False, encoding="utf-8")

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if not args.no_report:
        reports = ROOT / "output" / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        md = render_markdown({**snap, "target_series": targets}, df, idx)
        path = reports / f"生猪多模型信号日报_{snap['date']}.md"
        path.write_text(md, encoding="utf-8")
        print(f"\n日报：{path}")


if __name__ == "__main__":
    main()
