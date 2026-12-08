# -*- coding: utf-8 -*-
"""生猪反转趋势策略：每日信号 + 中文日报 + 图表。

用法::

    python scripts/run_reversal_daily.py                 # 最新交易日
    python scripts/run_reversal_daily.py --date 2026-11-25
    python scripts/run_reversal_daily.py --no-chart
"""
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

from lh.continuous import load_continuous  # noqa: E402
from lh.receipts import load_receipts  # noqa: E402
from lh.reversal import ReversalParams, generate_reversal_signals, latest_snapshot  # noqa: E402

ACTION_CN = {
    "open_long": "开多",
    "open_short": "开空",
    "close": "平仓",
    "hold_long": "持有不动（多头）",
    "hold_short": "持有不动（空头）",
    "flat": "空仓",
}
POS_CN = {1: "多头", -1: "空头", 0: "空仓"}
COMP_CN = {"ema": "EMA", "macd": "MACD", "dmi": "DMI", "don": "唐奇安", "slope": "斜率"}


def load_params(path: Path) -> tuple[ReversalParams, dict]:
    if path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
        raw = payload.get("best_params") or {}
        params = ReversalParams(**{k: v for k, v in raw.items() if k in ReversalParams().__dict__})
        return params, payload
    return ReversalParams(), {}


def build_chart(df: pd.DataFrame, signals: pd.DataFrame, idx: int, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.family"] = ["Microsoft YaHei"]
    plt.rcParams["axes.unicode_minus"] = False
    start = max(0, idx - 250)
    view = slice(start, idx + 1)
    dates = pd.to_datetime(df["date"].iloc[view])
    fig, axes = plt.subplots(3, 1, figsize=(13, 9), sharex=True,
                             gridspec_kw={"height_ratios": [3, 1.4, 1.3]})
    ax = axes[0]
    ax.plot(dates, df["close"].iloc[view], color="#1f3b73", lw=1.4, label="收盘价")
    ax.plot(dates, signals["ema_fast"].iloc[view], color="#e8743b", lw=1.0, label="EMA快")
    ax.plot(dates, signals["ema_slow"].iloc[view], color="#19a974", lw=1.0, label="EMA慢")
    tgt = signals["target"].iloc[view].to_numpy()
    chg = np.diff(tgt, prepend=tgt[0] if len(tgt) else 0)
    for i, c in enumerate(chg):
        if c > 0:
            ax.scatter(dates.iloc[i], df["close"].iloc[start + i], marker="^", s=55, color="#19a974", zorder=5)
        elif c < 0:
            ax.scatter(dates.iloc[i], df["close"].iloc[start + i], marker="v", s=55, color="#d64545", zorder=5)
    ax.set_title("生猪（LH）反转趋势策略：价格 / EMA / 信号", fontsize=13)
    ax.legend(loc="upper left", fontsize=9)
    ax.grid(alpha=0.25)

    ax2 = axes[1]
    ax2.plot(dates, signals["score"].iloc[view], color="#2f6fed", lw=1.2, label="综合分数")
    ax2.plot(dates, signals["base_score"].iloc[view], color="#9ca3af", lw=0.9, label="技术分数")
    ax2.axhline(0.35, color="#19a974", ls="--", lw=0.8)
    ax2.axhline(-0.35, color="#d64545", ls="--", lw=0.8)
    ax2.axhline(0, color="#666", lw=0.6)
    ax2.set_ylim(-1.05, 1.05)
    ax2.legend(loc="upper left", fontsize=9)
    ax2.grid(alpha=0.25)

    ax3 = axes[2]
    ax3.plot(dates, signals["receipt"].iloc[view], color="#7b4b9a", lw=1.3, label="注册仓单")
    ax3.set_ylabel("仓单")
    ax3b = ax3.twinx()
    ax3b.plot(dates, signals["receipt_score"].iloc[view], color="#e8743b", lw=1.0, ls="--", label="仓单分数")
    ax3b.set_ylim(-1.05, 1.05)
    ax3.grid(alpha=0.25)
    lines = ax3.get_lines() + ax3b.get_lines()
    ax3.legend(lines, [l.get_label() for l in lines], loc="upper left", fontsize=9)

    fig.autofmt_xdate()
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150, facecolor="white")
    plt.close(fig)


