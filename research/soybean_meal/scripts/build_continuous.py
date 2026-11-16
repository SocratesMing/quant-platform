"""构建豆粕后复权主连合约（首次运行需下载 ~26 个真实合约日线）。

用法::

    python scripts/build_continuous.py
    python scripts/build_continuous.py --start 2018-05-16
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sm.config import load_config, project_path  # noqa: E402
from sm.continuous import build_continuous  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="用真实合约构建豆粕后复权主连")
    ap.add_argument("--start", default="2018-05-16", help="起始日期")
    ap.add_argument("--refresh", action="store_true", help="强制刷新全部合约缓存")
    args = ap.parse_args()
    cfg = load_config()
    data_cfg = cfg["data"]
    cont, summary = build_continuous(
        project_path(data_cfg["contract_cache_dir"]),
        project_path(data_cfg["continuous_csv"]),
        project_path(data_cfg["rolls_csv"]),
        start_date=args.start,
        refresh_live=args.refresh,
        adjust_mode=data_cfg.get("adjust_mode", "difference"),
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(cont.tail(3).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
