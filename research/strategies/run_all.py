"""逐品种策略网格搜索 + IS/OOS 评估，输出 results.json / candidates.csv。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent / "futures_margin"))
from build_report import ALIAS, EXCH  # noqa: E402

import lib  # noqa: E402

CAPITAL = 10000.0
MIN_BARS = 300
MAX_BARS = 1600

# 模板参数网格
GRID = {
    "ema": [{"fast": f, "slow": s, "stop": st} for f in (5, 10, 20) for s in (20, 40, 60, 120) for st in (2.0, 3.0) if f < s],
    "don": [{"entry": e, "exit": x, "stop": st} for e in (20, 40, 55) for x in (10, 20) for st in (2.0, 3.0)],
    "rsi": [{"n": n, "low": lo, "high": 100 - lo, "stop": st} for n in (2, 5, 14) for lo in (20, 30) for st in (2.0, 3.0)],
    "boll": [{"n": n, "k": k, "stop": st} for n in (20, 30) for k in (1.5, 2.0, 2.5) for st in (2.0, 3.0)],
    "roc": [{"n": n, "th": th, "stop": st} for n in (10, 20, 40) for th in (0.02, 0.05) for st in (2.0, 3.0)],
    "don_adx": [{"entry": e, "exit": 10, "adx": ad, "stop": 2.5} for e in (20, 40) for ad in (18.0, 25.0)],
    "pullback": [{"ma": 60, "rsi": rn, "buy": b, "exit": 65, "stop": 2.5} for rn in (2, 3) for b in (10, 20)],
}
TREND = {"ema", "don", "roc", "don_adx", "pullback"}
REVERSION = {"rsi", "boll"}

FILTER_CN = {"none": "无", "pmi": "PMI 50 分水岭", "ppi": "PPI 同比正负", "cpi": "CPI 同比", "m2": "M2 同比"}


def make_sig(tpl: str, p: dict, df: pd.DataFrame) -> np.ndarray:
    c = df["close"].to_numpy(float)
    h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float)
    if tpl == "ema":
        return lib.sig_ema(c, p["fast"], p["slow"])
    if tpl == "don":
        return lib.sig_donchian(c, h, l, p["entry"], p["exit"])
    if tpl == "rsi":
        return lib.sig_rsi(c, p["n"], p["low"], p["high"])
    if tpl == "boll":
        return lib.sig_boll(c, p["n"], p["k"])
    if tpl == "roc":
        return lib.sig_roc(c, p["n"], p["th"])
    if tpl == "don_adx":
        return lib.sig_don_adx(c, h, l, p["entry"], p["exit"], p["adx"])
    if tpl == "pullback":
        return lib.sig_pullback(c, p["ma"], p["rsi"], p["buy"], p["exit"])
    raise ValueError(tpl)


def rule_text(tpl: str, p: dict, filt: str) -> str:
    if tpl == "ema":
        base = (f"EMA{p['fast']} 上穿 EMA{p['slow']} 做多、下穿做空，始终持有 1 手；"
                f"入场后以 {p['stop']}×ATR(14) 设置移动止损，止损后等待下一次交叉再入场。")
    elif tpl == "don":
        base = (f"收盘突破前 {p['entry']} 日最高价做多、跌破前 {p['entry']} 日最低价做空；"
                f"回到反向 {p['exit']} 日通道内平仓；{p['stop']}×ATR(14) 止损。")
    elif tpl == "rsi":
        base = (f"RSI({p['n']}) 低于 {p['low']} 做多、高于 {p['high']} 做空；"
                f"RSI 回到 50 中轴平仓；{p['stop']}×ATR(14) 止损。")
    elif tpl == "boll":
        base = (f"收盘跌破 BOLL({p['n']},{p['k']}) 下轨做多、突破上轨做空；"
                f"回归中轨平仓；{p['stop']}×ATR(14) 止损。")
    elif tpl == "don_adx":
        base = (f"ADX(14) 高于 {p['adx']:.0f} 且收盘突破前 {p['entry']} 日最高价做多、"
                f"跌破前 {p['entry']} 日最低价做空；回到反向 {p['exit']} 日通道平仓；{p['stop']}×ATR(14) 止损。")
    elif tpl == "pullback":
        base = (f"价格在 MA{p['ma']} 上方（多头趋势）且 RSI({p['rsi']}) 低于 {p['buy']} 时回调做多；"
                f"价格在 MA{p['ma']} 下方且 RSI({p['rsi']}) 高于 {100-p['buy']} 时反弹做空；"
                f"RSI 回到 {p['exit']} 或跌破 MA{p['ma']} 平仓，{p['stop']}×ATR(14) 止损。")
    else:
        base = (f"{p['n']} 日涨跌幅超过 {p['th']*100:.0f}% 顺势做多、低于 -{p['th']*100:.0f}% 做空；"
                f"动量回落到 0 附近平仓；{p['stop']}×ATR(14) 止损。")
    if filt != "none":
        base += f" 宏观过滤：仅在{('PMI 高于 50' if filt=='pmi' else 'PPI 同比为正') if filt in ('pmi','ppi') else FILTER_CN[filt]}时做多、反之做空。"
    return base


def main() -> None:
    products = lib.load_products(CAPITAL)
    macro = pd.read_csv(BASE / "macro.csv")
    inv = pd.read_csv(BASE / "inventory_current.csv") if (BASE / "inventory_current.csv").exists() else pd.DataFrame()
    inv_map = {r["code"]: r for _, r in inv.iterrows()} if not inv.empty else {}

    results, cand_rows = [], []
    for _, pr in products.iterrows():
        code = pr["品种代码"]
        df = lib.load_prices(code, MAX_BARS)
        if df is None:
            results.append({"code": code, "name": ALIAS.get(code, pr["品种名称"]),
                            "exch": EXCH.get(pr["交易所"], pr["交易所"]), "family": pr["板块"],
                            "margin": float(pr["保证金"]), "affordable": bool(pr["可交易1万"]),
                            "capital": float(pr["所需本金"]), "contract": pr["合约代码"],
                            "price": float(pr["最新价"]), "bars": 0, "strategies": [],
                            "note": "上市时间不足，历史样本不足以回测"})
            continue
        n = len(df)
        dates = df["date"].astype(str).tolist()
        oos_start = max(int(n * 0.7), n - 400)
        oos_start = min(oos_start, n - 150)
        capital = float(pr["所需本金"])
        md = lib.macro_series(macro, dates)
        modes = ["none"] + lib.FAMILY_FILTERS.get(pr["板块"], [])

        best = {"趋势": None, "反转": None}
        for tpl, params_list in GRID.items():
            kind = "趋势" if tpl in TREND else "反转"
            for p in params_list:
                raw = make_sig(tpl, p, df)
                for mode in modes:
                    if mode != "none":
                        lg, sh = lib.macro_flags(md, mode, pr["板块"])
                        sig = lib.apply_macro_filter(raw, mode, lg, sh)
                    else:
                        sig = raw
                    res = lib.backtest(df, mult=float(pr["合约乘数"]), tick=float(pr["最小跳动"]),
                                       fee_open_rate=float(pr["开仓费率"]), fee_open_fixed=float(pr["开仓费用/手"]),
                                       fee_close_rate=float(pr["平仓费率"]), fee_close_fixed=float(pr["平仓费用/手"]),
                                       margin_rate=float(pr["做多保证金率"]), capital=capital,
                                       sig=sig, stop_mult=p["stop"])
                    mi = lib.metrics(res.curve, res.trades, capital, 0, dates)
                    mo = lib.metrics(res.curve, res.trades, capital, oos_start, dates)
                    if mi["trades"] < 8 or mi["mdd"] < -0.50:
                        continue
                    # 综合评分：兼顾收益回撤比、胜率与回撤（更贴合“低回撤、高胜率”）
                    score = (0.40 * mi["calmar"] + 1.20 * mi["win_rate"]
                             + 1.00 * mi["mdd"] - 0.02 * max(0, 8 - mi["trades"]))
                    cand_rows.append({
                        "code": code, "name": ALIAS.get(code, pr["品种名称"]), "kind": kind,
                        "template": tpl, "params": json.dumps(p, ensure_ascii=False), "filter": mode,
                        "is_ret": mi["ret"], "is_mdd": mi["mdd"], "is_wr": mi["win_rate"],
                        "is_trades": mi["trades"], "is_calmar": mi["calmar"], "score": score,
                        "oos_ret": mo["ret"], "oos_mdd": mo["mdd"], "oos_wr": mo["win_rate"],
                        "oos_trades": mo["trades"], "oos_calmar": mo["calmar"],
                    })
                    cur = {"template": tpl, "params": p, "filter": mode, "score": score,
                           "is": mi, "oos": mo, "res": res}
                    if best[kind] is None or cur["score"] > best[kind]["score"]:
                        best[kind] = cur

        strategies = []
        for kind in ("趋势", "反转"):
            b = best[kind]
            if b is None:
                continue
            res = b["res"]
            eq = res.curve
            step = max(1, len(eq) // 260)
            curve_ds = [[dates[i], round(float(eq[i]), 1)] for i in range(0, len(eq), step)]
            if curve_ds[-1][0] != dates[-1]:
                curve_ds.append([dates[-1], round(float(eq[-1]), 1)])
            strategies.append({
                "kind": kind,
                "template": b["template"],
                "template_cn": lib.TEMPLATE_META[b["template"]][0],
                "params": b["params"],
                "filter": b["filter"],
                "filter_cn": FILTER_CN.get(b["filter"], b["filter"]),
                "rules": rule_text(b["template"], b["params"], b["filter"]),
                "is": {k: round(v, 4) if isinstance(v, float) else v for k, v in b["is"].items()},
                "oos": {k: round(v, 4) if isinstance(v, float) else v for k, v in b["oos"].items()},
                "full": {k: round(v, 4) if isinstance(v, float) else v for k, v in lib.metrics(eq, res.trades, capital, 0, dates).items()},
                "curve": curve_ds,
                "oos_start": dates[min(oos_start, len(dates) - 1)],
                "last_signal": "多" if res.curve is not None and len(res.curve) else "空仓",
                "stop_atr": float(b["params"]["stop"]),
            })
        last_sig = 0
        if strategies:
            # 用主策略最后一天的原始信号判断当前持仓方向
            s0 = strategies[0]
            sig_last = make_sig(s0["template"], s0["params"], df)
            last_sig = int(sig_last[-1])
        inv_row = inv_map.get(code)
        results.append({
            "code": code,
            "name": ALIAS.get(code, pr["品种名称"]),
            "exch": EXCH.get(pr["交易所"], pr["交易所"]),
            "family": pr["板块"],
            "contract": pr["合约代码"],
            "price": float(pr["最新价"]),
            "margin": float(pr["保证金"]),
            "rate": float(pr["做多保证金率"]),
            "mult": float(pr["合约乘数"]),
            "affordable": bool(pr["可交易1万"]),
            "capital": capital,
            "bars": n,
            "start": dates[0],
            "end": dates[-1],
            "oos_start": dates[min(oos_start, n - 1)],
            "last_signal": {1: "多", -1: "空", 0: "空仓"}[last_sig],
            "strategies": strategies,
            "inventory": None if inv_row is None else {
                "inventory": float(inv_row["inventory"]),
                "chg20": None if pd.isna(inv_row["chg20_pct"]) else float(inv_row["chg20_pct"]),
                "pct3m": float(inv_row["percentile_3m"]),
                "date": inv_row["date"],
            },
        })
        print(f"{code:>4} {results[-1]['name']:<6} bars={n:<4} "
              f"trend={'-' if not strategies or strategies[0]['template'] is None else strategies[0]['template']}"
              f" oos={strategies[0]['oos']['ret']*100 if strategies else 0:6.1f}%")

    # 无有效回测结果的品种：给出默认参数策略说明
    for r in results:
        if not r["strategies"]:
            p0 = {"fast": 10, "slow": 40, "stop": 3.0}
            short_hist = r.get("bars", 0) < 300
            r["strategies"] = [{
                "kind": "趋势", "template": "ema", "template_cn": "双均线趋势",
                "params": p0, "filter": "none", "filter_cn": "无",
                "rules": rule_text("ema", p0, "none"),
                "is": None, "oos": None, "full": None, "curve": [],
                "oos_start": "", "last_signal": "—", "stop_atr": 3.0,
                "note": ("上市历史不足 300 根 K 线，未做回测；参数为同板块通用默认值" if short_hist
                         else "1 万本金下回测未通过风控（回撤过大或样本不足），规则仅供跟踪观察"),
            }]
            r.setdefault("note", "历史样本不足" if short_hist else "1万本金下风险过高，建议增加本金后再启用")

    (BASE / "results.json").write_text(json.dumps({"capital": CAPITAL, "products": results},
                                                  ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    pd.DataFrame(cand_rows).to_csv(BASE / "candidates.csv", index=False, encoding="utf-8-sig")
    ok = sum(1 for r in results if r["strategies"])
    print(f"\nproducts total={len(results)} with strategies={ok} candidates={len(cand_rows)}")


if __name__ == "__main__":
    main()