def render_markdown(snap: dict, df: pd.DataFrame, signals: pd.DataFrame, idx: int,
                    backtest: dict | None, history: int = 10) -> str:
    p = snap["params"]
    lines = [
        f"# 生猪（LH）反转趋势策略日报 · {snap['date']}",
        "",
        f"> 数据截止：{snap['date']} 收盘　|　生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}　|　"
        "T 日收盘信号 → T+1 开盘执行",
        "",
        "## 一、今日信号（每日必出）",
        "",
        f"- **今日信号：{ACTION_CN[snap['action']]}**",
        f"- 目标仓位：**{POS_CN[snap['target']]}（{snap['target']:+d}）**；上一目标：{POS_CN[snap['prev_target']]}",
        f"- 收盘价：**{snap['close']:,.0f} 元/吨**",
        f"- 综合方向分数：{snap['score']:+.3f}（技术 {snap['base_score']:+.3f} / 仓单 {snap['receipt_score']:+.3f}）",
        f"- 同向指标：多 {snap['long_agree']} 个 / 空 {snap['short_agree']} 个（共 5 个）",
        f"- ADX14：{snap['adx']:.1f}（+DI {snap['pdi']:.1f} / -DI {snap['mdi']:.1f}）　ATR%：{snap['atr_pct']:.2f}%",
        "",
        "## 二、指标分解",
        "",
        "| 指标 | 方向分数 | 说明 |",
        "| --- | ---: | --- |",
    ]
    notes = {
        "ema": "EMA 快慢线差 / ATR",
        "macd": "MACD 柱 / ATR",
        "dmi": "(+DI − -DI) / 30",
        "don": "唐奇安通道位置（前 20 日高低点）",
        "slope": "20 日回归斜率 / 波动单位",
    }
    for key, cn in COMP_CN.items():
        lines.append(f"| {cn} | {snap['components'][key]:+.3f} | {notes[key]} |")
    lines += ["", "## 三、仓单状态", ""]
    if snap["receipt_available"]:
        lines += [
            f"- 注册仓单：**{snap['receipt']:,.0f}** 手",
            f"- 历史分位：**{snap['receipt_pct']:.0%}**；20 日变化：{snap['receipt_chg_20']:+.0f}",
            f"- 仓单分数：{snap['receipt_score']:+.3f}（>0 偏多 / <0 偏空；权重 {p['receipt_weight']:.2f}）",
        ]
    else:
        lines.append("- 当前无可用仓单数据（或数据不足），仓单分数按 0 处理，仅用技术指标。")

    lines += ["", "## 四、最近 10 个交易日信号", "",
              "| 日期 | 收盘 | 目标 | 动作 | 综合分数 |", "| --- | ---: | --- | --- | ---: |"]
    start = max(0, idx - history + 1)
    targets = signals["target"].to_numpy()
    for i in range(start, idx + 1):
        prev = int(targets[i - 1]) if i > 0 else 0
        cur = int(targets[i])
        if cur == prev:
            act = "空仓" if cur == 0 else ("持有不动（多头）" if cur > 0 else "持有不动（空头）")
        elif cur == 0:
            act = "平仓"
        else:
            act = "开多" if cur > 0 else "开空"
        lines.append(
            f"| {df['date'].iloc[i]} | {float(df['close'].iloc[i]):,.0f} | {POS_CN[cur]} | {act} | "
            f"{float(signals['score'].iloc[i]):+.3f} |"
        )

    if backtest:
        is_m = backtest.get("is", {})
        oos_m = backtest.get("oos", {})
        lines += [
            "",
            "## 五、当前参数与回测参考",
            "",
            f"- 参数：EMA {p['ema_fast']}/{p['ema_slow']}，入场阈值 {p['entry_threshold']:.2f}，"
            f"离场阈值 {p['exit_threshold']:.2f}，同向指标 ≥{p['min_agree']}，确认 {p['confirm_days']} 日，"
            f"ATR 止损 {p['atr_stop']:.1f} 倍，仓单权重 {p['receipt_weight']:.2f}",
            f"- IS（{backtest.get('protocol', {}).get('is', ['—', '—'])[0]} ~ "
            f"{backtest.get('protocol', {}).get('is', ['—', '—'])[1]}）："
            f"收益 {is_m.get('total_return', 0):.2%} / 回撤 {is_m.get('max_drawdown', 0):.2%} / "
            f"Sharpe {is_m.get('sharpe', 0):.2f} / {is_m.get('trades', 0)} 笔",
            f"- OOS（{backtest.get('protocol', {}).get('oos', ['—', '—'])[0]} ~ "
            f"{backtest.get('protocol', {}).get('oos', ['—', '—'])[1]}）："
            f"收益 {oos_m.get('total_return', 0):.2%} / 回撤 {oos_m.get('max_drawdown', 0):.2%} / "
            f"Sharpe {oos_m.get('sharpe', 0):.2f} / {oos_m.get('trades', 0)} 笔",
            "- 以上为 1 手 / 25 万本金的回测参考，实盘需按账户与保证金调整手数。",
        ]
    lines += [
        "",
        "> 本报告为研究信号，不构成投资建议；期货有杠杆，请控制仓位与风险。",
    ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="生猪反转趋势策略每日信号")
    ap.add_argument("--date", default=None, help="指定历史交易日 YYYY-MM-DD，默认最新")
    ap.add_argument("--params", default="output/optimization/best_params.json")
    ap.add_argument("--no-chart", action="store_true")
    args = ap.parse_args()

    df = load_continuous(ROOT / "data" / "raw" / "LH_continuous.csv")
    if df.empty:
        raise SystemExit("连续合约为空，请先运行 scripts/build_continuous.py")
    receipts = load_receipts(ROOT / "data" / "raw" / "lh_receipts.csv")
    params, bt_payload = load_params(ROOT / args.params)

    if args.date:
        matched = df.index[df["date"].astype(str) == args.date].tolist()
        if not matched:
            raise SystemExit(f"没有 {args.date} 的数据")
        idx = int(matched[0])
    else:
        idx = len(df) - 1

    snap_full = latest_snapshot(df, receipts, params, idx)
    signals = snap_full.pop("signals")
    payload = dict(snap_full)
    payload["generated_at"] = datetime.now().isoformat(timespec="seconds")
    payload["params"] = params.to_dict()

    out = ROOT / "output" / "signals"
    out.mkdir(parents=True, exist_ok=True)
    (out / "latest_reversal.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                                              encoding="utf-8")
    hist_path = out / "history_reversal.csv"
    row = {
        "date": payload["date"],
        "close": payload["close"],
        "target": payload["target"],
        "prev_target": payload["prev_target"],
        "action": payload["action"],
        "action_cn": ACTION_CN[payload["action"]],
        "score": payload["score"],
        "base_score": payload["base_score"],
        "receipt_score": payload["receipt_score"],
        "adx": payload["adx"],
        "atr_pct": payload["atr_pct"],
    }
    hist = pd.read_csv(hist_path) if hist_path.exists() else pd.DataFrame()
    hist = pd.concat([hist, pd.DataFrame([row])], ignore_index=True)
    hist.drop_duplicates(subset=["date"], keep="last").to_csv(hist_path, index=False, encoding="utf-8")

    reports = ROOT / "output" / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    md = render_markdown(payload, df, signals, idx, bt_payload or None)
    md_path = reports / f"生猪反转策略日报_{payload['date']}.md"
    md_path.write_text(md, encoding="utf-8")

    chart_path = None
    if not args.no_chart:
        chart = ROOT / "output" / "figures" / f"lh_reversal_{payload['date']}.png"
        build_chart(df, signals, idx, chart)
        chart_path = chart

    print(json.dumps({k: payload[k] for k in
                      ("date", "close", "target", "prev_target", "action", "score",
                       "receipt", "receipt_pct", "adx")}, ensure_ascii=False, indent=2))
    print(f"信号：{out / 'latest_reversal.json'}")
    print(f"日报：{md_path}")
    if chart_path:
        print(f"图表：{chart_path}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
