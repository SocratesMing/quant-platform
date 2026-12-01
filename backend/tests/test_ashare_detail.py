"""A 股行情中心详情页（指数 / 板块 / 涨跌分布 / 资金流）的纯函数与路由测试。"""

from __future__ import annotations

import asyncio
from datetime import date

import pandas as pd
import pytest

from app.main import app
from app.schemas.market import MarketKey
from app.services.market import ashare
from app.services.market.ashare import (
    _normalize_index_bars,
    _normalize_sector_members,
    index_sina_code,
)
from app.services.market.catalog import MARKET_INFO, SYMBOL_CATALOG


def test_index_sina_code_maps_each_exchange() -> None:
    assert index_sina_code("000001") == "sh000001"
    assert index_sina_code("000300") == "sh000300"
    assert index_sina_code("399006") == "sz399006"
    assert index_sina_code("899050") == "bj899050"
    assert index_sina_code("sh000001") == "sh000001"
    assert index_sina_code("") == ""


def test_normalize_index_bars_from_sina_frame() -> None:
    frame = pd.DataFrame(
        {
            "date": ["2024-01-02", "2024-01-03"],
            "open": [1.0, 2.0],
            "high": [2.0, 3.0],
            "low": [0.5, 1.5],
            "close": [1.5, 2.5],
            "volume": [10, 20],
        }
    )
    bars = _normalize_index_bars(frame, limit=1)
    assert len(bars) == 1  # limit 只保留最近 N 根
    assert bars[-1]["close"] == 2.5
    assert bars[-1]["time"] == "2024-01-03T00:00"
    assert bars[-1]["volume"] == 20


def test_normalize_index_bars_accepts_tencent_timestamps() -> None:
    frame = pd.DataFrame(
        {
            "date": [1704153600000],
            "open": [1.0],
            "high": [3.0],
            "low": [0.5],
            "close": [2.0],
            "amount": [100],
        }
    )
    bars = _normalize_index_bars(frame, limit=10)
    assert len(bars) == 1
    assert bars[0]["close"] == 2.0
    assert bars[0]["amount"] == 100
    assert bars[0]["time"].startswith("20")


def test_index_bars_falls_back_when_sina_daily_is_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stale = pd.DataFrame(
        {
            "date": ["2026-11-23", "2026-11-24"],
            "open": [3500.0, 3560.0],
            "high": [3550.0, 3580.0],
            "low": [3450.0, 3520.0],
            "close": [3540.0, 3548.0],
            "volume": [100.0, 110.0],
        }
    )
    fresh = pd.DataFrame(
        {
            "date": ["2026-11-24", "2026-11-25"],
            "open": [3560.0, 3522.0],
            "high": [3580.0, 3526.0],
            "low": [3520.0, 3468.0],
            "close": [3548.0, 3476.0],
            "amount": [100.0, 120.0],
        }
    )
    calls: list[tuple[str, dict]] = []

    async def fake_run(fn, *_args, **kwargs):  # noqa: ANN001, ANN202
        calls.append((fn.__name__, kwargs))
        return stale if fn.__name__ == "stock_zh_index_daily" else fresh

    monkeypatch.setattr(ashare, "run_blocking", fake_run)
    monkeypatch.setattr(
        ashare,
        "_required_index_bar_date",
        lambda now=None: date(2026, 11, 25),
    )

    bars, source = asyncio.run(ashare._index_bars("sh000001", 10))

    assert [item[0] for item in calls] == [
        "stock_zh_index_daily",
        "stock_zh_index_daily_tx",
    ]
    tx_kwargs = calls[-1][1]
    assert len(tx_kwargs["start_date"]) == 8
    assert len(tx_kwargs["end_date"]) == 8
    assert source == "akshare:tx:stock_zh_index_daily"
    assert bars[-1]["time"] == "2026-11-25T00:00"
    assert bars[-1]["close"] == 3476.0


