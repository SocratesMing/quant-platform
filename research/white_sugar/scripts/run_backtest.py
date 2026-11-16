"""全模型回测脚本：逐个模型跑逐日回测，输出 ``output/backtest/``。

用法::

    python scripts/run_backtest.py                 # 刷新数据（按 config）+ 全部模型回测
    python scripts/run_backtest.py --no-refresh    # 只用本地缓存
    python scripts/run_backtest.py --models trend,swing --no-refresh
    python scripts/run_backtest.py --no-ensemble --no-refresh

输出结构::

    output/backtest/
    ├── metrics.json          # 全模型指标缓存（sm.daily 读取，用于日报主表的 OOS 指标）
    ├── summary.csv           # 多模型 × 多区间指标汇总表（UTF-8）
    ├── summary.xlsx          # 同一张汇总表（带格式，便于直接查看）
    ├── buy_and_hold.json     # 基准：1 手买入并持有
    └── <model_key>/
        ├── metrics.json      # 单模型：全样本 / 样本内 / 样本外指标
        ├── trades.csv        # 逐笔交易（direction/entry_date/.../pnl/fees）
        └── equity.csv        # 逐日权益与回撤（date/.../target/position/equity/peak/drawdown）

``output/backtest/metrics.json`` 结构（sm.daily.load_metrics_cache 读取，口径与
``sm.evaluate.equity_metrics`` / report.py 完全一致）::

    {
      "generated_at": "2026-11-06T14:45:00+08:00",
      "symbol": "SR0",
      "spec": {multiplier, tick_size, fee_rate_side, ..., capital, lots},
      "periods": {"全样本": [start, null], "样本内": [start, is_end], "样本外": [oos_start, null]},
      "models": {
        "trend": {
          "model_key": "trend",
          "display_name": "趋势模型",
          "family": "趋势",
          "periods": {
            "全样本": {equity_metrics 全字段},
            "样本内": {...},
            "样本外": {...}
          },
          "trades": 42,
          "skipped_entries": 0,
          "margin_calls": 0
        }
      },
      "warnings": [...]
    }

评估区间来自 config.yaml：``evaluation.start / is_end / oos_start``。
回测口径见 ``sm.backtest``：T 日收盘信号 → T+1 开盘成交、1 手 / 5 万本金、
手续费 1e-6/边、滑点 0.5 跳、保证金 7%、不模拟盘中触价止损。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sm import data as D  # noqa: E402
from sm import daily as daily_mod  # noqa: E402
from sm.backtest import FuturesSpec, buy_and_hold, run_backtest  # noqa: E402
from sm.config import get, load_config, project_path  # noqa: E402
from sm.evaluate import equity_metrics, summarize  # noqa: E402

LOG = logging.getLogger("run_backtest")

EQUITY_COLS = ["date", "open", "high", "low", "close", "target", "position", "equity", "peak", "drawdown"]


def resolve_backtest_dir(cfg: Mapping[str, Any], output_dir: str | Path | None = None) -> Path:
    base = Path(output_dir) if output_dir else project_path(get(cfg, "report.output_dir", "output"))
    path = base / "backtest"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    text = json.dumps(daily_mod._json_safe(dict(payload)), ensure_ascii=False, indent=2, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8")


def _write_summary_xlsx(summary: pd.DataFrame, path: Path) -> None:
    """把汇总表写成带表头样式的 xlsx（不引入额外依赖，openpyxl 已在环境中）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "回测汇总"
    ws.append(list(summary.columns))
    header_fill = PatternFill("solid", fgColor="1F4E79")
    for col in range(1, len(summary.columns) + 1):
        cell = ws.cell(row=1, column=col)
        cell.fill = header_fill
        cell.font = Font(name="微软雅黑", bold=True, color="FFFFFF", size=10)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for _, row in summary.iterrows():
        values = []
        for value in row.tolist():
            if isinstance(value, float):
                values.append(round(value, 6))
            else:
                values.append(value)
        ws.append(values)
    for col in range(1, len(summary.columns) + 1):
        letter = get_column_letter(col)
        longest = len(str(summary.columns[col - 1]))
        for _, row in summary.iterrows():
            longest = max(longest, len(str(row.iloc[col - 1])))
        ws.column_dimensions[letter].width = max(11, min(28, longest * 1.1 + 3))
    ws.freeze_panes = "B2"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def run_backtest_all(
    cfg: Mapping[str, Any] | None = None,
    *,
    data: Mapping[str, Any] | None = None,
    refresh: bool | None = None,
    models: Mapping[str, Any] | None = None,
    include_ensemble: bool = True,
    model_keys: Sequence[str] | None = None,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """对全部模型执行回测并落盘，返回 ``{paths, summary, metrics, warnings}``。"""
    cfg = cfg or load_config()
    generated_at = daily_mod._now_iso()
    bt_dir = resolve_backtest_dir(cfg, output_dir)
    warnings: list[str] = []

    if data is None:
        data = D.load_all(cfg, refresh=bool(False if refresh is False else get(cfg, "data.refresh_on_daily_run", True)), intraday=False)
    df = data.get("daily")
    if df is None or len(df) == 0:
        raise RuntimeError("日线数据为空：请先运行 scripts/refresh_data.py 或 build_continuous.py")
    LOG.info("回测行情：%s ~ %s，共 %d 根", df["date"].iloc[0], df["date"].iloc[-1], len(df))

    pipeline_models, model_warnings = daily_mod.build_pipeline_models(
        cfg, models=models, include_ensemble=include_ensemble, model_keys=model_keys
    )
    warnings += model_warnings
    if not pipeline_models:
        warnings.append("没有可用模型：模型模块可能尚未就绪，回测为空")
        LOG.warning("没有可用模型，回测为空")

    spec = FuturesSpec.from_config(dict(cfg))
    periods = daily_mod._metric_periods(cfg)
    results: dict[str, Any] = {}
    models_payload: dict[str, Any] = {}

    for key, model in pipeline_models.items():
        LOG.info("回测模型 %s（%s）...", key, model.display_name)
        try:
            out = model.run(df)
            result = run_backtest(df, out["target"], spec, name=key)
        except Exception as exc:  # noqa: BLE001 - 单模型失败跳过，不阻塞汇总
            warnings.append(f"模型 {key} 回测失败：{type(exc).__name__}: {exc}")
            LOG.exception("模型 %s 回测失败", key)
            continue
        period_metrics = {
            name: equity_metrics(result, start=start, end=end) for name, (start, end) in periods.items()
        }
        entry = {
            "model_key": key,
            "display_name": model.display_name,
            "family": model.family,
            "periods": period_metrics,
            "trades": int(len(result.trades)),
            "skipped_entries": int(result.skipped_entries),
            "margin_calls": int(result.margin_calls),
            "meta": dict(result.meta),
        }
        model_dir = bt_dir / key
        model_dir.mkdir(parents=True, exist_ok=True)
        _write_json(
            model_dir / "metrics.json",
            {**entry, "generated_at": generated_at, "spec": asdict(spec)},
        )
        result.trades.to_csv(model_dir / "trades.csv", index=False, encoding="utf-8-sig")
        result.daily[EQUITY_COLS].to_csv(
            model_dir / "equity.csv", index=False, encoding="utf-8-sig", float_format="%.4f"
        )
        results[key] = result
        models_payload[key] = entry

    # 基准：1 手买入持有
    bh_metrics: dict[str, Any] = {}
    if len(df):
        bh = buy_and_hold(df, spec)
        bh_metrics = {
            "model_key": "buy_and_hold",
            "display_name": "买入持有（基准）",
            "family": "基准",
            "periods": {name: equity_metrics(bh, start=s, end=e) for name, (s, e) in periods.items()},
            "trades": int(len(bh.trades)),
        }
        results.setdefault("buy_and_hold", bh)
        _write_json(bt_dir / "buy_and_hold.json", {**bh_metrics, "generated_at": generated_at})

    # 汇总表（只在有模型时生成；benchmark 单独成表）
    summary_df = pd.DataFrame()
    if models_payload:
        summary_df = summarize(
            {k: v for k, v in results.items() if k in models_payload}, spec, periods=periods
        )
        named = {k: v for k, v in models_payload.items()}
        summary_df.insert(1, "display_name", [named[k]["display_name"] for k in summary_df["model"]])
        summary_df.insert(2, "family", [named[k]["family"] for k in summary_df["model"]])
        summary_df.to_csv(bt_dir / "summary.csv", index=False, encoding="utf-8")
        _write_summary_xlsx(summary_df, bt_dir / "summary.xlsx")

    metrics_path = bt_dir / "metrics.json"
    _write_json(
        metrics_path,
        {
            "generated_at": generated_at,
            "symbol": str(cfg.get("symbol", "SR0")),
            "spec": asdict(spec),
            "periods": {name: list(bounds) for name, bounds in periods.items()},
            "models": models_payload,
            "warnings": warnings,
        },
    )

    paths = {
        "dir": str(bt_dir),
        "metrics_json": str(metrics_path),
        "summary_csv": str(bt_dir / "summary.csv") if len(summary_df) else None,
        "summary_xlsx": str(bt_dir / "summary.xlsx") if len(summary_df) else None,
        "buy_and_hold_json": str(bt_dir / "buy_and_hold.json") if bh_metrics else None,
    }
    return {
        "paths": paths,
        "summary": summary_df,
        "metrics": models_payload,
        "benchmark": bh_metrics,
        "warnings": warnings,
    }


def _print_summary(result: Mapping[str, Any]) -> None:
    summary = result.get("summary")
    print("")
    print("=" * 92)
    print("全模型回测汇总（样本外 OOS：2023-01-02 ~ 最新）")
    print("-" * 92)
    if summary is not None and len(summary):
        header = f"{'模型':<14}{'类型':<8}{'样本外年化':>12}{'最大回撤':>12}{'夏普':>9}{'卡玛':>8}{'交易次数':>8}"
        print(header)
        for _, row in summary.iterrows():
            print(
                f"{str(row.get('display_name', row['model']))[:12]:<14}"
                f"{str(row.get('family', '—')):<8}"
                f"{_pct(row.get('样本外_ann')):>12}"
                f"{_pct(row.get('样本外_mdd')):>12}"
                f"{_num(row.get('样本外_sharpe')):>9}"
                f"{_num(row.get('样本外_calmar')):>8}"
                f"{int(row.get('样本外_trades') or 0):>8}"
            )
    else:
        print("（没有模型可回测）")
    print("-" * 92)
    paths = result.get("paths") or {}
    print(f"输出目录：{paths.get('dir')}")
    print(f"指标缓存：{paths.get('metrics_json')}")
    if paths.get("summary_csv"):
        print(f"汇总表  ：{paths.get('summary_csv')} / {paths.get('summary_xlsx')}")
    for warning in result.get("warnings") or []:
        print(f"[warning] {warning}")
    print("=" * 92)


def _pct(value: Any) -> str:
    try:
        return f"{float(value) * 100:.1f}%"
    except (TypeError, ValueError):
        return "—"


def _num(value: Any, nd: int = 2) -> str:
    try:
        return f"{float(value):.{nd}f}"
    except (TypeError, ValueError):
        return "—"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="白糖多模型全量回测：逐模型输出 metrics.json / trades.csv / equity.csv + 汇总表",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python scripts/run_backtest.py --no-refresh\n"
            "  python scripts/run_backtest.py --models trend,swing,oscillation --no-refresh\n"
            "  python scripts/run_backtest.py --no-ensemble --no-refresh"
        ),
    )
    parser.add_argument("--no-refresh", action="store_true", help="不刷新远程行情，只用本地缓存")
    parser.add_argument("--models", default=None, help="只回测指定模型，逗号分隔（如 trend,swing,ensemble）")
    parser.add_argument("--no-ensemble", action="store_true", help="跳过综合信号 ensemble")
    parser.add_argument("--output-dir", default=None, help="输出根目录（默认 config.report.output_dir=output）")
    parser.add_argument("--quiet", action="store_true", help="只输出 warning 及以上日志")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    cfg = load_config()
    model_keys = [k.strip() for k in args.models.split(",") if k.strip()] if args.models else None
    try:
        result = run_backtest_all(
            cfg,
            refresh=False if args.no_refresh else None,
            model_keys=model_keys,
            include_ensemble=not args.no_ensemble,
            output_dir=args.output_dir,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[error] 回测失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    _print_summary(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
