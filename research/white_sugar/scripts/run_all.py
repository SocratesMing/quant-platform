"""一键串联：刷新行情 → 全模型回测 → 每日信号 + 中文日报。

用法::

    python scripts/run_all.py                      # 刷新 → 回测 → 日报（默认今天 14:45 盘中预览）
    python scripts/run_all.py --no-refresh         # 全离线（本地缓存）
    python scripts/run_all.py --date 2026-11-05    # 复盘指定交易日
    python scripts/run_all.py --no-backtest        # 跳过回测（日报指标从已有 metrics.json 读）
    python scripts/run_all.py --no-report          # 只跑信号落盘
    python scripts/run_all.py --models trend,swing,oscillation,ensemble

说明：
    - 数据只加载一次，回测与日报共用同一份行情，避免重复刷新 / 口径漂移；
    - 回测先把 ``output/backtest/metrics.json`` 写好，日报主表的样本外指标直接读该缓存；
    - 任一阶段失败会打印错误并以非 0 退出码结束。
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "src", ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

# Windows 默认控制台编码为 GBK，统一转 UTF-8，避免箭头/emoji 触发 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass

import run_backtest as backtest_runner  # noqa: E402  (scripts/run_backtest.py)
from sm import daily as daily_mod  # noqa: E402
from sm.config import load_config  # noqa: E402

LOG = logging.getLogger("run_all")


def _step(title: str) -> float:
    print("")
    print("=" * 78)
    print(f">> {title}")
    print("=" * 78)
    return time.time()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="白糖多模型系统一键流水线：刷新 → 全模型回测 → 每日信号 / 日报",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python scripts/run_all.py --no-refresh\n"
            "  python scripts/run_all.py --date 2026-11-05 --no-refresh\n"
            "  python scripts/run_all.py --no-backtest --no-refresh"
        ),
    )
    parser.add_argument("--date", default=None, help="信号交易日 YYYY-MM-DD（默认今天 / 最近交易日）")
    parser.add_argument("--at", default=None, help="盘中 5 分钟线截断时点 HH:MM（默认 14:45）")
    parser.add_argument("--no-refresh", action="store_true", help="不刷新远程行情，只用本地缓存")
    parser.add_argument("--intraday", action="store_true", help="强制用 5 分钟线做盘中预览（历史回放）")
    parser.add_argument("--no-report", action="store_true", help="不生成日报（只落盘信号）")
    parser.add_argument("--no-backtest", action="store_true", help="跳过全模型回测步骤")
    parser.add_argument("--models", default=None, help="只运行指定模型，逗号分隔（如 trend,swing,ensemble）")
    parser.add_argument("--output-dir", default=None, help="输出根目录（默认 output）")
    parser.add_argument("--quiet", action="store_true", help="只输出 warning 及以上日志")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    cfg = load_config()
    model_keys = [k.strip() for k in args.models.split(",") if k.strip()] if args.models else None
    refresh = False if args.no_refresh else None
    started = time.time()

    # ---------------------------------------------------------------- 1) 刷新
    t = _step("1/3 刷新 / 加载行情")
    try:
        data = daily_mod.load_market_data(
            cfg,
            refresh=refresh,
            refresh_intraday=False if refresh is False else None,
            intraday=True,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[error] 行情加载失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    daily_df = data.get("daily")
    intraday_df = data.get("intraday")
    intraday_rows = len(intraday_df) if intraday_df is not None else 0
    print(
        f"日线 {len(daily_df)} 行（{daily_df['date'].iloc[0]} ~ {daily_df['date'].iloc[-1]}），"
        f"5 分钟线 {intraday_rows} 行"
    )
    print(f"耗时 {time.time() - t:.1f} 秒")
    for name, info in (data.get("refresh") or {}).items():
        if isinstance(info, Mapping) and info.get("error"):
            print(f"[warning] 刷新 {name} 失败，使用本地缓存：{info['error']}")

    # ---------------------------------------------------------------- 2) 回测
    backtest_result: dict[str, Any] | None = None
    if args.no_backtest:
        print("")
        print("（--no-backtest：跳过全模型回测，日报指标读取已有 output/backtest/metrics.json）")
    else:
        t = _step("2/3 全模型回测")
        try:
            backtest_result = backtest_runner.run_backtest_all(
                cfg,
                data=data,
                models=None,
                include_ensemble=True,
                model_keys=model_keys,
                output_dir=args.output_dir,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[error] 回测失败：{type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        backtest_runner._print_summary(backtest_result)
        print(f"耗时 {time.time() - t:.1f} 秒")

    # ---------------------------------------------------------------- 3) 日报
    t = _step("3/3 每日信号 + 中文日报")
    try:
        result = daily_mod.run_daily(
            cfg,
            data=data,
            session_date=args.date,
            at=args.at,
            refresh=False,
            use_intraday=True if args.intraday else None,
            model_keys=model_keys,
            generate_report=not args.no_report,
            with_metrics=True,
            output_dir=args.output_dir,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[error] 每日信号 / 日报失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    daily_mod._print_summary(result)
    print(f"耗时 {time.time() - t:.1f} 秒")

    print("")
    print("=" * 78)
    print(f"全部完成，总耗时 {time.time() - started:.1f} 秒")
    print(f"回测输出：{Path(args.output_dir or ROOT / 'output') / 'backtest'}")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
