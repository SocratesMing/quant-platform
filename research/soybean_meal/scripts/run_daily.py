"""CLI：每日信号流水线 + 中文日报（详细参数见 ``sm.daily.build_arg_parser``）。

用法::

    python scripts/run_daily.py                        # 刷新行情 + 今日 14:45 盘中信号 + 日报
    python scripts/run_daily.py --no-refresh           # 离线 / 复盘
    python scripts/run_daily.py --date 2026-11-05      # 指定交易日
    python scripts/run_daily.py --at 14:30 --intraday  # 指定盘中切点并强制 5 分钟线回放
    python scripts/run_daily.py --no-report            # 只落盘信号，不出日报
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sm.daily import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
