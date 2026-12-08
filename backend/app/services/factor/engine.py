"""受限因子表达式、标准化与信号生成。

因子公式是单表达式，而不是任意 Python 代码。AST 只允许 OHLCV 列、numpy、
TA-Lib 函数和白名单内的 pandas Series 方法，既支持标准技术指标、滚动均值 /
标准差 / 分位排名等常见因子写法，也避免文件、网络、导入和对象属性逃逸。
"""

from __future__ import annotations

import ast
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal

import numpy as np
import pandas as pd
import talib

from app.schemas.factor import FactorPreview, FactorPreviewPoint, FactorStats

FactorMethod = Literal["threshold", "zscore", "percentile"]

COLUMNS = ("open", "high", "low", "close", "volume", "amount", "open_interest")
NP_FUNCTIONS = {
    "abs",
    "log",
    "log1p",
    "sqrt",
    "sign",
    "where",
    "maximum",
    "minimum",
    "nan_to_num",
}
TALIB_FUNCTIONS = {
    "ADOSC",
    "ADX",
    "ATR",
    "BBANDS",
    "CCI",
    "DEMA",
    "EMA",
    "LINEARREG",
    "MACD",
    "MAX",
    "MFI",
    "MIN",
    "MOM",
    "NATR",
    "OBV",
    "ROC",
    "ROCP",
    "RSI",
    "SMA",
    "STDDEV",
    "STOCH",
    "SUM",
    "TEMA",
    "TRANGE",
    "TRIX",
    "VAR",
    "WILLR",
    "WMA",
}
SERIES_METHODS = {
    "abs",
    "clip",
    "corr",
    "count",
    "cov",
    "cumprod",
    "cumsum",
    "diff",
    "ewm",
    "expanding",
    "fillna",
    "idxmax",
    "idxmin",
    "isna",
    "isfinite",
    "isnan",
    "last_valid_index",
    "mask",
    "max",
    "mean",
    "median",
    "min",
    "notna",
    "pct_change",
    "prod",
    "quantile",
    "rank",
    "replace",
    "rolling",
    "shift",
    "std",
    "sum",
    "to_numpy",
    "where",
}
ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.Call,
    ast.Attribute,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.Subscript,
    ast.Slice,
    ast.Tuple,
    ast.List,
    ast.keyword,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.UAdd,
    ast.USub,
    ast.Invert,
    ast.Not,
    ast.And,
    ast.Or,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
)


class FactorError(ValueError):
    """因子定义或执行错误。"""


@dataclass(frozen=True)
class FactorRule:
    expression: str
    method: FactorMethod = "zscore"
    window: int = 60
    long_threshold: float = 1.0
    short_threshold: float = -1.0
    allow_short: bool = False


@dataclass
class FactorEvaluation:
    raw: pd.Series
    value: pd.Series
    signal: pd.Series


def _validate_nodes(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_NODES):
            raise FactorError(f"因子表达式不允许语法 {type(node).__name__}")
        if isinstance(node, ast.Name) and (
            node.id.startswith("_") or node.id not in {*COLUMNS, "np", "talib"}
        ):
            raise FactorError(f"未知或不允许的变量：{node.id}")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise FactorError(f"不允许访问属性 / 方法：{node.attr}")
            owner = node.value.id if isinstance(node.value, ast.Name) else ""
            if owner == "talib":
                allowed = node.attr in TALIB_FUNCTIONS
            elif owner == "np":
                allowed = node.attr in NP_FUNCTIONS
            else:
                allowed = node.attr in SERIES_METHODS
            if not allowed:
                raise FactorError(f"不允许访问属性 / 方法：{node.attr}")
        if isinstance(node, ast.keyword) and (node.arg or "").startswith("_"):
            raise FactorError("因子表达式不允许传入下划线开头的参数")
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.startswith("_")
        ):
            raise FactorError("因子表达式不允许下划线开头的字符串参数")


def validate_expression(expression: str) -> str:
    text = expression.strip()
    if not text:
        raise FactorError("因子表达式不能为空")
    if len(text.encode("utf-8")) > 4000:
        raise FactorError("因子表达式过长（最多 4000 字节）")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise FactorError(f"因子表达式语法错误：第 {exc.lineno or 1} 行 {exc.msg}") from exc
    if not isinstance(tree, ast.Expression):
        raise FactorError("请填写单个 pandas / numpy 表达式")
    _validate_nodes(tree)
    return text


@lru_cache(maxsize=256)
def _compile(expression: str) -> Any:
    return compile(ast.parse(validate_expression(expression), mode="eval"), "<factor>", "eval")


