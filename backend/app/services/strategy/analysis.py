"""策略代码静态诊断与运行契约分析。"""

from __future__ import annotations

import ast
import operator
from typing import Any

from app.schemas.strategy import (
    ParamSpec,
    StrategyAnalyzeResponse,
    StrategyDiagnostic,
)
from app.services.strategy.runtime import strategy_runtime

GENERATOR_NAMES = (
    "generate_signals",
    "generate_weights",
    "generate_portfolio_weights",
    "evaluate_signals",
    "evaluate_weights",
    "evaluate_portfolio_weights",
)

PARAM_CONSTRUCTORS = {
    "IntParam": "int",
    "FloatParam": "float",
    "BoolParam": "bool",
    "ChoiceParam": "enum",
}

_UNRESOLVED = object()
_SAFE_BINARY_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_SAFE_UNARY_OPERATORS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
    ast.Invert: operator.invert,
}
_SAFE_CONVERTERS = {
    "bool": bool,
    "dict": dict,
    "float": float,
    "int": int,
    "list": list,
    "str": str,
    "tuple": tuple,
}


def _safe_constant(
    node: ast.expr | None,
    bindings: dict[str, ast.expr],
    *,
    cache: dict[str, Any] | None = None,
    visiting: set[str] | None = None,
) -> Any:
    """Resolve literals plus a small, effect-free subset of Python expressions."""
    if node is None:
        return _UNRESOLVED
    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError, TypeError):
        pass

    cache = cache if cache is not None else {}
    visiting = visiting if visiting is not None else set()

    if isinstance(node, ast.Name):
        if node.id in cache:
            return cache[node.id]
        value_node = bindings.get(node.id)
        if value_node is None or node.id in visiting:
            return _UNRESOLVED
        visiting.add(node.id)
        try:
            value = _safe_constant(
                value_node,
                bindings,
                cache=cache,
                visiting=visiting,
            )
        finally:
            visiting.remove(node.id)
        cache[node.id] = value
        return value

    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        values = [
            _safe_constant(item, bindings, cache=cache, visiting=visiting)
            for item in node.elts
        ]
        if any(value is _UNRESOLVED for value in values):
            return _UNRESOLVED
        if isinstance(node, ast.List):
            return values
        if isinstance(node, ast.Tuple):
            return tuple(values)
        try:
            return set(values)
        except TypeError:
            return _UNRESOLVED

    if isinstance(node, ast.Dict):
        result: dict[Any, Any] = {}
        for key_node, value_node in zip(node.keys, node.values, strict=True):
            if key_node is None:
                return _UNRESOLVED
            key = _safe_constant(key_node, bindings, cache=cache, visiting=visiting)
            value = _safe_constant(
                value_node,
                bindings,
                cache=cache,
                visiting=visiting,
            )
            if key is _UNRESOLVED or value is _UNRESOLVED:
                return _UNRESOLVED
            try:
                result[key] = value
            except TypeError:
                return _UNRESOLVED
        return result

    if isinstance(node, ast.Subscript):
        container = _safe_constant(
            node.value,
            bindings,
            cache=cache,
            visiting=visiting,
        )
        key = _safe_constant(
            node.slice,
            bindings,
            cache=cache,
            visiting=visiting,
        )
        if container is _UNRESOLVED or key is _UNRESOLVED:
            return _UNRESOLVED
        try:
            return container[key]
        except (IndexError, KeyError, TypeError):
            return _UNRESOLVED

    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPERATORS:
        value = _safe_constant(
            node.operand,
            bindings,
            cache=cache,
            visiting=visiting,
        )
        if value is _UNRESOLVED:
            return _UNRESOLVED
        try:
            return _SAFE_UNARY_OPERATORS[type(node.op)](value)
        except (ArithmeticError, TypeError, ValueError):
            return _UNRESOLVED

    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINARY_OPERATORS:
        left = _safe_constant(node.left, bindings, cache=cache, visiting=visiting)
        right = _safe_constant(node.right, bindings, cache=cache, visiting=visiting)
        if left is _UNRESOLVED or right is _UNRESOLVED:
            return _UNRESOLVED
        if isinstance(node.op, ast.Pow) and isinstance(right, (int, float)) and abs(right) > 20:
            return _UNRESOLVED
        try:
            return _SAFE_BINARY_OPERATORS[type(node.op)](left, right)
        except (ArithmeticError, TypeError, ValueError):
            return _UNRESOLVED

    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        converter = _SAFE_CONVERTERS.get(node.func.id)
        if converter is None or node.keywords:
            return _UNRESOLVED
        values = [
            _safe_constant(item, bindings, cache=cache, visiting=visiting)
            for item in node.args
        ]
        if any(value is _UNRESOLVED for value in values):
            return _UNRESOLVED
        try:
            return converter(*values)
        except (ArithmeticError, TypeError, ValueError):
            return _UNRESOLVED

    return _UNRESOLVED


