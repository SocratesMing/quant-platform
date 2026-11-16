"""绘制中证1000动量择时策略五年回测图（PNG，无 matplotlib 依赖）。

用 DSH 运行时 Python（自带 Pillow）执行：
    C:/Users/sutut/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/python/python.exe research/csi1000/chart.py

输入：research/csi1000/results/equity_curve.csv、metrics.json、yearly_returns.csv
输出：research/csi1000/results/equity_curve.png
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
SCALE = 2
W, H = 1600, 1080

FONT_PATHS = ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"]
FONT_BOLD_PATHS = ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc"]


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for path in FONT_BOLD_PATHS if bold else FONT_PATHS:
        if Path(path).exists():
            return ImageFont.truetype(path, size * SCALE)
    raise SystemExit("未找到中文字体")


COLORS = {
    "bg": "#ffffff",
    "grid": "#e8ecf1",
    "axis": "#5b6470",
    "text": "#1f2933",
    "muted": "#7b8794",
    "strategy": "#1a73e8",
    "benchmark": "#9aa5b1",
    "drawdown": "#e5484d",
    "position": "#2f9e6e",
    "index": "#c9d3dd",
    "blue_fill": "#e8f0fe",
}


def main() -> None:
    metrics = json.loads((RESULTS / "metrics.json").read_text(encoding="utf-8"))
    curve = pd.read_csv(RESULTS / "equity_curve.csv", parse_dates=["date"])
    yearly = pd.read_csv(RESULTS / "yearly_returns.csv")
    m = metrics["metrics"]

    curve = curve.reset_index(drop=True)
    eq = (curve["equity"] / curve["equity"].iloc[0]).to_numpy()
    bm = curve["benchmark"].to_numpy()
    dd = curve["drawdown"].to_numpy()
    pos = curve["position"].to_numpy()
    dates = curve["date"]
    n = len(curve)

    img = Image.new("RGB", (W * SCALE, H * SCALE), COLORS["bg"])
    draw = ImageDraw.Draw(img)

    def S(value: float) -> int:
        return int(round(value * SCALE))

    def line(xy, color, width=2, **kwargs):
        draw.line([(S(x), S(y)) for x, y in xy], fill=color, width=int(width * SCALE), **kwargs)

    def text(x, y, value, size=15, color=None, bold=False, anchor="la"):
        draw.text((S(x), S(y)), value, font=font(size, bold), fill=color or COLORS["text"], anchor=anchor)

    def rect(x0, y0, x1, y1, **kwargs):
        draw.rectangle([S(x0), S(y0), S(x1), S(y1)], **kwargs)

    # ---------------------------------------------------------------- 标题
    text(70, 36, "中证1000 十日动量择时 · C1000-MOM10", 28, COLORS["text"], bold=True)
    text(
        72,
        78,
        f"标的 512100 中证1000ETF  |  {metrics['period']}  |  {metrics['bars']} 根日线  |  "
        "信号 t 日收盘生成、t+1 开盘成交、空仓持有现金",
        14,
        COLORS["muted"],
    )

    # ---------------------------------------------------------------- 面板一：净值
    left, right = 84, 1250
    top1, bottom1 = 130, 500
    all_values = list(eq) + list(bm)
    vmin, vmax = min(all_values) * 0.985, max(all_values) * 1.015

    def x_at(i: int) -> float:
        return left + (right - left) * i / max(1, n - 1)

    def y1_at(value: float) -> float:
        return bottom1 - (value - vmin) / (vmax - vmin) * (bottom1 - top1)

    # 持仓区间浅蓝底
    start = None
    for i in range(n + 1):
        inside = i < n and pos[i] > 0.5
        if inside and start is None:
            start = i
        elif not inside and start is not None:
            rect(x_at(start), top1, x_at(i - 1), bottom1, fill=COLORS["blue_fill"])
            start = None

    for frac in (1.0, 1.1, 1.2, 1.3, 1.4, 1.5):
        if vmin <= frac <= vmax:
            y = y1_at(frac)
            line([(left, y), (right, y)], COLORS["grid"], 1)
            text(left - 12, y, f"{frac:.1f}", 12, COLORS["muted"], anchor="rm")

    line([(x_at(i), y1_at(v)) for i, v in enumerate(bm)], COLORS["benchmark"], 2)
    line([(x_at(i), y1_at(v)) for i, v in enumerate(eq)], COLORS["strategy"], 3)

    text(left, top1 - 26, "净值（初始 = 1.0）", 15, COLORS["text"], bold=True)
    # 图例
    lx = right - 330
    line([(lx, top1 - 20), (lx + 28, top1 - 20)], COLORS["strategy"], 3)
    text(lx + 36, top1 - 28, "策略", 13, COLORS["text"])
    line([(lx + 100, top1 - 20), (lx + 128, top1 - 20)], COLORS["benchmark"], 2)
    text(lx + 136, top1 - 28, "买入持有", 13, COLORS["muted"])
    text(lx + 230, top1 - 28, "浅蓝=持仓", 13, COLORS["muted"])

    # ---------------------------------------------------------------- 面板二：回撤
    top2, bottom2 = 550, 660
    dd_min = min(-0.02, float(dd.min()) * 1.1)
    y2 = lambda v: top2 + (0 - v) / (0 - dd_min) * (bottom2 - top2)  # noqa: E731
    line([(left, y2(0)), (right, y2(0))], COLORS["axis"], 1)
    for frac in (-0.1, -0.2, -0.3, -0.4):
        if frac >= dd_min:
            y = y2(frac)
            line([(left, y), (right, y)], COLORS["grid"], 1)
            text(left - 12, y, f"{frac:.0%}", 12, COLORS["muted"], anchor="rm")
    poly = [(x_at(i), y2(0)) for i in range(n)] + [(x_at(i), y2(dd[i])) for i in range(n - 1, -1, -1)]
    draw.polygon([(S(x), S(y)) for x, y in poly], fill="#fde8e8")
    line([(x_at(i), y2(dd[i])) for i in range(n)], COLORS["drawdown"], 2)
    text(left, top2 - 44, f"回撤（最大 {m['max_drawdown']:.1%}）", 15, COLORS["text"], bold=True)

    # ---------------------------------------------------------------- 面板三：仓位
    top3, bottom3 = 700, 790
    y3 = lambda v: bottom3 - v * (bottom3 - top3)  # noqa: E731
    line([(left, bottom3), (right, bottom3)], COLORS["axis"], 1)
    line([(left, y3(1)), (right, y3(1))], COLORS["grid"], 1)
    text(left - 12, y3(1), "满仓", 12, COLORS["muted"], anchor="rm")
    text(left - 12, bottom3, "空仓", 12, COLORS["muted"], anchor="rm")
    step = [(x_at(0), y3(pos[0]))]
    for i in range(1, n):
        step.append((x_at(i), y3(pos[i - 1])))
        step.append((x_at(i), y3(pos[i])))
    step.append((x_at(n - 1), y3(pos[n - 1])))
    line(step, COLORS["position"], 2)
    text(left, top3 - 30, f"目标仓位（平均 {pos.mean():.0%} 时间在场，空仓=持有现金）", 15, COLORS["text"], bold=True)

    # 年份刻度
    years = sorted(set(dates.dt.year))
    for year in years:
        idx = dates[dates.dt.year == year].index[0]
        x = x_at(idx)
        line([(x, 130), (x, bottom3 + 4)], COLORS["grid"], 1)
        text(x + 4, bottom3 + 10, f"{year}", 12, COLORS["muted"])

    # ---------------------------------------------------------------- 面板四：年度收益
    top4, bottom4 = 860, 1000
    zero = (top4 + bottom4) / 2 + 10
    span = (bottom4 - top4) / 2 - 18
    values = list(yearly["策略收益"]) + list(yearly["指数收益"])
    limit = max(0.35, max(abs(v) for v in values) * 1.1)
    y4 = lambda v: zero - v / limit * span  # noqa: E731
    line([(left, zero), (right, zero)], COLORS["axis"], 1)
    text(left, top4 - 44, "分年度收益（策略 vs 中证1000指数）", 15, COLORS["text"], bold=True)
    bar_w = (right - left) / len(yearly) * 0.26
    for i, row in yearly.iterrows():
        cx = left + (right - left) * (i + 0.5) / len(yearly)
        for offset, key, color in ((-bar_w * 0.62, "策略收益", COLORS["strategy"]), (bar_w * 0.62, "指数收益", COLORS["index"])):
            value = float(row[key])
            x0, x1 = cx + offset - bar_w / 2, cx + offset + bar_w / 2
            y0, y1 = sorted((zero, y4(value)))
            rect(x0, y0, x1, y1, fill=color)
            text(cx + offset, y1 - 16 if value >= 0 else y1 + 4, f"{value:+.0%}", 11, COLORS["muted"], anchor="ma")
        text(cx, bottom4 + 2, str(int(row["年份"])), 12, COLORS["muted"], anchor="ma")

    # ---------------------------------------------------------------- 右侧指标卡
    card_x, card_w = 1300, 250
    text(card_x, 138, "五年业绩", 18, COLORS["text"], bold=True)
    rows = [
        ("年化收益", f"{m['annual_return']:+.2%}", COLORS["strategy"]),
        ("累计收益", f"{m['total_return']:+.2%}", COLORS["text"]),
        ("最大回撤", f"{m['max_drawdown']:.2%}", COLORS["drawdown"]),
        ("Sharpe", f"{m['sharpe_ratio']:.2f}", COLORS["text"]),
        ("Calmar", f"{m['calmar_ratio']:.2f}", COLORS["text"]),
        ("交易笔数", f"{m['trade_count']}", COLORS["text"]),
        ("胜率", f"{m['win_rate']:.1%}", COLORS["text"]),
        ("在场时间", f"{pos.mean():.0%}", COLORS["text"]),
        ("", "", COLORS["text"]),
        ("买入持有年化", f"{metrics['benchmark_metrics']['annual_return']:+.2%}", COLORS["muted"]),
        ("超额年化", f"{m['annual_return'] - metrics['benchmark_metrics']['annual_return']:+.2%}", COLORS["position"]),
    ]
    yy = 185
    for label, value, color in rows:
        if label:
            text(card_x, yy, label, 13, COLORS["muted"])
            text(card_x + card_w - 14, yy, value, 15, color, bold=True, anchor="ra")
        yy += 34

    yy += 14
    text(card_x, yy, "参数", 18, COLORS["text"], bold=True)
    yy += 42
    for key, value in metrics["params"].items():
        text(card_x, yy, key, 13, COLORS["muted"])
        text(card_x + card_w - 14, yy, f"{value}", 14, COLORS["text"], bold=True, anchor="ra")
        yy += 30

    yy += 18
    text(card_x, yy, "成本假设", 16, COLORS["text"], bold=True)
    yy += 34
    for line_text in ("佣金 0.03%（最低 5 元）", "滑点 1bp", "ETF 免印花税", "仓位上限 95%"):
        text(card_x, yy, line_text, 12, COLORS["muted"])
        yy += 26

    text(70, H - 34, "数据：新浪财经 512100 前复权日线 / 中证1000指数 000852；回测引擎：quant-platform DomesticEventEngine", 12, COLORS["muted"])

    img = img.resize((W, H), Image.LANCZOS)
    out = RESULTS / "equity_curve.png"
    img.save(out, "PNG")
    print(f"saved {out} ({out.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
