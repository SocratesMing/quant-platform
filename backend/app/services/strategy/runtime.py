"""策略沙箱：校验、加载、执行用户策略代码并产出交易信号。

安全边界说明：
- 使用受限内建函数白名单执行 `exec`，禁用 import 之外的常见逃逸入口；
- 每个策略在独立命名空间执行，禁止写入全局状态；
- 代码长度与单次执行时间均有限制（settings 中可配）。

这是一层「工程级」隔离，不是强安全沙箱。生产环境运行不可信代码时，
应把执行放到独立容器 / 子进程，并以只读方式挂载工作目录。
"""

from __future__ import annotations

import builtins
import math
import time
import traceback
import typing
from dataclasses import dataclass, field
from typing import Any

import akquant as aq
import numpy as np
import pandas as pd
import talib

from app.core.config import settings
from app.core.logging import logger
from app.schemas.backtest import EquityPoint
from app.schemas.strategy import DebugSignal, ParamSpec

ALLOWED_BUILTINS: dict[str, Any] = {
    name: getattr(builtins, name)
    for name in (
        "abs",
        "all",
        "any",
        "bool",
        "callable",
        "classmethod",
        "dict",
        "divmod",
        "enumerate",
        "float",
        "getattr",
        "hasattr",
        "int",
        "isinstance",
        "issubclass",
        "len",
        "list",
        "map",
        "max",
        "min",
        "next",
        "object",
        "pow",
        "print",
        "property",
        "range",
        "reversed",
        "round",
        "set",
        "slice",
        "sorted",
        "staticmethod",
        "str",
        "sum",
        "super",
        "tuple",
        "type",
        "zip",
        "Exception",
        "ValueError",
        "TypeError",
        "ZeroDivisionError",
        "KeyError",
        "IndexError",
        "RuntimeError",
        "__build_class__",
    )
}

ALLOWED_IMPORT_MODULES: dict[str, Any] = {
    "akquant": aq,
    "math": math,
    "numpy": np,
    "pandas": pd,
    "talib": talib,
    "typing": typing,
}


def _safe_import(
    name: str,
    globals_: dict[str, Any] | None = None,
    locals_: dict[str, Any] | None = None,
    fromlist: tuple[str, ...] = (),
    level: int = 0,
) -> Any:
    """Allow only the data/strategy packages explicitly available in the sandbox."""
    del globals_, locals_, fromlist
    if level:
        raise ImportError("策略沙箱不允许相对导入")
    root = name.split(".", 1)[0]
    module = ALLOWED_IMPORT_MODULES.get(root)
    if module is None:
        raise ImportError(f"策略沙箱不允许导入模块：{name}")
    return module


class StrategyError(RuntimeError):
    """策略代码错误，携带可读的错误清单。"""

    def __init__(self, message: str, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or [message]


@dataclass
class StrategyNamespace:
    """一次策略执行所需的上下文。"""

    code: str
    globals: dict[str, Any] = field(default_factory=dict)
    param_specs: list[ParamSpec] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)
    strategy_cls: type[aq.Strategy] | None = None


def _safe_print_factory(sink: list[str]):
    def _print(*args: Any, **_kwargs: Any) -> None:
        text = " ".join(str(item) for item in args)
        if len(sink) < 200:
            sink.append(text)

    return _print


