"""刷新行情缓存：白糖主连（自建后复权 / 原始主连）+ 跨品种日线 + 5 分钟线。

用法::

    python scripts/refresh_data.py                 # 全部刷新
    python scripts/refresh_data.py --skip-intraday # 只刷日线
    python scripts/refresh_data.py --end 2026-11-05
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sm.config import load_config, project_path  # noqa: E402
from sm.data import (  # noqa: E402
    data_status,
    load_daily_csv,
    refresh_5m,
    refresh_daily,
    save_daily_csv,
)


def main() -> int:
    ap = argparse.ArgumentParser(description="刷新白糖多模型系统的行情缓存")
    ap.add_argument("--end", default=None, help="截止日期 YYYY-MM-DD，默认今天")
    ap.add_argument("--skip-intraday", action="store_true", help="跳过 5 分钟线")
    ap.add_argument("--skip-cross", action="store_true", help="跳过跨品种日线")
    ap.add_argument("--lookback", type=int, default=None, help="日线回看天数")
    args = ap.parse_args()

    cfg = load_config()
    data_cfg = cfg["data"]
    mode = data_cfg.get("mode", "raw_main")
    lookback = args.lookback or int(data_cfg.get("refresh_lookback_days", 15))
    report = {"mode": mode}

    if mode == "self_built_continuous":
        from sm.continuous import refresh_continuous

        daily, info = refresh_continuous(cfg, end_date=args.end)
        report["daily"] = info
        report["status"] = data_status(daily, cfg.get("symbol", "SR0"))
    else:
        main_path = project_path(data_cfg["daily_csv"])
        if not main_path.exists():
            save_daily_csv(load_daily_csv(main_path), main_path)
        daily, info = refresh_daily(cfg.get("symbol", "SR0"), main_path, lookback, end_date=args.end)
        report["daily"] = info
        report["status"] = data_status(daily, cfg.get("symbol", "SR0"))

    if not args.skip_cross:
        for code, rel in (data_cfg.get("cross_daily") or {}).items():
            path = project_path(rel)
            if not path.exists():
                save_daily_csv(load_daily_csv(path), path)
            _, cinfo = refresh_daily(code, path, lookback, end_date=args.end)
            report[f"cross_{code}"] = cinfo

    if not args.skip_intraday:
        ipath = project_path(data_cfg["intraday_5m_csv"])
        _, iinfo = refresh_5m(cfg.get("symbol", "SR0"), ipath)
        report["intraday_5m"] = iinfo

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