def evaluate_expression(frame: pd.DataFrame, expression: str) -> pd.Series:
    code = _compile(expression)
    context: dict[str, Any] = {
        "__builtins__": {},
        "np": np,
        "talib": talib,
        **{
            name: pd.to_numeric(frame[name], errors="coerce")
            if name in frame.columns
            else pd.Series(np.nan, index=frame.index, dtype="float64")
            for name in COLUMNS
        },
    }
    try:
        raw = eval(code, context)  # noqa: S307 - AST 白名单表达式
    except Exception as exc:  # noqa: BLE001
        raise FactorError(f"因子计算失败：{type(exc).__name__}: {exc}") from exc
    if isinstance(raw, pd.Series):
        series = raw.reindex(frame.index)
    elif isinstance(raw, (list, tuple, np.ndarray)):
        if len(raw) != len(frame):
            raise FactorError(f"因子结果长度 {len(raw)} 与 K 线数量 {len(frame)} 不一致")
        series = pd.Series(raw, index=frame.index)
    elif isinstance(raw, (int, float, np.number, bool)):
        series = pd.Series(float(raw), index=frame.index, dtype="float64")
    else:
        raise FactorError("因子表达式必须返回数值 Series、数组或标量")
    series = pd.to_numeric(series, errors="coerce").replace([np.inf, -np.inf], np.nan)
    return series.astype("float64")


def _rolling_window(window: int) -> int:
    return max(3, min(window, max(3, window // 2)))


def _normalize(raw: pd.Series, rule: FactorRule) -> pd.Series:
    min_periods = _rolling_window(rule.window)
    if rule.method == "zscore":
        rolling = raw.rolling(rule.window, min_periods=min_periods)
        mean = rolling.mean()
        std = rolling.std(ddof=0).replace(0.0, np.nan)
        return ((raw - mean) / std).replace([np.inf, -np.inf], np.nan)
    if rule.method == "percentile":
        return raw.rolling(rule.window, min_periods=min_periods).rank(pct=True)
    return raw


def _generate_signals(value: pd.Series, rule: FactorRule) -> pd.Series:
    position = 0
    output: list[int] = []
    for item in value.tolist():
        number = float(item) if item is not None else float("nan")
        if not math.isfinite(number):
            output.append(position)
            continue
        if position == 0:
            if number >= rule.long_threshold:
                position = 1
            elif rule.allow_short and number <= rule.short_threshold:
                position = -1
        elif (position > 0 and number <= 0) or (position < 0 and number >= 0):
            position = 0
        output.append(position)
    return pd.Series(output, index=value.index, dtype="int8")


def evaluate_factor(frame: pd.DataFrame, rule: FactorRule) -> FactorEvaluation:
    if frame.empty:
        raise FactorError("行情数据为空，无法计算因子")
    if rule.window < 5:
        raise FactorError("滚动窗口至少为 5 根 K 线")
    raw = evaluate_expression(frame, rule.expression)
    value = _normalize(raw, rule)
    signal = _generate_signals(value, rule)
    return FactorEvaluation(raw=raw, value=value, signal=signal)


def preview_factor(
    *,
    factor_id: int,
    name: str,
    rule: FactorRule,
    frame: pd.DataFrame,
    market: str,
    symbol: str,
    symbol_name: str,
    period: str,
    adjust: str,
    source: str,
) -> FactorPreview:
    evaluation = evaluate_factor(frame, rule)
    values = evaluation.value.dropna()
    switches = int(
        evaluation.signal.ne(evaluation.signal.shift(1)).iloc[1:].sum()
    ) if len(evaluation.signal) > 1 else 0
    points = [
        FactorPreviewPoint(
            time=str(frame["time"].iloc[index]),
            close=round(float(frame["close"].iloc[index]), 6),
            raw=(
                round(float(evaluation.raw.iloc[index]), 8)
                if math.isfinite(float(evaluation.raw.iloc[index]))
                else None
            ),
            value=(
                round(float(evaluation.value.iloc[index]), 8)
                if math.isfinite(float(evaluation.value.iloc[index]))
                else None
            ),
            signal=int(evaluation.signal.iloc[index]),
        )
        for index in range(len(frame))
    ]
    signal = evaluation.signal
    return FactorPreview(
        factor_id=factor_id,
        name=name,
        expression=rule.expression,
        method=rule.method,
        market=market,  # type: ignore[arg-type]
        symbol=symbol,
        symbol_name=symbol_name,
        period=period,  # type: ignore[arg-type]
        adjust=adjust,
        window=rule.window,
        long_threshold=rule.long_threshold,
        short_threshold=rule.short_threshold,
        allow_short=rule.allow_short,
        source=source,
        bars=len(frame),
        start=str(frame["time"].iloc[0]),
        end=str(frame["time"].iloc[-1]),
        stats=FactorStats(
            valid_points=int(values.size),
            coverage=round(float(values.size / len(frame)), 6) if len(frame) else 0.0,
            mean=round(float(values.mean()), 8) if values.size else 0.0,
            std=round(float(values.std(ddof=0)), 8) if values.size else 0.0,
            min=round(float(values.min()), 8) if values.size else 0.0,
            max=round(float(values.max()), 8) if values.size else 0.0,
            last=round(float(values.iloc[-1]), 8) if values.size else None,
            long_bars=int(signal.gt(0).sum()),
            short_bars=int(signal.lt(0).sum()),
            flat_bars=int(signal.eq(0).sum()),
            switch_count=switches,
        ),
        points=points,
    )
