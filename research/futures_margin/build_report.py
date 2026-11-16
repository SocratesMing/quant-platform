"""生成《期货每手保证金分档（含近期涨跌幅）》Excel + Markdown 报告。

数据源:
  - openctp.cn/fees（akshare futures_fees_info）: 保证金率、合约乘数、最新价、持仓量
  - 新浪期货日线（akshare futures_zh_daily_sina）: 各品种主力合约近 1/5/20/60 交易日涨跌幅
快照: 2026-10-30 收盘后
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BASE = Path(__file__).resolve().parent
SRC = BASE / "fees.csv"
CHANGES = BASE / "changes.csv"
XLSX = BASE / "期货每手保证金分档_20261030.xlsx"
MD = BASE / "期货每手保证金分档报告.md"

NUM_COLS = [
    "合约乘数", "做多保证金率", "做空保证金率", "最新价",
    "持仓量", "成交量", "1手市值", "上日结算价", "做多1手保证金",
]

ALIAS = {
    "AP": "苹果", "CF": "棉花", "CJ": "红枣", "CY": "棉纱", "FG": "玻璃",
    "JR": "粳稻", "MA": "甲醇", "OI": "菜籽油", "PF": "短纤", "PK": "花生",
    "PL": "丙烯", "PM": "普麦", "PR": "瓶片", "PX": "对二甲苯", "RI": "早籼稻",
    "RM": "菜粕", "RS": "油菜籽", "SA": "纯碱", "SF": "硅铁", "SH": "烧碱",
    "SM": "锰硅", "SR": "白糖", "TA": "PTA", "UR": "尿素", "WH": "强麦",
    "ZC": "动力煤", "a": "豆一", "b": "豆二", "bb": "胶合板", "bz": "纯苯",
    "c": "玉米", "cs": "淀粉", "eb": "苯乙烯", "eg": "乙二醇", "fb": "纤维板",
    "i": "铁矿石", "j": "焦炭", "jd": "鸡蛋", "jm": "焦煤", "l": "塑料",
    "l_f": "塑料月均价", "lg": "原木", "lh": "生猪", "m": "豆粕", "p": "棕榈油",
    "pg": "液化气", "pp": "聚丙烯", "pp_f": "聚丙烯月均价", "rr": "粳米",
    "v": "PVC", "v_f": "PVC月均价", "y": "豆油", "ad": "铝合金", "ag": "白银",
    "al": "铝", "ao": "氧化铝", "au": "黄金", "br": "丁二烯橡胶", "bu": "沥青",
    "cu": "铜", "fu": "燃料油", "hc": "热卷", "ni": "镍", "op": "胶版纸",
    "pb": "铅", "rb": "螺纹钢", "ru": "天然橡胶", "sn": "锡", "sp": "纸浆",
    "ss": "不锈钢", "wr": "线材", "zn": "锌", "bc": "国际铜", "ec": "集运欧线",
    "lu": "低硫燃料油", "nr": "20号胶", "sc": "原油", "lc": "碳酸锂",
    "pd": "钯", "ps": "多晶硅", "pt": "铂", "si": "工业硅",
    "IF": "沪深300", "IH": "上证50", "IC": "中证500", "IM": "中证1000",
    "TS": "2年国债", "TF": "5年国债", "T": "10年国债", "TL": "30年国债",
}

EXCH = {
    "SHFE": "上期所", "DCE": "大商所", "CZCE": "郑商所",
    "CFFEX": "中金所", "INE": "上期能源", "GFEX": "广期所",
}

BINS = [0, 2000, 4000, 6000, 8000, 10000, 12000, 14000, 16000, 18000, 20000, 25000, 10**12]
LABELS = [
    "0~2000元", "2000~4000元", "4000~6000元", "6000~8000元", "8000~1万元",
    "1万~1.2万元", "1.2万~1.4万元", "1.4万~1.6万元", "1.6万~1.8万元",
    "1.8万~2万元", "2万~2.5万元（2万附近）", "2.5万元以上",
]


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    df = pd.read_csv(SRC)
    df.columns = [c.strip() for c in df.columns]
    for c in NUM_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    calc = df["最新价"] * df["合约乘数"] * df["做多保证金率"]
    assert (calc - df["做多1手保证金"]).abs().max() < 1e-6
    df = df[(df["最新价"] > 0) & (df["合约乘数"] > 0) & (df["做多保证金率"] > 0)].copy()
    df["每手保证金"] = df["做多1手保证金"]
    df["合约市值"] = df["1手市值"]

    ch = pd.read_csv(CHANGES)
    ch = ch[["品种代码", "当日", "近5日", "近20日", "近60日", "日期"]]
    return df, ch


def build_products(df: pd.DataFrame, ch: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    main = (
        df.sort_values(["持仓量", "成交量"], ascending=False)
        .groupby("品种代码", as_index=False)
        .first()
        .merge(ch, on="品种代码", how="left")
        .copy()
    )
    main["标的名称"] = main["品种代码"].map(ALIAS).fillna(main["品种名称"])
    main["交易所"] = main["交易所"].map(EXCH).fillna(main["交易所"])
    main["保证金率"] = main["做多保证金率"]
    main["每手保证金"] = main["每手保证金"].round(0)
    main["合约市值"] = main["合约市值"].round(0)
    main["杠杆(倍)"] = (1 / main["做多保证金率"]).round(1)
    main["券商参考(元)"] = (
        main["最新价"] * main["合约乘数"] * (main["做多保证金率"] + 0.03)
    ).round(0)
    main["流动性"] = main["持仓量"].map(
        lambda x: "活跃" if x >= 20000 else ("一般" if x >= 2000 else "清淡")
    )
    main["保证金区间"] = pd.cut(main["每手保证金"], bins=BINS, labels=LABELS, right=False).astype(str)
    main = main.sort_values("每手保证金").reset_index(drop=True)
    inactive = main[main["持仓量"] == 0].copy()
    active = main[main["持仓量"] > 0].copy()
    return active, inactive


def bucket_table(active: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for lab in LABELS:
        sub = active[active["保证金区间"] == lab].sort_values("每手保证金")
        if sub.empty:
            continue
        rows.append(
            {
                "保证金区间": lab,
                "品种数": len(sub),
                "品种（代码）": "、".join(f"{r.标的名称}({r.品种代码})" for r in sub.itertuples()),
                "保证金范围(元)": f"{sub['每手保证金'].min():.0f} ~ {sub['每手保证金'].max():.0f}",
                "近5日均涨跌": sub["近5日"].mean(),
            }
        )
    return pd.DataFrame(rows)


def pct(v: float | None) -> str:
    if v is None or pd.isna(v):
        return "—"
    return f"{v * 100:+.2f}%"


def write_xlsx(active: pd.DataFrame, inactive: pd.DataFrame, raw: pd.DataFrame) -> None:
    detail = pd.DataFrame(
        {
            "保证金区间": active["保证金区间"],
            "标的名称": active["标的名称"],
            "品种代码": active["品种代码"],
            "交易所": active["交易所"],
            "主力合约": active["合约代码"],
            "最新价": active["最新价"],
            "合约乘数": active["合约乘数"],
            "保证金率": active["保证金率"],
            "每手保证金(元)": active["每手保证金"],
            "券商参考(元)": active["券商参考(元)"],
            "合约市值(元)": active["合约市值"],
            "杠杆(倍)": active["杠杆(倍)"],
            "当日涨跌幅": active["当日"],
            "近5日涨跌幅": active["近5日"],
            "近20日涨跌幅": active["近20日"],
            "近60日涨跌幅": active["近60日"],
            "持仓量": active["持仓量"],
            "成交量": active["成交量"],
            "流动性": active["流动性"],
        }
    )
    buckets = bucket_table(active)
    above = detail[detail["保证金区间"].isin(["2万~2.5万元（2万附近）", "2.5万元以上"])]
    notes = pd.DataFrame(
        {
            "项目": [
                "数据源-保证金",
                "数据源-涨跌幅",
                "快照时间",
                "统计范围",
                "每手保证金口径",
                "主力合约",
                "保证金率口径",
                "期货公司实收",
                "近期涨跌幅口径",
                "品种数",
                "剔除品种",
                "口径提示",
            ],
            "说明": [
                "openctp.cn/fees（akshare futures_fees_info 接口抓取）",
                "新浪期货日线（akshare futures_zh_daily_sina），按主力合约收盘价计算",
                raw["更新时间"].dropna().unique()[0] if raw["更新时间"].notna().any() else "2026-10-30",
                "上期所/大商所/郑商所/中金所/上期能源/广期所 全部挂牌期货品种（不含期权）",
                "最新价 × 合约乘数 × 交易所做多保证金率；与源表“做多1手保证金”逐条核对一致",
                "每个品种取持仓量最大的合约（并列时取成交量最大）",
                "交易所标准保证金率，已包含临近交割月、持仓限额等加收；不同月份合约率不同",
                "期货公司通常在此基础加收 2~5 个百分点，表内“券商参考(元)”为 +3pct 的估算",
                "当日=最新价/上日结算价-1；近5/20/60日=最新收盘/5/20/60个交易日前收盘-1",
                "在交易品种 %d 个；另有 %d 个品种全合约无持仓，单列“无持仓品种”页"
                % (len(active), len(inactive)),
                "粳稻(JR)、早籼稻(RI)、普麦(PM)、强麦(WH)、动力煤(ZC) 全合约持仓量为 0，已移出分档",
                "保证金随价格与交易所政策每日变动；2 万元临界附近品种（纯苯、10年国债、焦炭、铝合金等）可能跨档",
            ],
        }
    )

    with pd.ExcelWriter(XLSX, engine="openpyxl") as writer:
        buckets.to_excel(writer, sheet_name="分档汇总", index=False)
        detail.to_excel(writer, sheet_name="品种明细", index=False)
        above.to_excel(writer, sheet_name="2万以上参考", index=False)
        inactive[
            ["交易所", "品种代码", "标的名称", "合约代码", "最新价", "保证金率", "每手保证金", "持仓量"]
        ].to_excel(writer, sheet_name="无持仓品种", index=False)
        notes.to_excel(writer, sheet_name="说明", index=False)
        raw.to_excel(writer, sheet_name="原始合约数据", index=False)

        wb = writer.book
        head_fill = PatternFill("solid", fgColor="1F4E79")
        head_font = Font(color="FFFFFF", bold=True, size=11)
        thin = Side(style="thin", color="BFBFBF")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)

        widths = {
            "分档汇总": [17, 8, 70, 18, 13],
            "品种明细": [16, 12, 9, 9, 10, 10, 9, 9, 13, 13, 13, 8, 11, 11, 12, 12, 11, 11, 8],
            "2万以上参考": [16, 12, 9, 9, 10, 10, 9, 9, 13, 13, 13, 8, 11, 11, 12, 12, 11, 11, 8],
            "无持仓品种": [9, 9, 12, 10, 10, 9, 12, 9],
            "说明": [16, 108],
        }
        for name in wb.sheetnames:
            ws = wb[name]
            ws.freeze_panes = "A2"
            for c in ws[1]:
                c.fill = head_fill
                c.font = head_font
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                c.border = border
            for i, w in enumerate(widths.get(name, []), start=1):
                ws.column_dimensions[get_column_letter(i)].width = w

        fmt = {
            "最新价": "0.###",
            "合约乘数": "0.###",
            "保证金率": "0.0%",
            "每手保证金(元)": "#,##0",
            "券商参考(元)": "#,##0",
            "合约市值(元)": "#,##0",
            "杠杆(倍)": "0.0",
            "当日涨跌幅": "+0.00%;-0.00%;0.00%",
            "近5日涨跌幅": "+0.00%;-0.00%;0.00%",
            "近20日涨跌幅": "+0.00%;-0.00%;0.00%",
            "近60日涨跌幅": "+0.00%;-0.00%;0.00%",
            "持仓量": "#,##0",
            "成交量": "#,##0",
            "保证金范围(元)": "@",
            "近5日均涨跌": "+0.00%;-0.00%;0.00%",
        }
        ret_cols = {"当日涨跌幅", "近5日涨跌幅", "近20日涨跌幅", "近60日涨跌幅"}
        for sheet in ("分档汇总", "品种明细", "2万以上参考"):
            ws = wb[sheet]
            for row in ws.iter_rows(min_row=1, max_row=ws.max_row):
                for c in row:
                    head = ws.cell(1, c.column).value
                    c.border = border
                    c.alignment = Alignment(horizontal="center", vertical="center")
                    if head in fmt:
                        c.number_format = fmt[head]
                    if head in ret_cols and isinstance(c.value, (int, float)):
                        c.font = Font(color="C00000" if c.value > 0 else ("008000" if c.value < 0 else "808080"))

        # 分档汇总：高亮超出 2 万的区间
        ws = wb["分档汇总"]
        for r in range(2, ws.max_row + 1):
            if str(ws.cell(r, 1).value) in ("2万~2.5万元（2万附近）", "2.5万元以上"):
                for c in range(1, 6):
                    ws.cell(r, c).fill = PatternFill("solid", fgColor="FFF2CC")

    print("xlsx written:", XLSX)


def write_md(active: pd.DataFrame, inactive: pd.DataFrame) -> None:
    buckets = bucket_table(active)
    lines = [
        "# 国内期货每手保证金分档（0~2 万元）· 含近期涨跌幅",
        "",
        "> 快照：2026-10-30 收盘后 ｜ 保证金：openctp.cn/fees ｜ 涨跌幅：新浪期货日线",
        "> 口径：主力合约，每手保证金 = 最新价 × 合约乘数 × 交易所保证金率；",
        "> 当日涨跌幅 = 最新价/上日结算价-1；近 5/20/60 日 = 最新收盘/5/20/60 个交易日前收盘-1。",
        "",
        "## 一、分档汇总",
        "",
        "| 保证金区间 | 品种数 | 品种（代码） | 保证金范围（元） | 近5日均涨跌 |",
        "|---|---:|---|---:|---:|",
    ]
    for r in buckets.to_dict("records"):
        lines.append(
            f"| {r['保证金区间']} | {r['品种数']} | {r['品种（代码）']} | "
            f"{r['保证金范围(元)']} | {pct(r['近5日均涨跌'])} |"
        )
    lines += [
        "",
        "## 二、品种明细（每行一个标的，按每手保证金升序）",
        "",
        "| 保证金区间 | 标的(代码) | 交易所 | 主力合约 | 每手保证金(元) | 保证金率 | 当日 | 近5日 | 近20日 | 近60日 |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in active.to_dict("records"):
        lines.append(
            f"| {r['保证金区间']} | {r['标的名称']}({r['品种代码']}) | {r['交易所']} | {r['合约代码']} | "
            f"{r['每手保证金']:,.0f} | {r['保证金率']*100:.1f}% | {pct(r['当日'])} | "
            f"{pct(r['近5日'])} | {pct(r['近20日'])} | {pct(r['近60日'])} |"
        )
    lines += [
        "",
        "## 三、说明",
        "",
        "1. **保证金 = 最新价 × 合约乘数 × 交易所保证金率**，做多/做空相同。",
        "2. 交易所保证金率随合约月份变化（临近交割月加收），本表取各品种**主力合约**（持仓量最大）。",
        "3. 期货公司实收一般 = 交易所标准 + 2~5 个百分点，实际每手占用资金约为表中的 1.3~1.5 倍（Excel 内附 +3pct 参考列）。",
        "4. 当日涨跌幅按“最新价/上日结算价”计算；近 5/20/60 日为收盘价区间涨幅，主力合约未复权。",
        "5. 全合约无持仓品种（粳稻 JR、早籼稻 RI、普麦 PM、强麦 WH、动力煤 ZC）不参与分档；月均价期货（l_f、pp_f、v_f）无日线行情，涨跌幅留空。",
        "6. 保证金每交易日随价格与交易所政策变动；2 万元临界品种可能跨档。",
        "",
        "### 无持仓品种（未纳入分档）",
        "",
        "| 交易所 | 标的(代码) | 保证金率 | 每手保证金(元) | 持仓量 |",
        "|---|---|---:|---:|---:|",
    ]
    for r in inactive.sort_values("每手保证金").to_dict("records"):
        lines.append(
            f"| {r['交易所']} | {r['标的名称']}({r['品种代码']}) | {r['保证金率']*100:.1f}% | "
            f"{r['每手保证金']:,.0f} | {r['持仓量']:.0f} |"
        )
    MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("md written:", MD)


def main() -> None:
    raw, ch = load()
    active, inactive = build_products(raw, ch)
    print("active:", len(active), "inactive:", len(inactive))
    print(bucket_table(active).to_string(index=False))
    write_xlsx(active, inactive, raw)
    write_md(active, inactive)


if __name__ == "__main__":
    main()
