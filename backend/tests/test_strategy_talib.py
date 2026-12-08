from __future__ import annotations

import numpy as np
import pandas as pd
import talib

from app.services.strategy.runtime import strategy_runtime
from app.services.strategy.templates import TEMPLATES


def test_every_builtin_strategy_uses_talib_indicators() -> None:
    forbidden_pandas_indicator_calls = (".rolling(", ".ewm(", ".pct_change(")
    for key, template in TEMPLATES.items():
        if template.get("research"):
            # 研究参考模板不是平台可执行的内置策略，只保留研究口径的快照。
            continue
        code = str(template["code"])
        assert "import talib" in code, key
        assert "talib." in code, key
        for call in forbidden_pandas_indicator_calls:
            assert call not in code, f"{key} still contains {call}"


def test_rsi_template_calls_talib_rsi() -> None:
    namespace = strategy_runtime.load(str(TEMPLATES["rsi_reversion"]["code"]))
    close = pd.Series(np.linspace(20.0, 35.0, 80) + np.sin(np.arange(80) / 4.0))
    actual = namespace.globals["_rsi"](close, 14)
    expected = talib.RSI(close.to_numpy(dtype="float64"), timeperiod=14)

    np.testing.assert_allclose(actual.to_numpy(), expected, equal_nan=True)


def test_strategy_sandbox_imports_talib() -> None:
    code = """
import talib
from akquant import Strategy

class AkQuantStrategy(Strategy):
    @classmethod
    def evaluate_signals(cls, df, params):
        return pd.Series(0, index=df.index)

import pandas as pd
"""
    namespace = strategy_runtime.load(code, use_cache=False)

    assert namespace.globals["talib"].__name__ == "talib"
    assert namespace.strategy_cls is not None
