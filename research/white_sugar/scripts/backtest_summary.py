# -*- coding: utf-8 -*-
"""生成白糖多模型回测与信号汇总（Markdown），便于阅读/归档。

用法::

    python scripts/backtest_summary.py --date 2026-11-06
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sm.config import load_config, project_path  # noqa: E402

CFG = load_config()
NAME = CFG.get("name", "白糖")


def _pct(x: float | None, nd: int = 2) -> str:
    return "—" if x is None else f"{x * 100:.{nd}f}%"


def _num(x: float | None, nd: int = 2) -> str:
    return "—" if x is None else f"{x:.{nd}f}"


def main() -> int:
    ap = argparse.ArgumentParser(description="白糖回测/信号汇总")
    ap.add_argument("--date", default=None, help="信号日期（默认 latest.json 中日期）")
    ap.add_argument("--out", default=None, help="输出 Markdown 路径")
    args = ap.parse_args()

    bt_path = ROOT / "output" / "backtest" / "metrics.json"
    bt = json.loads(bt_path.read_text(encoding="utf-8"))
    latest_path = ROOT / "output" / "signals" / "latest.json"
    latest = json.loads(latest_path.read_text(encoding="utf-8")) if latest_path.exists() else {}
    signal_date = args.date or (latest.get("meta", {}).get("signal_date") if latest else None) or "—"

    lines = [
        f"# {NAME}多模型回测与信号汇总 — {signal_date}",
        "",
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}　|　"
        f"标的：{CFG.get('symbol')}（{CFG.get('exchange')}）　|　"
        f"1 手 = {CFG['contract']['multiplier']} 吨　|　"
        f"回测：T 日收盘信号 → T+1 开盘成交，1 手 / 5 万本金",
        "",
        "## 一、样本内 / 样本外指标（规则模型参数与综合权重只在 IS 选择）",
        "",
        "| 模型 | 类型 | IS 年化 | IS 回撤 | IS 夏普 | IS 交易 | OOS 年化 | OOS 回撤 | OOS 夏普 | OOS 交易 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, rec in bt["models"].items():
        p = rec["periods"]
        is_ = p.get("样本内", {})
        oos = p.get("样本外", {})
        lines.append(
            f"| {rec['display_name']} | {rec['family']} | {_pct(is_.get('ann'))} | {_pct(is_.get('mdd'))} | "
            f"{_num(is_.get('sharpe'))} | {is_.get('trades', '—')} | {_pct(oos.get('ann'))} | "
            f"{_pct(oos.get('mdd'))} | {_num(oos.get('sharpe'))} | {oos.get('trades', '—')} |"
        )

    train = CFG.get("evaluation", {})
    lines += [
        "",
        f"> IS：{train.get('start')} ~ {train.get('is_end')}；OOS：{train.get('oos_start')} ~ 最新。"
        "OOS 只报告、不参与选参。",
        "",
        "## 二、与豆粕版本的参数差异（同一套模型，不同参数）",
        "",
        "| 模型/模块 | 豆粕（M） | 白糖（SR） |",
        "| --- | --- | --- |",
        "| 趋势 | EMA 20/60，ADX≥20，吊灯 3.0 ATR，slope20，min_hold 0 | EMA 30/90，ADX≥18，吊灯 5.0 ATR，slope20，min_hold 3 |",
        "| 波段 | entry25/exit8，ATR2.5，max_hold20，MA60 | entry20/exit16，ATR3.0，max_hold20，MA120 |",
        "| 震荡 | BOLL20/1.5，RSI 40/60，ADX≤25，ATR2.5，max_hold5 | BOLL15/2.0，RSI 45/60，ADX≤30，ATR2.0，max_hold8 |",
        "| 综合信号 | 趋势/波段/震荡 加权（0.45/0.40/0.15） | IS 夏普筛选后仅震荡模型入综合（权重 1.0），阈值 0.20 |",
        "| 合约 | 1 手 10 吨，手续费率 1e-6/边，保证金 7% | 1 手 10 吨，手续费 3 元/手/边，保证金 9% |",
        "",
        "## 三、2026-11-06 四类信号",
        "",
    ]
    if latest:
        lines += ["| 模型 | 上期持仓 | 目标持仓 | 四类信号 | 得分 | 理由 |",
                  "| --- | --- | --- | --- | ---: | --- |"]
        for s in latest.get("signals", []):
            lines.append(
                f"| {s['display_name']} | {s['current_position_cn']} | {s['target_position_cn']} | "
                f"**{s['action_cn']}** | {s['score']:+.2f} | {s['reason']} |"
            )
        comp = latest.get("composite", {})
        lines += [
            "",
            f"**综合信号：目标仓位 {comp.get('target_position_cn', '—')}"
            f"（{comp.get('lots_cn', '—')}），动作：{comp.get('action_cn', '—')}；"
            f"加权得分 {comp.get('weighted_score', 0):+.2f}，行情状态：{comp.get('regime_label', '—')}。**",
        ]

    lines += [
        "",
        "## 四、方法与口径",
        "",
        "- 数据：郑商所白糖真实合约（SR2005 起）自建比率后复权主连，2019-06-03 ~ 最新；"
        "换月按持仓量选主力，异常收益 >8% 的交易日为 0 个。",
        "- 规则模型参数：IS（2019-09-02 ~ 2022-12-31）随机搜索 400 组/模型，"
        "要求 IS 交易次数 ≥10、最大回撤不超过 35%，按 IS 夏普选择；OOS 只报告。",
        "- 综合信号：IS 夏普为正的规则模型等权进入综合（本次仅震荡模型入选），"
        "阈值 0.10~0.50 在 IS 上搜索；OOS 只报告。",
        "- 机器学习：4 个模型沿用豆粕 v2 的标签/特征/超参数（标签按 ATR 归一化，量纲与品种无关），"
        "仅作独立观察信号，不进入综合投票。",
        "- 回测：T 日收盘（或 14:45 盘中）信号 → T+1 开盘成交；1 手固定手数；"
        "手续费 3 元/手/边 + 0.5 跳滑点；保证金 9%；不模拟盘中触价止损。",
        "",
        "> 风险提示：白糖趋势/波段模型在 IS 上夏普为负（已如实保留在观察信号中，未纳入综合）；"
        "2026 年行情与 2019-2022 差异较大，样本外结果不能保证未来有效。本报告仅供研究，不构成投资建议。",
    ]

    out = Path(args.out) if args.out else ROOT / "output" / "reports" / f"白糖多模型回测与信号汇总_{signal_date}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
