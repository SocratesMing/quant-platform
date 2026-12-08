from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

RESEARCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RESEARCH))

import backtest
import signal_today
import strategy


def _financial_rows() -> pd.DataFrame:
    dates = pd.date_range("2023-03-31", periods=8, freq="QE")
    values = [1.0, 2.0, 3.0, 4.0, 1.2, 2.4, 3.6, 4.8]
    return pd.DataFrame(
        {
            "report_date": dates,
            "eps_cumulative": values,
            "eps_adjusted_cumulative": np.asarray(values) * 0.9,
        }
    )


def test_ttm_eps_uses_unadjusted_values_and_statutory_filing_windows() -> None:
    frame = backtest.ttm_eps(_financial_rows())
    q1 = frame[frame["report_date"] == pd.Timestamp("2024-03-31")].iloc[0]
    annual = frame[frame["report_date"] == pd.Timestamp("2024-12-31")].iloc[0]
    assert q1["available_at"] == pd.Timestamp("2024-04-30")
    assert annual["available_at"] == pd.Timestamp("2025-04-30")
    assert annual["eps_ttm"] == pytest.approx(4.8)


def test_sector_flow_ranks_signed_amount_not_turnover() -> None:
    dates = pd.bdate_range("2024-01-01", periods=25)
    amount = 1_000_000.0
    strong = pd.DataFrame(
        {
            "open": 10.0,
            "high": 10.0,
            "low": 9.0,
            "close": 10.0,
            "amount": amount,
        },
        index=dates,
    )
    weak = pd.DataFrame(
        {
            "open": 10.0,
            "high": 11.0,
            "low": 10.0,
            "close": 10.0,
            "amount": amount,
        },
        index=dates,
    )
    frame = backtest.build_sector_flow(
        {"600001": strong, "600002": weak},
        {"600001": "强势行业", "600002": "弱势行业"},
    )
    ranking = backtest.sector_rank_frame(frame, 5).iloc[-1]
    assert ranking["强势行业"] > ranking["弱势行业"]
    assert amount == pytest.approx(float(frame["amount"].iloc[0]))


def test_auction_components_only_receive_history_and_auction_price() -> None:
    dates = pd.bdate_range("2024-01-01", periods=120)
    close = np.linspace(10.0, 14.0, len(dates))
    history = pd.DataFrame(
        {
            "open": close - 0.05,
            "high": close + 0.1,
            "low": close - 0.2,
            "close": close,
            "volume": 1_000_000.0,
        },
        index=dates,
    )
    first = backtest.auction_components(history, 14.2)
    future = history.copy()
    future.loc[future.index[-1] + pd.Timedelta(days=1)] = {
        "open": 99.0,
        "high": 100.0,
        "low": 1.0,
        "close": 2.0,
        "volume": 9_999_999.0,
    }
    second = backtest.auction_components(future.iloc[:-1], 14.2)
    assert first is not None and second is not None
    assert first == second


def test_select_weekly_five_is_exact_and_unique() -> None:
    rng = np.random.default_rng(7)
    rows = pd.DataFrame(
        {
            "symbol": [f"60000{i}" for i in range(8)],
            **{
                component: rng.normal(size=8)
                for component in strategy.COMPONENTS
            },
        }
    )
    picks = strategy.select_weekly_five(rows, strategy.SCORE_WEIGHTS)
    assert len(picks) == 5
    assert picks["symbol"].is_unique
    with pytest.raises(ValueError, match="无法输出恰好 5 只"):
        strategy.select_weekly_five(rows.head(4), strategy.SCORE_WEIGHTS)


