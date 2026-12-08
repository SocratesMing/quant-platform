"""构建生猪后复权主连，并缓存 LH0 原始主连（对照 / 基准）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lh.continuous import build_continuous  # noqa: E402
from lh.data import fetch_sina_main, save_daily_csv  # noqa: E402


def main() -> None:
    raw = fetch_sina_main("LH0")
    save_daily_csv(raw, ROOT / "data" / "raw" / "LH0_daily.csv")
    print(f"LH0 原始主连：{len(raw)} 行 {raw['date'].iloc[0]} ~ {raw['date'].iloc[-1]}")

    cont, summary = build_continuous(
        cache_dir=ROOT / "data" / "raw" / "contracts",
        out_csv=ROOT / "data" / "raw" / "LH_continuous.csv",
        rolls_csv=ROOT / "data" / "raw" / "LH_rolls.csv",
        start_date="2021-02-01",
        # 日常刷新：只重新拉取最近仍在交易的合约，历史合约用缓存
        refresh_live=True,
        adjust_mode="ratio",
    )
    print("连续合约摘要：", summary)
    print(cont.tail(5).to_string(index=False))


if __name__ == "__main__":
    main()