def test_normalize_sector_members_sorted_by_change() -> None:
    frame = pd.DataFrame(
        [
            {
                "symbol": "sz000002",
                "code": "000002",
                "name": "下跌股",
                "trade": 9.0,
                "pricechange": -0.5,
                "changepercent": -5.2,
                "volume": 100,
                "amount": 900,
                "turnoverratio": 1.1,
                "mktcap": 1000,
            },
            {
                "symbol": "sh600189",
                "code": "600189",
                "name": "上涨股",
                "trade": 8.0,
                "pricechange": 0.2,
                "changepercent": 2.5,
                "volume": 200,
                "amount": 1600,
                "turnoverratio": 2.2,
                "mktcap": 2000,
            },
        ]
    )
    members = _normalize_sector_members(frame, limit=10)
    assert [item["symbol"] for item in members] == ["600189", "000002"]
    assert members[0]["change_pct"] == 2.5
    assert members[0]["market_cap"] == 2000 * 1e4


def test_detail_endpoints_registered() -> None:
    # 新版 FastAPI 用懒加载的 _IncludedRouter 包装子路由，直接从 OpenAPI 文档取路径
    paths = set(app.openapi()["paths"])
    assert "/api/v1/ashare/index/{code}" in paths
    assert "/api/v1/ashare/sector" in paths
    assert "/api/v1/ashare/breadth" in paths
    assert "/api/v1/ashare/fund-flow" in paths


def test_a_share_defaults_hide_moutai() -> None:
    """A 股行情中心不再默认展示贵州茅台（600519），但目录里仍可被搜索。"""
    key = MarketKey.A_SHARE
    assert "600519" not in MARKET_INFO[key].default_symbols
    leading = [item.symbol for item in SYMBOL_CATALOG[key]][:5]
    assert "600519" not in leading
    assert any(item.symbol == "600519" for item in SYMBOL_CATALOG[key])


async def _unreachable_clist(*_args, **_kwargs):
    """东财 clist（含 push2delay 镜像）整体不可达。"""
    raise RuntimeError("东财 clist 不可达")


def _patch_akshare(monkeypatch, *, ths: bool, em_clist=None, ths_members=None, datacenter=None) -> None:
    """把板块数据源换成假数据：新浪没有「半导体」，东财默认不可达，同花顺有。

    ``em_clist`` 用来替换东财 clist 调用（``(fs, fields) -> (原始行, 主机)``），
    ``ths_members`` / ``datacenter`` 分别替换同花顺成分股页与东财数据中心成分表；
    测试里绝不能打真实 HTTP，未显式给假数据的一律当成不可达。
    """
    import akshare as ak

    from app.core.cache import cache

    cache.invalidate("ashare:")
    monkeypatch.setattr(ashare, "_em_clist", em_clist or _unreachable_clist)

    async def _unreachable_ths_members(*_args, **_kwargs):
        raise RuntimeError("同花顺成分股页不可达")

    async def _unreachable_datacenter(*_args, **_kwargs):
        raise RuntimeError("东财数据中心不可达")

    monkeypatch.setattr(ashare, "_ths_board_members", ths_members or _unreachable_ths_members)
    monkeypatch.setattr(
        ashare, "_em_datacenter_members", datacenter or _unreachable_datacenter
    )
    monkeypatch.setattr(
        ak,
        "stock_sector_spot",
        lambda indicator="行业": pd.DataFrame({"板块": ["白酒"], "label": ["hangye_ZA01"]}),
    )

    def _unreachable(*_args, **_kwargs):
        raise RuntimeError("push2 不可达")

    monkeypatch.setattr(ak, "stock_board_industry_name_em", _unreachable)
    monkeypatch.setattr(ak, "stock_board_concept_name_em", _unreachable)
    monkeypatch.setattr(ak, "stock_board_industry_cons_em", _unreachable)
    monkeypatch.setattr(ak, "stock_board_concept_cons_em", _unreachable)
    if not ths:
        monkeypatch.setattr(ak, "stock_board_industry_name_ths", _unreachable)
        monkeypatch.setattr(ak, "stock_board_concept_name_ths", lambda: pd.DataFrame({"name": [], "code": []}))
        return
    monkeypatch.setattr(ak, "stock_board_industry_name_ths", lambda: pd.DataFrame({"name": ["半导体"], "code": ["881121"]}))
    monkeypatch.setattr(ak, "stock_board_concept_name_ths", lambda: pd.DataFrame({"name": ["AI PC"], "code": ["309121"]}))
    monkeypatch.setattr(
        ak,
        "stock_board_industry_summary_ths",
        lambda: pd.DataFrame(
            [
                {
                    "序号": 1,
                    "板块": "半导体",
                    "涨跌幅": 4.31,
                    "总成交量": 4092.82,
                    "总成交额": 3329.51,
                    "净流入": 218.57,
                    "上涨家数": 184,
                    "下跌家数": 4,
                    "领涨股": "斯达半导",
                    "领涨股-涨跌幅": 20.0,
                }
            ]
        ),
    )
    monkeypatch.setattr(
        ak,
        "stock_fund_flow_industry",
        lambda symbol="即时": pd.DataFrame([{"行业": "半导体", "净额": 226.6}]),
    )