def test_week_return_uses_monday_open_and_friday_close() -> None:
    prices: dict[str, pd.DataFrame] = {}
    financials: dict[str, pd.DataFrame] = {}
    metadata: dict[str, dict[str, str]] = {}
    history_dates = pd.bdate_range("2024-06-03", "2024-11-01")
    week = pd.bdate_range("2024-11-04", "2024-11-08")
    for index in range(6):
        symbol = f"60010{index}"
        values = np.linspace(10.0, 10.5 + index * 0.1, len(history_dates))
        history = pd.DataFrame(
            {
                "open": values,
                "high": values + 0.2,
                "low": values - 0.2,
                "close": values,
                "volume": 1_000_000.0,
                "amount": 10_000_000.0,
                "outstanding_share": 1_000_000_000.0,
            },
            index=history_dates,
        )
        monday_open = 10.0 + index
        friday_close = monday_open * (1.02 + index * 0.01)
        current = pd.DataFrame(
            {
                "open": [monday_open, monday_open, monday_open, monday_open, monday_open],
                "high": [monday_open] * 4 + [friday_close],
                "low": [monday_open] * 5,
                "close": [monday_open] * 4 + [friday_close],
                "volume": 1_000_000.0,
                "amount": 10_000_000.0,
                "outstanding_share": 1_000_000_000.0,
            },
            index=week,
        )
        prices[symbol] = pd.concat([history, current])
        financials[symbol] = backtest.ttm_eps(_financial_rows())
        metadata[symbol] = {"name": f"股票{index}", "sector": "测试行业"}

    flow = backtest.build_sector_flow(prices, {symbol: "测试行业" for symbol in prices})
    weeks = backtest.weekly_calendar(prices, "2024-11-04", "2024-11-08")
    pools = backtest.build_weekly_pool(
        prices=prices,
        financials=financials,
        metadata=metadata,
        sector_flow=flow,
        weeks=weeks,
    )
    pool = pools[5]
    target = pool[pool["symbol"] == "600100"].iloc[0]
    assert target["week_start"] == pd.Timestamp("2024-11-04")
    assert target["exit_time"] == pd.Timestamp("2024-11-08")
    assert target["week_return"] == pytest.approx(0.02)


def test_signal_schedule_refuses_before_auction() -> None:
    with pytest.raises(signal_today.SignalUnavailable, match="09:25"):
        signal_today.enforce_signal_time(
            datetime(2026, 11, 16, 9, 24, tzinfo=ZoneInfo("Asia/Shanghai"))
        )
    assert signal_today.enforce_signal_time(
        datetime(2026, 11, 16, 9, 25, tzinfo=ZoneInfo("Asia/Shanghai"))
    ).isoformat() == "2026-11-16"


def test_board_filter_accepts_main_and_chinext_only() -> None:
    for symbol in ("600000", "601000", "603000", "605000", "000001", "002001", "300001", "301001"):
        assert signal_today.allowed_board(symbol)
    for symbol in ("688001", "689001", "430001", "830001", "920001"):
        assert not signal_today.allowed_board(symbol)


def test_ths_flow_numeric_values_are_billion_yuan() -> None:
    assert signal_today.parse_ths_flow_amount(24.67) == pytest.approx(2.467e9)
    assert signal_today.parse_ths_flow_amount("2.4亿") == pytest.approx(2.4e8)


def test_ths_five_day_table_does_not_require_page_info() -> None:
    html = """
    <table>
      <thead>
        <tr>
          <th>序号</th><th>行业</th><th>公司家数</th><th>行业指数</th>
          <th>阶段涨跌幅</th><th>流入资金(亿)</th><th>流出资金(亿)</th><th>净额(亿)</th>
        </tr>
      </thead>
      <tbody>
        <tr><td>1</td><td><a href="http://q.10jqka.com.cn/thshy/detail/code/881129/">通信设备</a></td><td>93</td><td>7525.87</td><td>19.76%</td><td>385.75</td><td>301.99</td><td>83.76</td></tr>
        <tr><td>2</td><td><a href="http://q.10jqka.com.cn/thshy/detail/code/881121/">半导体</a></td><td>190</td><td>13547.30</td><td>17.85%</td><td>740.72</td><td>709.84</td><td>30.88</td></tr>
        <tr><td>3</td><td><a href="http://q.10jqka.com.cn/thshy/detail/code/881999/">传统行业</a></td><td>20</td><td>1000.00</td><td>-1.00%</td><td>10.00</td><td>12.34</td><td>-2.34</td></tr>
      </tbody>
    </table>
    """
    frame = signal_today.parse_ths_industry_flow_html(html)
    assert frame["行业"].tolist() == ["通信设备", "半导体", "传统行业"]
    assert frame["industry_code"].tolist() == ["881129", "881121", "881999"]
    assert frame["main_net_inflow"].tolist() == pytest.approx(
        [8.376e9, 3.088e9, -2.34e8]
    )