class StrategyRuntime:
    """策略代码的编译与执行。"""

    def __init__(self) -> None:
        self.namespace_cache: dict[str, StrategyNamespace] = {}

    # -------------------------------------------------------------- 校验 / 编译
    def load(self, code: str, *, use_cache: bool = False) -> StrategyNamespace:
        if not code or not code.strip():
            raise StrategyError("策略代码为空")
        if len(code.encode("utf-8")) > settings.strategy_max_code_bytes:
            raise StrategyError("策略代码超出长度限制")
        if use_cache:
            cached = self.namespace_cache.get(code)
            if cached is not None:
                return cached

        sink: list[str] = []
        sandbox_globals: dict[str, Any] = {
            "__builtins__": {
                **ALLOWED_BUILTINS,
                "__import__": _safe_import,
                "print": _safe_print_factory(sink),
            },
            "__name__": "<strategy>",
            "__import__": _safe_import,
            "aq": aq,
            "akquant": aq,
            "Bar": aq.Bar,
            "BoolParam": aq.BoolParam,
            "ChoiceParam": aq.ChoiceParam,
            "FloatParam": aq.FloatParam,
            "IntParam": aq.IntParam,
            "Strategy": aq.Strategy,
            "np": np,
            "numpy": np,
            "pd": pd,
            "pandas": pd,
            "talib": talib,
            "math": math,
        }
        try:
            compiled = compile(code, "<strategy>", "exec")
            exec(compiled, sandbox_globals)  # noqa: S102 - 受限命名空间，见模块 docstring
        except SyntaxError as exc:
            raise StrategyError(
                f"语法错误：第 {exc.lineno} 行 {exc.msg}", [f"L{exc.lineno}: {exc.msg}"]
            ) from exc
        except Exception as exc:  # noqa: BLE001
            logger.warning("策略加载失败：{}", exc)
            raise StrategyError(f"加载失败：{exc}", [traceback.format_exc(limit=3)]) from exc

        strategy_cls = next(
            (
                value
                for value in sandbox_globals.values()
                if isinstance(value, type) and issubclass(value, aq.Strategy) and value is not aq.Strategy
            ),
            None,
        )
        generator = sandbox_globals.get("generate_signals")
        weights_generator = sandbox_globals.get("generate_weights")
        portfolio_generator = sandbox_globals.get("generate_portfolio_weights")
        class_has_signal = strategy_cls is not None and callable(
            getattr(strategy_cls, "evaluate_signals", None)
        )
        class_has_weights = strategy_cls is not None and callable(
            getattr(strategy_cls, "evaluate_weights", None)
        )
        class_has_portfolio = strategy_cls is not None and callable(
            getattr(strategy_cls, "evaluate_portfolio_weights", None)
        )
        if (
            strategy_cls is None
            and not callable(generator)
            and not callable(weights_generator)
            and not callable(portfolio_generator)
        ):
            raise StrategyError(
                "策略必须定义 AKQuant `Strategy` 子类（含 evaluate_signals / "
                "evaluate_weights / evaluate_portfolio_weights），或保留兼容的 "
                "generate_signals / generate_weights / generate_portfolio_weights 函数"
            )
        if strategy_cls is not None and not (class_has_signal or class_has_weights or class_has_portfolio):
            raise StrategyError(
                "AKQuant 策略必须定义 evaluate_signals、evaluate_weights "
                "或 evaluate_portfolio_weights 兼容入口"
            )

        namespace = StrategyNamespace(
            code=code,
            globals=sandbox_globals,
            param_specs=(
                self._extract_strategy_param_specs(strategy_cls)
                if strategy_cls is not None
                else self._extract_param_specs(sandbox_globals.get("PARAMS"))
            ),
            logs=sink,
            strategy_cls=strategy_cls,
        )
        if use_cache:
            self.namespace_cache[code] = namespace
        return namespace

    @staticmethod
    def _extract_param_specs(raw: Any) -> list[ParamSpec]:
        if not isinstance(raw, (list, tuple)):
            return []
        specs: list[ParamSpec] = []
        for item in raw:
            if not isinstance(item, dict) or "name" not in item:
                continue
            try:
                specs.append(ParamSpec(**item))
            except Exception:  # noqa: BLE001 - 单个参数声明有问题不影响其它参数
                continue
        return specs

    @staticmethod
    def _extract_strategy_param_specs(strategy_cls: type[aq.Strategy]) -> list[ParamSpec]:
        """Convert AKQuant inline ParamSpec fields into platform form metadata."""
        model_fields = getattr(getattr(strategy_cls, "__param_model__", None), "model_fields", {})
        specs: list[ParamSpec] = []
        for name, info in model_fields.items():
            annotation = getattr(info, "annotation", float)
            kind = "int" if annotation is int else "bool" if annotation is bool else "float"
            minimum: float | None = None
            maximum: float | None = None
            for constraint in getattr(info, "metadata", ()):
                if hasattr(constraint, "ge"):
                    minimum = float(constraint.ge)
                if hasattr(constraint, "le"):
                    maximum = float(constraint.le)
            choices = list((getattr(info, "json_schema_extra", None) or {}).get("enum", []))
            if choices:
                kind = "enum"
            specs.append(
                ParamSpec(
                    name=name,
                    label=str(getattr(info, "title", None) or name),
                    type=kind,
                    default=getattr(info, "default", None),
                    min=minimum,
                    max=maximum,
                    step=1 if kind == "int" else (0.05 if kind == "float" else None),
                    choices=choices,
                    description=str(getattr(info, "description", None) or ""),
                )
            )
        return specs

    @staticmethod
    def default_params(specs: list[ParamSpec]) -> dict[str, Any]:
        return {spec.name: spec.default for spec in specs if spec.default is not None}

    # -------------------------------------------------------------- 执行
    def generate_signals(
        self,
        code: str,
        frame: pd.DataFrame,
        params: dict[str, Any] | None = None,
        *,
        use_cache: bool = False,
    ) -> tuple[pd.Series, StrategyNamespace]:
        namespace = self.load(code, use_cache=use_cache)
        merged = {**self.default_params(namespace.param_specs), **(params or {})}
        class_method = (
            getattr(namespace.strategy_cls, "evaluate_signals", None)
            if namespace.strategy_cls is not None
            else None
        )
        generator = class_method if callable(class_method) else namespace.globals.get("generate_signals")
        if not callable(generator):
            raise StrategyError("策略没有定义 evaluate_signals 或 generate_signals")
        try:
            raw = generator(frame.copy(), merged)
        except Exception as exc:  # noqa: BLE001
            raise StrategyError(
                f"策略执行出错：{exc}", [line for line in traceback.format_exc().splitlines() if line.strip()]
            ) from exc

        series = self._to_series(raw, frame)
        return series, namespace

    def generate_portfolio_weights(
        self,
        code: str,
        frames: dict[str, pd.DataFrame],
        market: pd.DataFrame,
        params: dict[str, Any] | None = None,
        *,
        use_cache: bool = False,
    ) -> tuple[pd.DataFrame, StrategyNamespace]:
        """执行多标的策略，返回日期 × 标的的目标权重。"""
        namespace = self.load(code, use_cache=use_cache)
        class_method = (
            getattr(namespace.strategy_cls, "evaluate_portfolio_weights", None)
            if namespace.strategy_cls is not None
            else None
        )
        generator = (
            class_method if callable(class_method) else namespace.globals.get("generate_portfolio_weights")
        )
        if not callable(generator):
            raise StrategyError("策略没有定义 evaluate_portfolio_weights 或 generate_portfolio_weights")
        merged = {**self.default_params(namespace.param_specs), **(params or {})}
        try:
            raw = generator(
                {symbol: frame.copy() for symbol, frame in frames.items()},
                market.copy(),
                merged,
            )
        except Exception as exc:  # noqa: BLE001
            raise StrategyError(
                f"策略执行出错：{exc}",
                [line for line in traceback.format_exc().splitlines() if line.strip()],
            ) from exc
        if not isinstance(raw, pd.DataFrame):
            raise StrategyError("generate_portfolio_weights 必须返回 pandas.DataFrame")
        weights = raw.copy()
        weights.index = pd.to_datetime(weights.index)
        weights = weights.reindex(columns=list(frames)).fillna(0.0)
        weights = weights.apply(pd.to_numeric, errors="coerce").fillna(0.0)
        weights = weights.clip(lower=0.0, upper=1.0)
        row_sum = weights.sum(axis=1)
        weights = weights.div(row_sum.where(row_sum > 1.0, 1.0), axis=0)
        return weights.sort_index(), namespace

    @staticmethod
    def has_weights(namespace: StrategyNamespace) -> bool:
        """策略是否使用连续目标权重（generate_weights）。"""
        return (
            namespace.strategy_cls is not None
            and callable(getattr(namespace.strategy_cls, "evaluate_weights", None))
        ) or callable(namespace.globals.get("generate_weights"))

    def generate_weights(
        self,
        code: str,
        frame: pd.DataFrame,
        params: dict[str, Any] | None = None,
        *,
        use_cache: bool = False,
    ) -> tuple[pd.Series, StrategyNamespace]:
        """执行连续仓位策略，返回 [0, 1] 目标权重序列（不做 0/1 归一化）。"""
        namespace = self.load(code, use_cache=use_cache)
        merged = {**self.default_params(namespace.param_specs), **(params or {})}
        class_method = (
            getattr(namespace.strategy_cls, "evaluate_weights", None)
            if namespace.strategy_cls is not None
            else None
        )
        generator = class_method if callable(class_method) else namespace.globals.get("generate_weights")
        if not callable(generator):
            raise StrategyError("策略没有定义 evaluate_weights 或 generate_weights")
        try:
            raw = generator(frame.copy(), merged)
        except Exception as exc:  # noqa: BLE001
            raise StrategyError(
                f"策略执行出错：{exc}", [line for line in traceback.format_exc().splitlines() if line.strip()]
            ) from exc
        series = self._to_weight_series(raw, frame)
        return series, namespace

    @staticmethod
    def _to_weight_series(raw: Any, frame: pd.DataFrame) -> pd.Series:
        if isinstance(raw, pd.Series):
            series = raw.reindex(frame.index)
        elif isinstance(raw, (list, tuple, np.ndarray)):
            if len(raw) != len(frame):
                raise StrategyError(f"权重长度 {len(raw)} 与 K 线数量 {len(frame)} 不一致")
            series = pd.Series(raw, index=frame.index)
        else:
            raise StrategyError("generate_weights 必须返回 Series 或等长列表")
        series = pd.to_numeric(series, errors="coerce").fillna(0.0).clip(0.0, 1.0)
        return series

    @staticmethod
    def _to_series(raw: Any, frame: pd.DataFrame) -> pd.Series:
        if isinstance(raw, pd.Series):
            series = raw.reindex(frame.index)
        elif isinstance(raw, (list, tuple, np.ndarray)):
            if len(raw) != len(frame):
                raise StrategyError(f"信号长度 {len(raw)} 与 K 线数量 {len(frame)} 不一致")
            series = pd.Series(raw, index=frame.index)
        else:
            raise StrategyError("generate_signals 必须返回 Series 或等长列表")

        series = pd.to_numeric(series, errors="coerce").fillna(0.0)
        series = series.clip(-1, 1)
        # 归一化到 -1 / 0 / 1，避免策略返回连续权重导致回测口径不一致
        return series.apply(lambda value: 1.0 if value > 0.5 else (-1.0 if value < -0.5 else 0.0))

    # -------------------------------------------------------------- 调试
    def debug(
        self,
        code: str,
        frame: pd.DataFrame,
        params: dict[str, Any] | None = None,
        preview_bars: int = 120,
    ) -> dict[str, Any]:
        """执行策略并返回信号预览（用于策略面板的「运行」按钮）。"""
        started = time.perf_counter()
        preview_namespace = self.load(code, use_cache=True)
        has_signals = callable(preview_namespace.globals.get("generate_signals")) or (
            preview_namespace.strategy_cls is not None
            and callable(getattr(preview_namespace.strategy_cls, "evaluate_signals", None))
        )
        if not has_signals:
            weight_mode = self.has_weights(preview_namespace)
            return {
                "ok": True,
                "message": (
                    "连续仓位策略（generate_weights）已通过校验；请从回测中心运行以生成权重回测报告"
                    if weight_mode
                    else "多标的组合策略已通过校验；请从回测中心运行以生成组合报告"
                ),
                "errors": preview_namespace.logs,
                "metrics": {
                    "bars": float(len(frame)),
                    "signal_changes": 0.0,
                    "final_equity": 1.0,
                    "total_return": 0.0,
                },
                "signals": [],
                "tail_equity": [],
                "param_specs": preview_namespace.param_specs,
                "saved_version": None,
                "elapsed_ms": (time.perf_counter() - started) * 1000,
            }
        series, namespace = self.generate_signals(code, frame, params, use_cache=True)
        signals: list[DebugSignal] = []
        previous = 0.0
        for index in range(len(frame)):
            value = float(series.iloc[index])
            if value != previous:
                signals.append(
                    DebugSignal(
                        time=str(frame["time"].iloc[index]),
                        signal=int(value),
                        price=float(frame["close"].iloc[index]),
                        reason="开多" if value > 0 else ("开空" if value < 0 else "平仓"),
                    )
                )
                previous = value

        close = frame["close"].astype(float)
        returns = close.pct_change().fillna(0.0)
        strategy_returns = series.shift(1).fillna(0.0) * returns
        curve = (1 + strategy_returns).cumprod()
        equity: list[EquityPoint] = [
            EquityPoint(
                time=str(frame["time"].iloc[index]),
                equity=float(curve.iloc[index]),
                benchmark=float((1 + returns).cumprod().iloc[index]),
                position=float(series.iloc[index]),
            )
            for index in range(max(0, len(frame) - preview_bars), len(frame))
        ]
        metrics = {
            "bars": float(len(frame)),
            "signal_changes": float(len(signals)),
            "final_equity": float(curve.iloc[-1]) if len(curve) else 1.0,
            "total_return": float(curve.iloc[-1] - 1) if len(curve) else 0.0,
        }
        return {
            "ok": True,
            "message": "策略执行成功",
            "errors": namespace.logs,
            "metrics": metrics,
            "signals": signals[-200:],
            "tail_equity": [point.model_dump() for point in equity],
            "param_specs": namespace.param_specs,
            "elapsed_ms": (time.perf_counter() - started) * 1000,
        }


strategy_runtime = StrategyRuntime()