async def test_sector_lookup_falls_back_to_ths_board(monkeypatch) -> None:
    """新浪没有「半导体」、东财被限流时，板块名称要能落到同花顺口径。"""
    _patch_akshare(monkeypatch, ths=True)

    label, board, indicator, summary, kind = await ashare._sector_lookup("", "半导体")
    assert (label, board, indicator, kind) == ("881121", "半导体", "行业", "ths")
    assert summary["板块代码"] == "881121"
    assert summary["上涨家数"] == 184
    # 同花顺成交额单位是亿元，统一换算成元
    assert summary["总成交额"] == 3329.51 * ashare.THS_AMOUNT_SCALE


async def test_sector_detail_ths_board_keeps_overview(monkeypatch) -> None:
    """东财全链路不可达时：板块概况仍要完整返回，并说明成分股为什么没有。"""
    _patch_akshare(monkeypatch, ths=True)

    data = await ashare._sector_detail("", "半导体", 20)
    assert data["code"] == "881121"
    assert data["name"] == "半导体"
    assert data["indicator"] == "行业"
    assert data["source"].startswith("akshare:ths:")
    assert data["change_pct"] == 4.31
    assert data["amount"] == 3329.51 * ashare.THS_AMOUNT_SCALE
    assert data["up_count"] == 184
    assert data["down_count"] == 4
    assert data["total_count"] == 188
    assert data["leader"] == "斯达半导"
    assert data["leader_pct"] == 20.0
    assert data["members"] == []
    # 同花顺成分股页 / 东财数据中心 / clist 镜像都要在说明里交代清楚
    assert "同花顺" in data["errors"]["members"]
    assert "东财" in data["errors"]["members"]