def test_candidate_rows_reuse_sector_codes_from_flow_table(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    def fail_industry_index():
        raise AssertionError("行业代码表不应被再次请求")

    def fake_fetch_industry(name: str, code: str):
        calls.append((name, code))
        return (
            name,
            [
                {
                    "symbol": "600001",
                    "name": "测试股份",
                    "sector": name,
                    "current_market_cap": 10_000_000_000.0,
                    "current_pe": 20.0,
                    "current_amount": 100_000_000.0,
                }
            ],
            "",
        )

    monkeypatch.setattr(signal_today.ak, "stock_board_industry_name_ths", fail_industry_index)
    monkeypatch.setattr(signal_today, "fetch_industry", fake_fetch_industry)
    rows = signal_today.candidate_rows_for_sectors(
        ["通信设备"],
        cached={},
        workers=1,
        sector_codes={"通信设备": "881129"},
    )
    assert calls == [("通信设备", "881129")]
    assert rows["symbol"].tolist() == ["600001"]


def test_ths_js_loader_reads_packaged_path(tmp_path, monkeypatch) -> None:
    script = tmp_path / "ths.js"
    script.write_text("function v() { return 'cookie'; }", encoding="utf-8")
    monkeypatch.setattr(signal_today, "get_ths_js", lambda _: script)
    assert signal_today._load_ths_js() == "function v() { return 'cookie'; }"


def test_ths_five_day_fetch_warms_base_ajax_first(monkeypatch) -> None:
    calls: list[str] = []
    html = """
    <table>
      <thead><tr><th>行业</th><th>净额(亿)</th></tr></thead>
      <tbody><tr><td><a href="/thshy/detail/code/881129/">通信设备</a></td><td>8.5</td></tr></tbody>
    </table>
    """

    class Response:
        content = html.encode("gbk")

        @staticmethod
        def raise_for_status() -> None:
            return None

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        @staticmethod
        def get(url: str, **_):
            calls.append(url)
            return Response()

    class Racer:
        @staticmethod
        def eval(_):
            return None

        @staticmethod
        def call(_):
            return "cookie"

    monkeypatch.setattr(signal_today.requests, "Session", Session)
    monkeypatch.setattr(signal_today.py_mini_racer, "MiniRacer", Racer)
    monkeypatch.setattr(signal_today, "_load_ths_js", lambda: "js")

    frame = signal_today._fetch_ths_industry_flow_page(1)
    assert calls == [
        signal_today.THS_FLOW_REFERER,
        signal_today.THS_BASE_FLOW_URL,
        signal_today.THS_FIVE_DAY_FLOW_URL,
    ]
    assert frame.iloc[0]["industry_code"] == "881129"


def test_fuyao_auction_snapshot_uses_official_endpoint() -> None:
    calls: list[tuple[str, dict]] = []
    signal_today.auction_service.clear_cache()

    class Provider:
        def _request(self, path: str, params: dict) -> dict:
            calls.append((path, params))
            return {
                "data_status": "ready",
                "item": [
                    {
                        "thscode": "600000.SH",
                        "ticker": "600000",
                        "name": "浦发银行",
                        "auction_price": 10.2,
                        "auction_pct": 1.0,
                        "auction_volume": 1000,
                        "auction_amount": 10200,
                        "auction_unmatched": 20,
                        "auction_turnover_pct": 0.1,
                        "auction_yesterday_ratio_pct": 80.0,
                        "auction_volume_ratio": 1.2,
                        "pre_close_price": 10.1,
                        "open_price": 10.2,
                        "float_market_cap": 20_000_000_000,
                    }
                ],
            }

    result = signal_today.fetch_auction_snapshot(["600000"], provider=Provider())
    assert calls == [
        (
            "/api/a-share/auction/snapshot",
            {"thscodes": "600000.SH", "stage": "final"},
        )
    ]
    assert result["600000"]["auction_price"] == pytest.approx(10.2)
    assert result["600000"]["auction_volume_ratio"] == pytest.approx(1.2)
    assert result["600000"]["auction_gap"] == pytest.approx(10.2 / 10.1 - 1)


def test_fuyao_auction_snapshot_rejects_not_ready() -> None:
    signal_today.auction_service.clear_cache()

    class Provider:
        def _request(self, path: str, params: dict) -> dict:
            return {"data_status": "not_ready", "item": []}

    with pytest.raises(signal_today.SignalUnavailable, match="not_ready"):
        signal_today.fetch_auction_snapshot(["600000"], provider=Provider())
