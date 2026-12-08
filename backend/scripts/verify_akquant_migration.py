"""Freeze and verify the AKQuant strategy-format migration.

The platform historically used ``PARAMS`` plus ``generate_signals`` /
``generate_weights`` / ``generate_portfolio_weights``.  The migration keeps the
same deterministic signal logic behind an AKQuant ``Strategy`` class and keeps
the domestic execution engine unchanged.  That makes the acceptance criteria
explicit:

1. signal or target-weight series are byte-for-byte equivalent;
2. the same engine, bars, costs and parameters produce identical metrics,
   equity curves and closed trades.

Run from ``backend/``:

    .venv/Scripts/python.exe scripts/verify_akquant_migration.py baseline
    .venv/Scripts/python.exe scripts/verify_akquant_migration.py verify
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

import akquant as aq
import numpy as np
import pandas as pd

from app.schemas.market import MarketKey, Period
from app.services.backtest.engine import (
    BacktestConfig,
    DomesticEventEngine,
    FastVectorEngine,
    periods_per_year,
)
from app.services.backtest.portfolio_engine import PortfolioEventEngine
from app.services.strategy.runtime import strategy_runtime
from app.services.strategy.templates import TEMPLATES

BACKEND = Path(__file__).resolve().parents[1]
STRATEGY_ROOT = BACKEND / "data" / "strategies"
OUTPUT = BACKEND / "tests" / "fixtures" / "akquant_migration_baseline.json"
REPORT = BACKEND / "tests" / "fixtures" / "akquant_migration_verify.json"
NATIVE_REPORT = BACKEND / "tests" / "fixtures" / "akquant_native_smoke.json"


def _frame(seed: int, length: int = 420, start: float = 20.0) -> pd.DataFrame:
    """Build deterministic OHLCV with trend, range and volatility regimes."""
    rng = np.random.default_rng(seed)
    x = np.arange(length, dtype=float)
    drift = 0.00035 * np.sin(x / 31.0) + 0.0002 * np.cos(x / 83.0)
    shocks = rng.normal(0.0, 0.012, length)
    close = start * np.exp(np.cumsum(drift + shocks))
    overnight = rng.normal(0.0, 0.0025, length)
    open_ = np.r_[close[0], close[:-1]] * np.exp(overnight)
    spread = close * (0.005 + rng.uniform(0.0, 0.008, length))
    high = np.maximum(open_, close) + spread
    low = np.maximum(0.01, np.minimum(open_, close) - spread)
    volume = (80_000 + rng.integers(20_000, 180_000, length)).astype(float)
    amount = volume * (high + low + close) / 3.0
    dates = pd.bdate_range("2022-01-03", periods=length)
    return pd.DataFrame(
        {
            "time": dates.strftime("%Y-%m-%dT15:00"),
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "amount": amount,
            "open_interest": volume * 0.3,
        }
    )


def _portfolio_inputs() -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    frames = {
        "600519": _frame(11, start=90.0),
        "000001": _frame(23, start=16.0),
        "510300": _frame(37, start=4.2),
    }
    market = _frame(53, start=3800.0, length=len(next(iter(frames.values()))))
    return frames, market


def _stable_hash(values: Any) -> str:
    if isinstance(values, (pd.DataFrame, pd.Series)):
        payload = values.to_numpy(dtype="float64").round(12).tolist()
    else:
        payload = list(map(float, values))
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _result_payload(result: Any) -> dict[str, Any]:
    """Keep only deterministic result fields."""
    return {
        "status": result.status,
        "engine": result.engine,
        "metrics": result.metrics.model_dump(mode="json"),
        "equity_curve": [item.model_dump(mode="json") for item in result.equity_curve],
        "trades": [item.model_dump(mode="json") for item in result.trades],
        "error": result.error,
    }


def _strategy_config(meta: dict[str, Any]) -> BacktestConfig:
    market = MarketKey(str(meta.get("market") or "a_share"))
    symbol = str(meta.get("symbol") or ("RB0" if market is MarketKey.FUTURES else "600519"))
    # One legacy workspace labels a stock name as a futures symbol.  The signal
    # logic is symbol-agnostic, so use a deterministic supported contract only
    # for the execution baseline.
    if market is MarketKey.FUTURES and not re.match(r"^[A-Za-z]+", symbol):
        symbol = "RB0"
    return BacktestConfig(
        market=market,
        symbol=symbol,
        period=Period(str(meta.get("period") or "1d")),
        initial_capital=1_000_000.0,
        commission_rate=0.0003 if market is MarketKey.A_SHARE else 0.0001,
        min_commission=5.0 if market is MarketKey.A_SHARE else 0.0,
        slippage_bps=1.0,
        stamp_duty=0.0005 if market is MarketKey.A_SHARE else 0.0,
        position_pct=0.95,
        allow_short=market is MarketKey.FUTURES,
        periods_per_year=periods_per_year(Period(str(meta.get("period") or "1d"))),
        name=str(meta.get("name") or symbol),
        params=dict(meta.get("params") or {}),
    )


def _evaluate(code: str, meta: dict[str, Any]) -> dict[str, Any]:
    namespace = strategy_runtime.load(code)
    params = dict(meta.get("params") or {})
    merged = {**strategy_runtime.default_params(namespace.param_specs), **params}

    if callable(namespace.globals.get("generate_portfolio_weights")):
        frames, market = _portfolio_inputs()
        weights, namespace = strategy_runtime.generate_portfolio_weights(code, frames, market, params)
        config = _strategy_config(meta)
        result = PortfolioEventEngine().run(
            frames,
            market,
            weights,
            {symbol: {"name": symbol, "sector": "测试"} for symbol in frames},
            config,
        )
        return {
            "mode": "portfolio_weights",
            "params": merged,
            "series_hash": _stable_hash(weights),
            "series_shape": list(weights.shape),
            "result": _result_payload(result),
        }

    if callable(namespace.globals.get("generate_weights")):
        frame = _frame(101)
        series, namespace = strategy_runtime.generate_weights(code, frame, params)
        config = _strategy_config(meta)
        result = FastVectorEngine().run(frame, series, config)
        return {
            "mode": "weights",
            "params": merged,
            "series_hash": _stable_hash(series),
            "series": series.round(12).tolist(),
            "result": _result_payload(result),
        }

    frame = _frame(101)
    series, namespace = strategy_runtime.generate_signals(code, frame, params)
    config = _strategy_config(meta)
    if config.market in (MarketKey.A_SHARE, MarketKey.FUTURES):
        result = DomesticEventEngine().run(frame, series, config)
    else:
        result = FastVectorEngine().run(frame, series, config)
    return {
        "mode": "signals",
        "params": merged,
        "series_hash": _stable_hash(series),
        "series": series.round(12).tolist(),
        "result": _result_payload(result),
    }


def _workspace_cases() -> dict[str, tuple[str, dict[str, Any]]]:
    cases: dict[str, tuple[str, dict[str, Any]]] = {}
    for path in sorted(STRATEGY_ROOT.glob("*/strategy.py")):
        meta_path = path.with_name("meta.json")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        cases[f"workspace/{path.parent.name}"] = (
            path.read_text(encoding="utf-8"),
            meta,
        )
    return cases


def _template_cases() -> dict[str, tuple[str, dict[str, Any]]]:
    cases: dict[str, tuple[str, dict[str, Any]]] = {}
    for key, item in TEMPLATES.items():
        cases[f"template/{key}"] = (
            str(item["code"]),
            {
                "name": item["name"],
                "market": item["market"],
                "symbol": item["symbol"],
                "period": item["period"],
                "params": {},
            },
        )
    return cases


def _all_cases(*, include_workspace: bool = True) -> dict[str, tuple[str, dict[str, Any]]]:
    templates = _template_cases()
    if not include_workspace:
        return templates
    return {**_workspace_cases(), **templates}


def _normalized(value: Any) -> Any:
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
    if isinstance(value, dict):
        return {key: _normalized(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalized(item) for item in value]
    return value


def create_baseline() -> None:
    snapshot: dict[str, Any] = {
        "schema_version": 1,
        "description": "Pre-AKQuant migration deterministic signal and result baseline",
        "cases": {},
    }
    for key, (code, meta) in _all_cases().items():
        payload = _evaluate(code, meta)
        payload["code_sha256"] = hashlib.sha256(code.encode()).hexdigest()
        snapshot["cases"][key] = _normalized(payload)
        print(
            f"baseline {key}: {payload['mode']} "
            f"signals={payload['series_hash'][:12]} "
            f"return={payload['result']['metrics']['total_return']:.6f}"
        )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {OUTPUT}")


def verify(
    *,
    include_workspace: bool = True,
    report_path: Path | None = None,
    raise_on_failure: bool = True,
) -> dict[str, Any]:
    """Compare current strategy results with the frozen baseline.

    ``include_workspace=False`` only checks built-in templates.  Workspace
    strategies live under the local, git-ignored ``backend/data/strategies``
    directory, so CI and clean checkouts can verify the deterministic template
    contract while a developer machine can still run the full local check.
    """
    baseline = json.loads(OUTPUT.read_text(encoding="utf-8"))
    current_cases = _all_cases(include_workspace=include_workspace)
    expected_cases = dict(baseline["cases"])
    if not include_workspace:
        expected_cases = {key: value for key, value in expected_cases.items() if key.startswith("template/")}
    missing = sorted(set(expected_cases) - set(current_cases))
    extra = sorted(set(current_cases) - set(expected_cases))
    failures: list[dict[str, Any]] = []
    report: dict[str, Any] = {
        "schema_version": 1,
        "scope": "all" if include_workspace else "templates",
        "expected_cases": len(expected_cases),
        "current_cases": len(current_cases),
        "missing": missing,
        "extra": extra,
        "passed": 0,
        "failed": 0,
        "cases": {},
    }

    for key in sorted(set(expected_cases) & set(current_cases)):
        expected = expected_cases[key]
        actual = _normalized(_evaluate(*current_cases[key]))
        checks = {
            "mode": actual["mode"] == expected["mode"],
            "params": actual["params"] == expected["params"],
            "series_hash": actual["series_hash"] == expected["series_hash"],
            "result": actual["result"] == expected["result"],
        }
        ok = all(checks.values())
        report["cases"][key] = {"ok": ok, "checks": checks}
        if ok:
            report["passed"] += 1
            print(f"PASS {key}")
        else:
            report["failed"] += 1
            failures.append({"case": key, "checks": checks})
            print(f"FAIL {key}: " + ", ".join(name for name, passed in checks.items() if not passed))

    report["missing"] = missing
    report["extra"] = extra
    if missing or extra:
        report["failed"] += 1
    target = report_path or REPORT
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"verified {report['passed']} / {report['expected_cases']} cases; "
        f"failures={len(failures) + (1 if missing or extra else 0)}"
    )
    print(f"wrote {target}")
    if raise_on_failure and (failures or missing or extra):
        raise SystemExit(1)
    return report


def native_smoke() -> None:
    """Run each unique migrated strategy through AKQuant's native engine."""
    unique: dict[str, Path] = {}
    for path in sorted(STRATEGY_ROOT.glob("*/strategy.py")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        unique.setdefault(digest, path)

    report: dict[str, Any] = {
        "schema_version": 1,
        "akquant_version": aq.__version__,
        "unique_strategies": len(unique),
        "passed": 0,
        "failed": 0,
        "cases": {},
    }
    for path in unique.values():
        code = path.read_text(encoding="utf-8")
        namespace = strategy_runtime.load(code)
        strategy_cls = namespace.strategy_cls
        if strategy_cls is None:
            raise RuntimeError(f"{path} 未发现 AKQuant Strategy 类")
        mode = (
            "portfolio"
            if callable(getattr(strategy_cls, "evaluate_portfolio_weights", None))
            else "weights"
            if callable(getattr(strategy_cls, "evaluate_weights", None))
            else "signals"
        )
        try:
            if mode == "portfolio":
                frames: dict[str, pd.DataFrame] = {}
                for index, (symbol, start) in enumerate(
                    (("600519", 90.0), ("000001", 16.0), ("510300", 4.2))
                ):
                    frame = _frame(100 + index, length=90, start=start)
                    frame["symbol"] = symbol
                    frame["date"] = frame["time"]
                    frames[symbol] = frame
                result = aq.run_backtest(
                    data=frames,
                    strategy=strategy_cls,
                    symbols=list(frames),
                    freq="1d",
                    initial_cash=1_000_000,
                    lot_size=100,
                    commission_rate=0.0003,
                    min_commission=5,
                    stamp_tax_rate=0.0005,
                    broker_profile="cn_stock_t1_low_fee",
                    strict_strategy_params=False,
                    show_progress=False,
                )
            else:
                frame = _frame(100, length=90, start=20.0)
                frame["symbol"] = "600519"
                frame["date"] = frame["time"]
                result = aq.run_backtest(
                    data=frame,
                    strategy=strategy_cls,
                    symbols="600519",
                    freq="1d",
                    initial_cash=1_000_000,
                    lot_size=100,
                    commission_rate=0.0003,
                    min_commission=5,
                    stamp_tax_rate=0.0005,
                    broker_profile="cn_stock_t1_low_fee",
                    strict_strategy_params=False,
                    show_progress=False,
                )
            end_value = float(result.metrics_df.loc["end_market_value", "value"])
            report["cases"][str(path.relative_to(STRATEGY_ROOT))] = {
                "ok": True,
                "mode": mode,
                "orders": len(result.orders),
                "trades": len(result.trades),
                "end_market_value": end_value,
            }
            report["passed"] += 1
            print(f"PASS native {mode} {path.parent.name}: orders={len(result.orders)}")
        except Exception as exc:  # noqa: BLE001 - record and continue other strategies
            report["failed"] += 1
            report["cases"][str(path.relative_to(STRATEGY_ROOT))] = {
                "ok": False,
                "mode": mode,
                "error": f"{type(exc).__name__}: {exc}",
            }
            print(f"FAIL native {mode} {path.parent.name}: {exc}")

    NATIVE_REPORT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"native smoke {report['passed']} / {report['unique_strategies']}; failures={report['failed']}")
    if report["failed"]:
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("baseline", "verify", "native-smoke"))
    args = parser.parse_args()
    if args.command == "baseline":
        create_baseline()
    elif args.command == "verify":
        verify()
    else:
        native_smoke()


if __name__ == "__main__":
    main()