async def test_sector_detail_ths_board_borrows_em_members(monkeypatch) -> None:
    """同花顺口径没有成分股接口，但东财同名板块有：成分股要取到而不是留空。

    本机 push2 集群被断连，clist 会回落到 push2delay 镜像，这条链路必须能用。
    """
    members = [
        {"f12": "603290", "f14": "斯达半导", "f2": 82.5, "f3": 20.0, "f4": 13.75,
         "f5": 126897, "f6": 1675296901.53, "f8": 41.16, "f20": 26441129532.0},
        {"f12": "688261", "f14": "东微半导", "f2": 81.37, "f3": 10.71, "f4": 7.87,
         "f5": 23345, "f6": 188423909.0, "f8": 4.2, "f20": 8800000000.0},
    ]
    boards = [
        {"f12": "BK1036", "f14": "半导体", "f2": 2869.78, "f3": 4.35, "f4": 119.54,
         "f6": 333927308087.0, "f8": 4.65, "f20": 15003104768000.0,
         "f104": 182, "f105": 4, "f128": "斯达半导", "f136": 20.0, "f140": "603290"},
    ]
    seen: list[str] = []

    async def fake_clist(fs: str, fields: str):
        seen.append(fs)
        rows = members if fs.startswith("b:") else boards
        return rows, "push2delay.eastmoney.com"

    _patch_akshare(monkeypatch, ths=True, em_clist=fake_clist)

    data = await ashare._sector_detail("", "半导体", 20)
    assert [item["symbol"] for item in data["members"]] == ["603290", "688261"]
    assert data["source"] == "eastmoney:push2delay.eastmoney.com:BK1036"
    assert data["errors"] == {}
    # 概况里的整块口径优先于（可能被 limit 截断的）成分股列表：
    # 板块定位走的是同花顺，家数就按同花顺口径给（184 + 4），不是成分股列表长度
    assert data["total_count"] == 188
    assert data["up_count"] == 184
    assert data["down_count"] == 4
    assert data["amount"] == 3329.51 * ashare.THS_AMOUNT_SCALE
    assert any(fs.startswith("b:BK1036") for fs in seen)


async def test_sector_detail_reports_unknown_board(monkeypatch) -> None:
    """三边都没有的板块名：明确报出找不到，而不是抛一堆底层异常。"""
    _patch_akshare(monkeypatch, ths=False)

    data = await ashare._sector_detail("", "不存在的板块XYZ", 20)
    assert data["members"] == []
    assert "未找到板块" in data["errors"]["board"]
    assert "同花顺" in data["errors"]["board"]


def test_ths_rows_parses_member_table() -> None:
    """同花顺板块详情页的成分股表格：代码 / 名称 / 现价 / 涨跌幅 / 成交额。"""
    html = (
        "<table class=\"m-table\"><tr><th>序号</th><th>代码</th><th>名称</th></tr>"
        "<tr><td>1</td><td><a href=\"http://stockpage.10jqka.com.cn/603316/\">603316</a></td>"
        "<td><a href=\"http://stockpage.10jqka.com.cn/603316\">诚邦股份</a></td>"
        "<td class=\"c-rise\">18.36</td><td class=\"c-rise\">10.01</td><td class=\"c-rise\">1.67</td>"
        "<td>0.00</td><td>8.69</td><td>0.71</td><td>6.05</td><td>4.16亿</td>"
        "<td>2.64亿</td><td>48.52亿</td><td>110.65</td></tr></table>"
    )
    items = ashare._ths_rows(html)
    assert len(items) == 1
    row = items[0]
    assert row["symbol"] == "603316"
    assert row["name"] == "诚邦股份"
    assert row["price"] == 18.36
    assert row["change_pct"] == 10.01
    # 同花顺成分股页的成交额带中文单位，统一换算成元
    assert row["amount"] == 4.16e8
    assert ashare._cn_amount("1200万") == 1.2e7
    assert ashare._cn_amount("") == 0.0


def test_sina_code_maps_each_exchange() -> None:
    assert ashare._sina_code("600519") == "sh600519"
    assert ashare._sina_code("000001") == "sz000001"
    assert ashare._sina_code("300750") == "sz300750"
    assert ashare._sina_code("430047") == "bj430047"
    assert ashare._sina_code("830799") == "bj830799"


