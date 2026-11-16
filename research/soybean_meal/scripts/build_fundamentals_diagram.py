# -*- coding: utf-8 -*-
"""生成《豆粕基本面：从输入到输出》传导地图。

输出: docs/豆粕产业链与因子传导图.png
运行: python scripts/build_fundamentals_diagram.py
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "豆粕产业链与因子传导图.png"

plt.rcParams["font.family"] = ["Microsoft YaHei"]
plt.rcParams["axes.unicode_minus"] = False

# 配色（浅底深框，打印/投影都清晰）
C = {
    "input_fill": "#E8F0FA",
    "input_edge": "#3F6FA8",
    "factor_fill": "#FDF0DF",
    "factor_edge": "#C07C2B",
    "use_fill": "#E6F3EA",
    "use_edge": "#3F8B5C",
    "signal_fill": "#F3E7F7",
    "signal_edge": "#7B4B9A",
    "output_fill": "#FBE9E9",
    "output_edge": "#A94A4A",
    "arrow": "#6B7280",
    "text": "#1F2937",
    "muted": "#4B5563",
}


def box(ax, x, y, w, h, title, body="", fc="#fff", ec="#333", title_size=9.2,
        body_size=7.4, bold=True):
    """画一个圆角框，左上角标题 + 正文。"""
    p = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.004,rounding_size=0.008",
        linewidth=1.3, edgecolor=ec, facecolor=fc, zorder=2,
    )
    ax.add_patch(p)
    tx = x + 0.010
    ty = y + h - 0.014
    ax.text(tx, ty, title, ha="left", va="top", fontsize=title_size,
            fontweight="bold" if bold else "normal", color=C["text"], zorder=3)
    if body:
        ax.text(tx, ty - 0.028, body, ha="left", va="top", fontsize=body_size,
                color=C["muted"], zorder=3, linespacing=1.32)


def arrow(ax, p1, p2, style="solid", color=None, lw=1.35, rad=0.0, shrink=2.0):
    color = color or C["arrow"]
    a = FancyArrowPatch(
        p1, p2, arrowstyle="-|>", mutation_scale=13,
        linewidth=lw, color=color, zorder=1,
        linestyle=style, connectionstyle=f"arc3,rad={rad}",
        shrinkA=shrink, shrinkB=shrink,
    )
    ax.add_patch(a)


def main() -> None:
    fig, ax = plt.subplots(figsize=(17.2, 10.6), dpi=170)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    ax.text(0.5, 0.972, "豆粕基本面：从输入到输出",
            ha="center", va="top", fontsize=23, fontweight="bold", color=C["text"])
    ax.text(0.5, 0.936,
            "产业链输入 → 中间变量（成本/利润/库存/需求/结构） → 模型使用层 → 每日四类信号与日报仪表盘",
            ha="center", va="top", fontsize=11, color=C["muted"])

    # ---------------- 列标题 ----------------
    ax.text(0.135, 0.902, "① 输入层（原始数据）", ha="center", va="top",
            fontsize=12.5, fontweight="bold", color=C["input_edge"])
    ax.text(0.50, 0.902, "② 传导层 / 因子层（可计算变量）", ha="center", va="top",
            fontsize=12.5, fontweight="bold", color=C["factor_edge"])
    ax.text(0.865, 0.902, "③ 使用层 / 输出层（每日信号）", ha="center", va="top",
            fontsize=12.5, fontweight="bold", color=C["use_edge"])

    # ---------------- 输入层：7 框 ----------------
    lx, lw, lh = 0.015, 0.245, 0.083
    l_top, l_step = 0.872, 0.108
    inputs = [
        ("外盘行情（成本）", "CBOT 大豆 · CNF 升贴水 · 海运费（BDI）"),
        ("汇率与贸易政策", "USDCNY/CNH · 进口关税/增值税 · 采购与检疫政策"),
        ("供给与压榨", "大豆到港量 · 油厂开机率 · 周度压榨量"),
        ("库存与仓单", "豆粕商业库存 · 合同未执行量 · 交易所仓单"),
        ("需求与养殖", "生猪/禽/水产存栏 · 养殖利润 · 饲料产量/提货"),
        ("市场结构", "基差/月差 · 油粕比 · 粕-菜粕/玉米价差 · 持仓"),
        ("外生冲击与宏观", "USDA 报告 · 南美天气 · CFTC 持仓 · 原油/美元"),
    ]
    l_boxes = []
    for i, (t, b) in enumerate(inputs):
        y = l_top - lh - i * l_step
        box(ax, lx, y, lw, lh, t, b, C["input_fill"], C["input_edge"],
            title_size=9.4, body_size=7.1)
        l_boxes.append((lx, y, lw, lh))

    # ---------------- 传导层：5 框 ----------------
    mx, mw, mh = 0.335, 0.315, 0.112
    m_top, m_step = 0.872, 0.140
    mids = [
        ("进口成本 & 压榨利润  F1–F3",
         "到港成本 =（CBOT+升贴水）×0.367437×汇率×(1+税)\n"
         "压榨利润 = 豆油×0.185 + 豆粕×0.785 − 大豆成本 − 加工费"),
        ("供给与库存  F6–F11",
         "开机率/压榨量 → 豆粕产量 → 库存/库存消费比\n"
         "→ 现货松紧 → 基差（近月最敏感）"),
        ("需求与养殖  F12–F20",
         "养殖利润 → 补栏/压栏 → 存栏（能繁领先 6–10 月）\n"
         "→ 饲料产量/添加比例 → 提货 → 库存去化"),
        ("市场结构  F32–F39",
         "基差率/基差动量 · 月差 · 油粕比 · 粕-菜粕价差\n"
         "粕/玉米比价 · 持仓与仓单 · 季节性"),
        ("外盘、政策与宏观  F21–F31",
         "USDA 库存/单产 surprise · 南美天气/ENSO · 出口销售\n"
         "CFTC 净多拥挤度 · USDCNY/DXY · 原油 · 生物柴油政策"),
    ]
    m_boxes = []
    for i, (t, b) in enumerate(mids):
        y = m_top - mh - i * m_step
        box(ax, mx, y, mw, mh, t, b, C["factor_fill"], C["factor_edge"],
            title_size=9.4, body_size=7.1)
        m_boxes.append((mx, y, mw, mh))

    # ---------------- 使用层：3 框 ----------------
    rx, rw, rh = 0.715, 0.268, 0.110
    r_top, r_step = 0.872, 0.140
    uses = [
        ("规则模型：regime 过滤 / 降权",
         "库存/基差/压榨利润/养殖利润极值 → 降级或减仓\n"
         "例：库存分位>85% 时做多信号降为空仓"),
        ("机器学习：新增基本面特征",
         "F1~F20 按发布日滞后对齐后进入特征集\n"
         "必须 walk-forward 验证增量，不通过则不上线"),
        ("综合信号：风险 overlay",
         "极端基本面/事件窗口 → 提高阈值、降低仓位\n"
         "只做“减法/风控”，不凭空产生方向"),
    ]
    r_boxes = []
    for i, (t, b) in enumerate(uses):
        y = r_top - rh - i * r_step
        box(ax, rx, y, rw, rh, t, b, C["use_fill"], C["use_edge"],
            title_size=9.4, body_size=7.2)
        r_boxes.append((rx, y, rw, rh))

    # 四类信号（大框）
    sy, sh = 0.215, 0.140
    box(ax, rx, sy, rw, sh, "四类信号（最终输出）",
        "空仓信号  ·  做多信号  ·  做空信号  ·  持仓不动信号\n"
        "目标仓位 −1 / 0 / +1，与当前持仓比较后给出动作",
        C["signal_fill"], C["signal_edge"], title_size=10.5, body_size=7.8)

    # ---------------- 连线：输入 → 传导 ----------------
    # L0 外盘→M0；L1 汇率政策→M0；L2/L3→M1；L4→M2；L5→M3；L6→M4
    mapping = [(0, 0), (1, 0), (2, 1), (3, 1), (4, 2), (5, 3), (6, 4)]
    for li, mi in mapping:
        arrow(ax, (l_boxes[li][0] + l_boxes[li][2], l_boxes[li][1] + l_boxes[li][3] * 0.5),
              (m_boxes[mi][0], m_boxes[mi][1] + m_boxes[mi][3] * 0.5), rad=0.0)

    # ---------------- 连线：传导 → 使用层 ----------------
    m0, m1, m2, m3, m4 = m_boxes
    arrow(ax, (m0[0] + m0[2], m0[1] + m0[3] * 0.5), (rx, r_boxes[0][1] + r_boxes[0][3] * 0.5))
    arrow(ax, (m1[0] + m1[2], m1[1] + m1[3] * 0.5), (rx, r_boxes[1][1] + r_boxes[1][3] * 0.5))
    arrow(ax, (m2[0] + m2[2], m2[1] + m2[3] * 0.5), (rx, r_boxes[1][1] + r_boxes[1][3] * 0.22), rad=-0.10)
    arrow(ax, (m3[0] + m3[2], m3[1] + m3[3] * 0.5), (rx, r_boxes[2][1] + r_boxes[2][3] * 0.5))
    arrow(ax, (m4[0] + m4[2], m4[1] + m4[3] * 0.5), (rx, r_boxes[2][1] + r_boxes[2][3] * 0.22), rad=-0.10)

    # 使用层 → 四类信号：右侧汇流总线，避免穿插方框
    bus_x = 0.991
    ax.plot([bus_x, bus_x], [sy + sh + 0.02, r_boxes[0][1] + r_boxes[0][3] * 0.5],
            color=C["arrow"], lw=1.3, zorder=1)
    for r in r_boxes:
        yc = r[1] + r[3] * 0.5
        ax.plot([r[0] + r[2], bus_x], [yc, yc], color=C["arrow"], lw=1.3, zorder=1)
    arrow(ax, (bus_x, sy + sh + 0.03), (rx + rw - 0.020, sy + sh), lw=1.4)

    # ---------------- 日报仪表盘（底部横幅）----------------
    dy, dh = 0.035, 0.125
    box(ax, 0.015, dy, 0.968, dh, "日报：基本面仪表盘（P0 观察层，不改信号）",
        "最新值 + 近 3 年分位 + 方向评分：进口成本/盘面压榨利润/豆粕库存/基差率/油粕比/粕-菜粕价差/生猪养殖利润/能繁母猪/综合评分/风险提示\n"
        "同时输出到 output/reports 日报与 output/tuning/fundamentals_snapshot.json，积累 3–6 个月 IC 样本后再评估是否进入 L1/L2",
        C["output_fill"], C["output_edge"], title_size=10.5, body_size=7.8)

    # 传导层 → 仪表盘（只读观察，虚线）
    arrow(ax, (0.50, m_boxes[-1][1] - 0.006), (0.50, dy + dh + 0.008),
          style=(0, (3, 3)), lw=1.1)
    ax.text(0.512, 0.185, "全部因子最新值 / 分位", ha="left", va="center",
            fontsize=7.6, color=C["muted"], style="italic")

    # ---------------- 图例 ----------------
    ax.text(0.015, 0.014, "实线 = 数据/因子流；虚线 = 只读展示（日报仪表盘）",
            ha="left", va="center", fontsize=8.5, color=C["muted"])
    ax.text(0.985, 0.014,
            "当前系统仅使用价格/量仓/跨品种/日历；基本面为 P0 新增观察层，验证通过后才进入信号",
            ha="right", va="center", fontsize=8.5, color=C["muted"], style="italic")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"saved: {OUT}")


if __name__ == "__main__":
    main()