def _strategy_param_specs(node: ast.ClassDef) -> list[ParamSpec]:
    specs: list[ParamSpec] = []
    for item in node.body:
        if not isinstance(item, (ast.Assign, ast.AnnAssign)):
            continue
        targets = item.targets if isinstance(item, ast.Assign) else [item.target]
        value = item.value
        if not isinstance(value, ast.Call) or not isinstance(value.func, ast.Name):
            continue
        kind = PARAM_CONSTRUCTORS.get(value.func.id)
        if kind is None or not value.args:
            continue
        name = next(
            (target.id for target in targets if isinstance(target, ast.Name)),
            "",
        )
        if not name:
            continue
        try:
            default = ast.literal_eval(value.args[0])
        except (ValueError, SyntaxError):
            continue
        kwargs = {keyword.arg: keyword.value for keyword in value.keywords if keyword.arg}
        try:
            minimum = ast.literal_eval(kwargs["ge"]) if "ge" in kwargs else None
            maximum = ast.literal_eval(kwargs["le"]) if "le" in kwargs else None
            title = ast.literal_eval(kwargs["title"]) if "title" in kwargs else name
            description = ast.literal_eval(kwargs["description"]) if "description" in kwargs else ""
            choices = list(ast.literal_eval(kwargs["choices"])) if "choices" in kwargs else []
        except (ValueError, SyntaxError, TypeError):
            continue
        specs.append(
            ParamSpec(
                name=name,
                label=str(title),
                type=kind,
                default=default,
                min=minimum,
                max=maximum,
                step=1 if kind == "int" else (0.05 if kind == "float" else None),
                choices=choices,
                description=str(description),
            )
        )
    return specs


def analyze_strategy(code: str) -> StrategyAnalyzeResponse:
    diagnostics: list[StrategyDiagnostic] = []
    definitions: set[str] = set()
    module_bindings: dict[str, ast.expr] = {}
    function_nodes: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    raw_params: tuple[ast.expr | None, int] = (None, 1)
    strategy_classes: list[ast.ClassDef] = []
    if not code.strip():
        diagnostics.append(
            StrategyDiagnostic(
                line=1,
                column=1,
                source="syntax",
                code="empty-code",
                message="策略代码不能为空",
            )
        )
        return StrategyAnalyzeResponse(ok=False, diagnostics=diagnostics)

    try:
        tree = ast.parse(code, filename="<strategy>")
    except SyntaxError as exc:
        line = int(exc.lineno or 1)
        column = int(exc.offset or 1)
        diagnostics.append(
            StrategyDiagnostic(
                line=line,
                column=column,
                end_line=line,
                end_column=column + max(1, len(exc.text or "")),
                source="syntax",
                code="python-syntax",
                message=str(exc.msg or "Python 语法错误"),
            )
        )
        return StrategyAnalyzeResponse(ok=False, diagnostics=diagnostics)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            definitions.add(node.name)
            function_nodes[node.name] = node
        elif isinstance(node, ast.ClassDef):
            definitions.add(node.name)
            bases = {ast.unparse(base) for base in node.bases}
            if bases & {"Strategy", "aq.Strategy", "akquant.Strategy"}:
                strategy_classes.append(node)
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        definitions.add(child.name)
                        function_nodes[child.name] = child
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    definitions.add(target.id)
                    module_bindings[target.id] = node.value
                    if target.id == "PARAMS":
                        raw_params = (node.value, node.lineno)

    generators = [name for name in GENERATOR_NAMES if name in definitions]
    if not generators:
        diagnostics.append(
            StrategyDiagnostic(
                line=1,
                column=1,
                source="contract",
                code="missing-generator",
                message=(
                    "必须定义 AKQuant Strategy 子类及其 evaluate_signals / "
                    "evaluate_weights / evaluate_portfolio_weights 兼容入口"
                ),
            )
        )
    class_param_specs = [
        spec for strategy_class in strategy_classes for spec in _strategy_param_specs(strategy_class)
    ]
    if "PARAMS" not in definitions and not class_param_specs:
        diagnostics.append(
            StrategyDiagnostic(
                line=1,
                column=1,
                severity="warning",
                source="contract",
                code="missing-params",
                message="建议使用 IntParam / FloatParam / BoolParam 声明参数",
            )
        )

    for name in generators:
        node = function_nodes.get(name)
        if node is None:
            continue
        positional = list(node.args.posonlyargs) + list(node.args.args)
        if name.startswith("evaluate_"):
            continue
        minimum = 3 if name == "generate_portfolio_weights" else 2
        if len(positional) < minimum and node.args.vararg is None:
            diagnostics.append(
                StrategyDiagnostic(
                    line=node.lineno,
                    column=1,
                    source="contract",
                    code="generator-signature",
                    message=f"{name} 至少需要 {minimum} 个位置参数",
                )
            )

    param_specs: list[ParamSpec] = class_param_specs
    raw_value, params_line = raw_params
    if raw_value is not None:
        parsed = _safe_constant(raw_value, module_bindings)
        if not isinstance(parsed, (list, tuple)):
            diagnostics.append(
                StrategyDiagnostic(
                    line=params_line,
                    column=1,
                    source="contract",
                    code="invalid-params",
                    message=(
                        "PARAMS 必须是由字面量或模块级常量表达式组成的 list 或 tuple"
                    ),
                )
            )
        else:
            param_specs = strategy_runtime._extract_param_specs(parsed)
    elif "PARAMS" in definitions:
        diagnostics.append(
            StrategyDiagnostic(
                line=params_line,
                column=1,
                severity="warning",
                source="contract",
                code="annotated-params",
                message="PARAMS 只有类型标注而没有字面量值，无法自动生成参数表单",
            )
        )

    return StrategyAnalyzeResponse(
        ok=not any(item.severity == "error" for item in diagnostics),
        diagnostics=diagnostics,
        param_specs=param_specs,
        definitions=sorted(definitions),
    )