async def test_sector_detail_prefers_ths_member_page(monkeypatch) -> None:
    """同花顺成分股页能取到（未被匿名上限截断）时，直接用它的口径，不再混东财。"""
    _patch_akshare(monkeypatch, ths=True)
    calls: list[str] = []

    async def fake_ths_members(code: str, indicator: str, *, limit: int):
        calls.append(f"{code}:{indicator}:{limit}")
        return [
            {
                "symbol": "603290",
                "name": "斯达半导",
                "price": 82.5,
                "change": 13.75,
                "change_pct": 20.0,
                "volume": 0.0,
                "amount": 1.67e9,
                "turnover_rate": 41.16,
                "market_cap": 2.64e10,
            }
        ], False

    async def unexpected_datacenter(**_kwargs):
        raise AssertionError("同花顺口径完整时不应该再去问东财成分表")

    monkeypatch.setattr(ashare, "_ths_board_members", fake_ths_members)
    monkeypatch.setattr(ashare, "_em_datacenter_members", unexpected_datacenter)

    data = await ashare._sector_detail("", "半导体", 20)
    assert calls == ["881121:行业:20"]
    assert [item["symbol"] for item in data["members"]] == ["603290"]
    assert data["source"] == "ths:881121"
    assert data["errors"] == {}


async def test_sector_detail_fills_capped_ths_members_from_datacenter(monkeypatch) -> None:
    """同花顺匿名口径被截断（100 条）时，用东财成分表 + 新浪行情补齐。"""
    _patch_akshare(monkeypatch, ths=True)
    seen: dict[str, object] = {}

    async def fake_ths_members(code: str, indicator: str, *, limit: int):
        return [
            {
                "symbol": "603290",
                "name": "斯达半导",
                "price": 82.5,
                "change": 13.75,
                "change_pct": 20.0,
                "volume": 0.0,
                "amount": 1.67e9,
                "turnover_rate": 41.16,
                "market_cap": 2.64e10,
            }
        ], True

    async def fake_datacenter(*, limit: int, board: str = "", bk_code: str = "", skip=None):
        seen["board"] = board
        seen["limit"] = limit
        seen["skip"] = sorted(skip or [])
        return [
            {
                "symbol": "688261",
                "name": "东微半导",
                "price": 81.37,
                "change": 7.87,
                "change_pct": 10.71,
                "volume": 0.0,
                "amount": 1.88e8,
                "turnover_rate": 0.0,
                "market_cap": 0.0,
            }
        ], "BK1036"

    monkeypatch.setattr(ashare, "_ths_board_members", fake_ths_members)
    monkeypatch.setattr(ashare, "_em_datacenter_members", fake_datacenter)

    data = await ashare._sector_detail("", "半导体", 20)
    assert seen == {"board": "半导体", "limit": 19, "skip": ["603290"]}
    # 合并后按涨跌幅排序
    assert [item["symbol"] for item in data["members"]] == ["603290", "688261"]
    assert data["source"] == "ths:881121＋eastmoney:datacenter"
    assert data["errors"] == {}


async def test_sector_detail_notes_when_ths_page_truncated(monkeypatch) -> None:
    """同花顺被匿名上限截断、东财也补不上时，要说明列表可能不完整。"""
    _patch_akshare(monkeypatch, ths=True)

    async def fake_ths_members(code: str, indicator: str, *, limit: int):
        return [
            {
                "symbol": f"60{index:04d}",
                "name": f"成分股{index}",
                "price": 10.0,
                "change": 0.1,
                "change_pct": 1.0,
                "volume": 0.0,
                "amount": 1e8,
                "turnover_rate": 0.0,
                "market_cap": 0.0,
            }
            for index in range(ashare.THS_MEMBER_MAX_PAGES * ashare.THS_MEMBER_PAGE_SIZE)
        ], True

    monkeypatch.setattr(ashare, "_ths_board_members", fake_ths_members)

    data = await ashare._sector_detail("", "半导体", 300)
    assert len(data["members"]) == 100
    assert "本次只取到 100 只" in data["errors"]["members"]


