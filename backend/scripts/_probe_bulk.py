import json

import akshare as ak

out = {}

def probe(name, fn, head=3):
    try:
        df = fn()
        if df is None:
            out[name] = {"ok": True, "none": True}
            return
        out[name] = {
            "ok": True,
            "rows": int(len(df)),
            "cols": [str(c) for c in df.columns],
            "sample": json.loads(df.head(head).to_json(orient="records", force_ascii=True)),
        }
    except Exception as e:
        out[name] = {"ok": False, "err": f"{type(e).__name__}: {e}"}

probe("futures_zh_spot", lambda: ak.futures_zh_spot(symbol="RB0,IF0,AU0,CU0,M0,SC0", market="CF", adjust="0"))
probe("sge_quotations", lambda: ak.spot_quotations_sge())
probe("fx_spot_quote", lambda: ak.fx_spot_quote())
probe("fx_pair_quote", lambda: ak.fx_pair_quote())

print(json.dumps(out, ensure_ascii=True, indent=1, default=str))
