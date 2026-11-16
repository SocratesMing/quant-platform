from __future__ import annotations

from app.services.strategy.analysis import analyze_strategy
from app.services.strategy.templates import TEMPLATES


def test_valid_strategy_analysis_returns_params_and_definitions() -> None:
    result = analyze_strategy(str(TEMPLATES["dual_ma"]["code"]))
    assert result.ok is True
    assert not [item for item in result.diagnostics if item.severity == "error"]
    assert "generate_signals" in result.definitions
    assert "AkQuantStrategy" in result.definitions
    assert result.param_specs


def test_strategy_analysis_reports_syntax_location() -> None:
    result = analyze_strategy("PARAMS = []\n\ndef broken(:\n    pass\n")
    assert result.ok is False
    diagnostic = result.diagnostics[0]
    assert diagnostic.source == "syntax"
    assert diagnostic.line == 3
    assert diagnostic.column >= 1


def test_strategy_analysis_reports_missing_generator() -> None:
    result = analyze_strategy("PARAMS = [{'name': 'n', 'default': 5}]\n")
    assert result.ok is False
    assert any(item.code == "missing-generator" for item in result.diagnostics)


def test_strategy_analysis_reports_bad_signature() -> None:
    result = analyze_strategy(
        "PARAMS = []\n\ndef generate_signals(df):\n    return df['close'] * 0\n"
    )
    assert result.ok is False
    assert any(item.code == "generator-signature" for item in result.diagnostics)


def test_strategy_analysis_resolves_module_constant_param_specs() -> None:
    result = analyze_strategy(
        "WEIGHTS = {'fast': 0.25}\n"
        "PARAMS = [\n"
        "    {\n"
        "        'name': 'fast_weight',\n"
        "        'type': 'float',\n"
        "        'default': WEIGHTS['fast'],\n"
        "        'min': 0.1 + 0.05,\n"
        "        'max': float(1),\n"
        "    }\n"
        "]\n\n"
        "def generate_signals(df, params):\n"
        "    return df['close'] * 0\n"
    )
    assert result.ok is True
    assert not any(item.code == "invalid-params" for item in result.diagnostics)
    assert result.param_specs[0].default == 0.25
    assert abs(result.param_specs[0].min - 0.15) < 1e-12
    assert result.param_specs[0].max == 1.0


def test_strategy_analysis_still_rejects_dynamic_params() -> None:
    result = analyze_strategy(
        "def make_params():\n"
        "    return []\n\n"
        "PARAMS = make_params()\n\n"
        "def generate_signals(df, params):\n"
        "    return df['close'] * 0\n"
    )
    assert result.ok is False
    assert any(item.code == "invalid-params" for item in result.diagnostics)