async def test_sector_flow_falls_back_to_em_mirror(monkeypatch) -> None:
    """push2 集群不可达时，板块资金流要走 clist 镜像，而不是只剩一条报错。"""
    import akshare as ak

    from app.core.cache import cache

    cache.invalidate("ashare:")

    def boom(*_args, **_kwargs):
        raise ConnectionError("push2 不可达")

    monkeypatch.setattr(ak, "stock_sector_fund_flow_rank", boom)
    monkeypatch.setattr(ak, "stock_fund_flow_industry", boom)

    async def fake_clist(fs: str, fields: str):
        assert "m:90 t:2" in fs  # 行业板块口径
        return (
            [
                {"f12": "BK1201", "f14": "综合", "f3": 2.81, "f62": 19853959168.0,
                 "f184": 3.06, "f66": 16044974080.0, "f6": 262734000000.0,
                 "f104": 182, "f105": 4, "f207": "强瑞技术"},
                {"f12": "BK1036", "f14": "半导体", "f3": 4.35, "f62": 18220373248.0,
                 "f184": 5.46, "f66": 13611058432.0, "f6": 333927308087.0,
                 "f104": 184, "f105": 4, "f207": "英集芯"},
            ],
            "push2delay.eastmoney.com",
        )

    monkeypatch.setattr(ashare, "_em_clist", fake_clist)

    items = await ashare._sector_flow()
    # 按主力净额倒序
    assert [item["name"] for item in items] == ["综合", "半导体"]
    assert items[0]["main_net"] == 19853959168.0
    assert items[0]["super_net"] == 16044974080.0
    # 东财口径没有流入 / 流出总额，板块成交额直接取 f6，不能被算成 0
    assert items[0]["amount"] == 262734000000.0
    assert items[0]["companies"] == 186
    assert items[0]["leader"] == "强瑞技术"
    assert "push2delay" in items[0]["source"]


async def test_activity_falls_back_to_em_breadth(monkeypatch) -> None:
    """乐咕活跃度不可用时，涨跌家数要用东财两市口径兜底，不能整片归零。"""
    import akshare as ak

    from app.core.cache import cache

    cache.invalidate("ashare:")

    def boom():
        raise ValueError("No tables found")

    async def fake_ulist(secids: str, fields: str):
        assert "000001" in secids and "399001" in secids
        return [
            {"f12": "000001", "f14": "上证指数", "f104": 1756, "f105": 519, "f106": 77},
            {"f12": "399001", "f14": "深证成指", "f104": 2224, "f105": 611, "f106": 99},
        ]

    monkeypatch.setattr(ak, "stock_market_activity_legu", boom)
    monkeypatch.setattr(ashare, "_em_ulist", fake_ulist)

    data = await ashare._activity()
    assert (data["上涨"], data["下跌"], data["平盘"]) == (3980, 1130, 176)
    assert data["统计来源"] == "东方财富-沪深两市涨跌家数"

    # 两个来源都不可用时仍然抛错，让上层照常标注该区块失败
    async def broken_ulist(*_args, **_kwargs):
        raise RuntimeError("东财聚合接口不可达")

    monkeypatch.setattr(ashare, "_em_ulist", broken_ulist)
    with pytest.raises(RuntimeError):
        await ashare._activity()


async def test_activity_prefers_legu_when_available(monkeypatch) -> None:
    """乐咕口径可用时优先用乐咕（含活跃度等指标），不额外打东财接口。"""
    import akshare as ak

    from app.core.cache import cache

    cache.invalidate("ashare:")
    monkeypatch.setattr(
        ak,
        "stock_market_activity_legu",
        lambda: pd.DataFrame(
            {"item": ["上涨", "下跌", "平盘", "活跃度"], "value": ["100", "50", "10", "3.5%"]}
        ),
    )

    async def must_not_call(*_args, **_kwargs):
        raise AssertionError("乐咕可用时不应调用东财兜底")

    monkeypatch.setattr(ashare, "_em_ulist", must_not_call)

    data = await ashare._activity()
    assert data["上涨"] == "100"
    assert data["活跃度"] == "3.5%"
