"""标的信息本地缓存。

把全部股票 / 期货 / 贵金属 / 外汇 / 港股品种落盘为 parquet，
搜索与筛选全部走本地缓存（毫秒级），避免每输入一个字符就去上游拉全市场快照。

数据来源（akshare，见 https://akshare.akfamily.xyz/index.html）：
  - A 股   : stock_info_a_code_name
  - 美股   : stock_us_spot_em
  - 港股   : stock_hk_spot_em
  - 期货   : futures_display_main_sina
  - 贵金属 / 外汇 : 内置目录（品种集合稳定且很小）

任一上游失败时回落到内置目录，保证缓存始终可用。
"""

from __future__ import annotations

import asyncio
import io
import re
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import httpx
import pandas as pd

from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import MarketKey, SymbolInfo
from app.services.market.base import pick_column, run_blocking
from app.services.market.catalog import MARKET_INFO, SYMBOL_CATALOG

COLUMNS = ["market", "symbol", "name", "exchange", "industry", "currency", "source", "updated_at"]
CATALOG_ONLY = (MarketKey.METALS, MarketKey.FOREX)

WEB_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
TENCENT_A_SHARE_URL = "https://proxy.finance.qq.com/cgi/cgi-bin/rank/hs/getBoardRankList"
SSE_A_SHARE_URL = "https://query.sse.com.cn/sseQuery/commonQuery.do"
SZSE_A_SHARE_URL = "https://www.szse.cn/api/report/ShowReport"
NASDAQ_LISTED_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
NASDAQ_OTHER_LISTED_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"
HKEX_SECURITIES_URL = (
    "https://www.hkex.com.hk/eng/services/trading/securities/securitieslists/ListOfSecurities.xlsx"
)
SINA_FUTURES_SCRIPT_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/view/js/qihuohangqing.js"
)
SINA_FUTURES_DATA_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/"
    "api/json_v2.php/Market_Center.getHQFuturesData"
)


def _has_cjk(text: Any) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", str(text)))


def _http_client() -> httpx.AsyncClient:
    """标的字典专用客户端：直连官方源，绕开可能失效的系统代理。"""
    return httpx.AsyncClient(
        headers={"User-Agent": WEB_USER_AGENT},
        timeout=httpx.Timeout(max(10.0, float(settings.akshare_timeout))),
        follow_redirects=True,
        trust_env=False,
    )


async def _http_get(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    attempts: int = 3,
) -> httpx.Response:
    last_error: Exception | None = None
    for attempt in range(max(1, attempts)):
        try:
            response = await client.get(url, params=params, headers=headers)
            response.raise_for_status()
            return response
        except (httpx.HTTPError, ValueError) as exc:
            last_error = exc
            if attempt + 1 < attempts:
                await asyncio.sleep(0.35 * (2**attempt))
    raise RuntimeError(f"请求 {url} 失败：{type(last_error).__name__}: {last_error}") from last_error


async def _first_source(
    attempts: list[tuple[str, Callable[[], Awaitable[pd.DataFrame]]]],
    *,
    min_rows: int = 1,
) -> tuple[pd.DataFrame, str]:
    errors: list[str] = []
    for source, fetcher in attempts:
        try:
            frame = await fetcher()
            if len(frame.index) >= min_rows:
                return frame, source
            errors.append(f"{source}: 仅返回 {len(frame.index)} 条")
        except Exception as exc:  # noqa: BLE001 - 继续尝试下一数据源
            errors.append(f"{source}: {type(exc).__name__}: {exc}")
    raise RuntimeError("全部来源失败：" + "；".join(errors))


def _exchange_of(market: MarketKey, symbol: str) -> str:
    code = symbol.upper()
    if market is MarketKey.A_SHARE:
        if code.startswith(("6", "9")):
            return "SSE"
        if code.startswith(("4", "8")):
            return "BSE"
        return "SZSE"
    if market is MarketKey.US_STOCK:
        return "US"
    if market is MarketKey.HK_STOCK:
        return "HKEX"
    if market is MarketKey.FUTURES:
        return "CNF"
    return "OTC"


def _clean_us_code(raw: Any) -> str:
    """akshare 美股代码形如 105.AAPL，本地统一保存为 AAPL。"""
    text = str(raw).strip().upper()
    if text.startswith("GB_"):
        return text[3:]
    prefix, separator, suffix = text.partition(".")
    return suffix if separator and prefix.isdigit() else text


def _clean_a_code(raw: Any) -> str:
    text = str(raw).strip()
    if text.endswith(".0"):
        text = text[:-2]
    digits = "".join(ch for ch in text if ch.isdigit())
    return digits.zfill(6) if digits else ""


def _clean_tencent_a_code(raw: Any) -> str:
    text = str(raw).strip().lower()
    if text.startswith(("sh", "sz", "bj")):
        text = text[2:]
    return _clean_a_code(text)


def _clean_hk_code(raw: Any) -> str:
    text = str(raw).strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    return digits.zfill(5) if digits else text


def _parse_us_symbol_directory(nasdaq_content: bytes, other_content: bytes) -> pd.DataFrame:
    def parse(content: bytes, symbol_columns: tuple[str, ...]) -> pd.DataFrame:
        text = content.decode("utf-8-sig", errors="replace")
        raw = pd.read_csv(
            io.StringIO(text),
            sep="|",
            dtype=str,
            keep_default_na=False,
            on_bad_lines="skip",
        )
        symbol_col = pick_column(raw, *symbol_columns)
        name_col = pick_column(raw, "Security Name", "security name")
        test_col = pick_column(raw, "Test Issue", "test issue")
        if symbol_col is None or name_col is None:
            raise ValueError(f"Nasdaq 标的目录列名无法识别：{list(raw.columns)[:8]}")
        if test_col is not None:
            raw = raw[raw[test_col].astype(str).str.upper() == "N"]
        result = pd.DataFrame(
            {
                "symbol": raw[symbol_col].astype(str).str.strip().str.upper(),
                "name": raw[name_col].astype(str).str.strip(),
            }
        )
        return result[
            (result["symbol"] != "")
            & ~result["symbol"].str.contains("FILE CREATION TIME", regex=False)
            & ~result["name"].str.contains("File Creation Time", regex=False)
        ]

    nasdaq = parse(nasdaq_content, ("Symbol", "NASDAQ Symbol"))
    other = parse(other_content, ("ACT Symbol", "NASDAQ Symbol"))
    result = pd.concat([nasdaq, other], ignore_index=True)
    result = result.drop_duplicates(subset=["symbol"], keep="first")
    if len(result) < 1000:
        raise RuntimeError(f"Nasdaq 标的目录仅 {len(result)} 条")
    return result


def _parse_hkex_securities(content: bytes) -> pd.DataFrame:
    raw = pd.read_excel(io.BytesIO(content), skiprows=2, dtype=str)
    code_col = pick_column(raw, "Stock Code", "股票代号", "股份代号")
    name_col = pick_column(raw, "Name of Securities", "证券名称")
    category_col = pick_column(raw, "Category", "类别")
    if code_col is None or name_col is None or category_col is None:
        raise ValueError(f"港交所证券列表列名无法识别：{list(raw.columns)[:8]}")
    raw = raw[raw[category_col].astype(str).str.strip() == "Equity"]
    result = pd.DataFrame(
        {
            "symbol": raw[code_col].map(_clean_hk_code),
            "name": raw[name_col].astype(str).str.strip(),
        }
    )
    result = result[result["symbol"].str.fullmatch(r"\d{5}", na=False)]
    result = result.drop_duplicates(subset=["symbol"])
    if len(result) < 500:
        raise RuntimeError(f"港交所证券列表仅 {len(result)} 条")
    return result


def _preferred_name(row: pd.Series, known_names: dict[str, str]) -> str:
    value = row["name"]
    current = "" if pd.isna(value) else str(value).strip()
    previous_name = known_names.get(str(row["symbol"]), "")
    if not current:
        return previous_name
    if _has_cjk(previous_name) and not _has_cjk(current):
        return previous_name
    return current


class SymbolCache:
    """内存 + parquet 的标的字典。"""

    def __init__(self) -> None:
        self._frame: pd.DataFrame | None = None
        self._loaded_at = 0.0
        self._lock = asyncio.Lock()
        self.last_refresh: str = ""
        self.last_error: str = ""
        self.market_status: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ 读写
    def _catalog_frame(self) -> pd.DataFrame:
        now = datetime.now().isoformat(timespec="seconds")
        rows = [
            {
                "market": market.value,
                "symbol": item.symbol,
                "name": item.name,
                "exchange": item.exchange or _exchange_of(market, item.symbol),
                "industry": item.industry,
                "currency": item.currency or MARKET_INFO[market].currency,
                "source": "catalog",
                "updated_at": now,
            }
            for market, items in SYMBOL_CATALOG.items()
            for item in items
        ]
        return pd.DataFrame(rows, columns=COLUMNS)

    def load(self, *, force: bool = False) -> pd.DataFrame:
        if self._frame is not None and not force:
            return self._frame
        path = settings.symbols_path
        if path.exists():
            try:
                frame = pd.read_parquet(path)
                if not frame.empty:
                    frame = frame.reindex(columns=COLUMNS)
                    self._frame = frame
                    self._loaded_at = time.time()
                    self.last_refresh = str(frame["updated_at"].iloc[0]) if "updated_at" in frame else ""
                    return frame
            except Exception as exc:  # noqa: BLE001
                logger.warning("读取标的缓存失败：{}", exc)
        frame = self._catalog_frame()
        self._frame = frame
        self._loaded_at = time.time()
        return frame

    def _persist(self, frame: pd.DataFrame) -> None:
        path = settings.symbols_path
        tmp = path.with_suffix(path.suffix + ".tmp")
        frame.to_parquet(tmp, index=False)
        tmp.replace(path)

    # ------------------------------------------------------------------ 拉取
    async def _fetch_a_share_tencent(self) -> pd.DataFrame:
        """腾讯证券全量列表：单接口覆盖沪深北，每次刷新约 2 秒。"""
        page_size = 200
        params = {
            "_appver": "11.17.0",
            "board_code": "aStock",
            "sort_type": "price",
            "direct": "down",
            "offset": "0",
            "count": str(page_size),
        }
        async with _http_client() as client:
            first = await _http_get(client, TENCENT_A_SHARE_URL, params=params)
            payload = first.json()
            if payload.get("code") != 0:
                raise RuntimeError(f"腾讯接口返回错误：{payload.get('msg')}")
            data = payload.get("data") or {}
            total = int(data.get("total") or 0)
            rows = list(data.get("rank_list") or [])
            if total <= 0 or not rows:
                raise RuntimeError("腾讯 A 股列表为空")

            semaphore = asyncio.Semaphore(8)

            async def fetch_page(offset: int) -> list[dict[str, Any]]:
                async with semaphore:
                    page_params = {**params, "offset": str(offset)}
                    response = await _http_get(client, TENCENT_A_SHARE_URL, params=page_params)
                    page_payload = response.json()
                if page_payload.get("code") != 0:
                    raise RuntimeError(page_payload.get("msg") or "腾讯分页返回错误")
                return list((page_payload.get("data") or {}).get("rank_list") or [])

            pages = await asyncio.gather(
                *(fetch_page(offset) for offset in range(page_size, total, page_size))
            )
            for page_rows in pages:
                rows.extend(page_rows)

        frame = pd.DataFrame(rows)
        if frame.empty:
            raise RuntimeError("腾讯 A 股列表为空")
        return pd.DataFrame(
            {
                "symbol": frame["code"].map(_clean_tencent_a_code),
                "name": frame["name"].fillna("").astype(str).str.strip(),
            }
        ).query("symbol != ''")

    async def _fetch_a_share_official(self) -> pd.DataFrame:
        """交易所官方列表兜底；北交所历史数据由刷新合并逻辑保留。"""
        sse_headers = {
            "Referer": "https://www.sse.com.cn/assortment/stock/list/share/",
        }
        sse_params = {
            "STOCK_TYPE": "1",
            "REG_PROVINCE": "",
            "CSRC_CODE": "",
            "STOCK_CODE": "",
            "sqlId": "COMMON_SSE_CP_GPJCTPZ_GPLB_GP_L",
            "COMPANY_STATUS": "2,4,5,7,8",
            "type": "inParams",
            "isPagination": "true",
            "pageHelp.cacheSize": "1",
            "pageHelp.beginPage": "1",
            "pageHelp.pageSize": "10000",
            "pageHelp.pageNo": "1",
            "pageHelp.endPage": "1",
        }
        szse_params = {
            "SHOWTYPE": "xlsx",
            "CATALOGID": "1110",
            "TABKEY": "tab1",
        }
        async with _http_client() as client:
            sse_response, szse_response = await asyncio.gather(
                _http_get(client, SSE_A_SHARE_URL, params=sse_params, headers=sse_headers),
                _http_get(client, SZSE_A_SHARE_URL, params=szse_params),
            )

        sse_payload = sse_response.json()
        sse_rows = (sse_payload.get("pageHelp") or {}).get("data") or sse_payload.get("result") or []
        sse_frame = pd.DataFrame(
            [
                {
                    "symbol": _clean_a_code(row.get("A_STOCK_CODE")),
                    "name": str(row.get("SEC_NAME_CN") or "").strip(),
                }
                for row in sse_rows
            ]
        )

        def parse_szse() -> pd.DataFrame:
            raw = pd.read_excel(io.BytesIO(szse_response.content), dtype=str)
            code_col = pick_column(raw, "A股代码", "代码")
            name_col = pick_column(raw, "A股简称", "简称", "名称")
            if code_col is None or name_col is None:
                raise ValueError(f"深交所列表列名无法识别：{list(raw.columns)[:8]}")
            return pd.DataFrame(
                {
                    "symbol": raw[code_col].map(_clean_a_code),
                    "name": raw[name_col].fillna("").astype(str).str.strip(),
                }
            )

        szse_frame = await asyncio.to_thread(parse_szse)
        combined = pd.concat([sse_frame, szse_frame], ignore_index=True)
        combined = combined[combined["symbol"] != ""].drop_duplicates(subset=["symbol"])
        if len(combined) < 1000:
            raise RuntimeError(f"交易所官方 A 股列表仅 {len(combined)} 条")
        return combined

    async def _fetch_a_share_akshare(self) -> pd.DataFrame:
        import akshare as ak  # noqa: PLC0415

        raw = await run_blocking(ak.stock_info_a_code_name)
        code_col = pick_column(raw, "code", "代码", "symbol")
        name_col = pick_column(raw, "name", "名称")
        if code_col is None or name_col is None:
            raise ValueError(f"stock_info_a_code_name 列名无法识别：{list(raw.columns)[:8]}")
        return pd.DataFrame(
            {
                "symbol": raw[code_col].map(_clean_a_code),
                "name": raw[name_col].astype(str).str.strip(),
            }
        )

    async def _fetch_a_share(self) -> tuple[pd.DataFrame, str]:
        return await _first_source(
            [
                ("tencent:a-share", self._fetch_a_share_tencent),
                ("official:sse+szse", self._fetch_a_share_official),
                ("akshare:stock_info_a_code_name", self._fetch_a_share_akshare),
            ],
            min_rows=1000,
        )

    async def _fetch_us_stock_nasdaq(self) -> pd.DataFrame:
        async with _http_client() as client:
            nasdaq_response, other_response = await asyncio.gather(
                _http_get(client, NASDAQ_LISTED_URL),
                _http_get(client, NASDAQ_OTHER_LISTED_URL),
            )
        return await asyncio.to_thread(
            _parse_us_symbol_directory,
            nasdaq_response.content,
            other_response.content,
        )

    async def _fetch_us_stock_em(self) -> pd.DataFrame:
        import akshare as ak  # noqa: PLC0415

        raw = await run_blocking(ak.stock_us_spot_em)
        code_col = pick_column(raw, "代码", "symbol", "code")
        name_col = pick_column(raw, "名称", "name")
        if code_col is None or name_col is None:
            raise ValueError(f"stock_us_spot_em 列名无法识别：{list(raw.columns)[:8]}")
        return pd.DataFrame(
            {
                "symbol": raw[code_col].map(_clean_us_code),
                "name": raw[name_col].astype(str).str.strip(),
            }
        )

    async def _fetch_us_stock_sina(self) -> pd.DataFrame:
        import akshare as ak  # noqa: PLC0415

        raw = await run_blocking(ak.stock_us_spot)
        code_col = pick_column(raw, "symbol", "代码", "code")
        name_col = pick_column(raw, "cname", "中文名称", "name", "名称")
        if code_col is None or name_col is None:
            raise ValueError(f"stock_us_spot 列名无法识别：{list(raw.columns)[:8]}")
        return pd.DataFrame(
            {
                "symbol": raw[code_col].map(_clean_us_code),
                "name": raw[name_col].astype(str).str.strip(),
            }
        )

    async def _fetch_us_stock(self) -> tuple[pd.DataFrame, str]:
        return await _first_source(
            [
                ("nasdaqtrader:symbol-directory", self._fetch_us_stock_nasdaq),
                ("akshare:stock_us_spot_em", self._fetch_us_stock_em),
                ("akshare:stock_us_spot", self._fetch_us_stock_sina),
            ],
            min_rows=1000,
        )

    async def _fetch_hk_stock_hkex(self) -> pd.DataFrame:
        async with _http_client() as client:
            response = await _http_get(client, HKEX_SECURITIES_URL)
        return await asyncio.to_thread(_parse_hkex_securities, response.content)

    async def _fetch_hk_stock_em(self) -> pd.DataFrame:
        import akshare as ak  # noqa: PLC0415

        raw = await run_blocking(ak.stock_hk_spot_em)
        code_col = pick_column(raw, "代码", "symbol", "code")
        name_col = pick_column(raw, "名称", "name")
        if code_col is None or name_col is None:
            raise ValueError(f"stock_hk_spot_em 列名无法识别：{list(raw.columns)[:8]}")
        return pd.DataFrame(
            {
                "symbol": raw[code_col].map(_clean_hk_code),
                "name": raw[name_col].astype(str).str.strip(),
            }
        )

    async def _fetch_hk_stock_sina(self) -> pd.DataFrame:
        import akshare as ak  # noqa: PLC0415

        raw = await run_blocking(ak.stock_hk_spot)
        code_col = pick_column(raw, "代码", "symbol", "code")
        name_col = pick_column(raw, "中文名称", "名称", "name")
        if code_col is None or name_col is None:
            raise ValueError(f"stock_hk_spot 列名无法识别：{list(raw.columns)[:8]}")
        return pd.DataFrame(
            {
                "symbol": raw[code_col].map(_clean_hk_code),
                "name": raw[name_col].astype(str).str.strip(),
            }
        )

    async def _fetch_hk_stock(self) -> tuple[pd.DataFrame, str]:
        return await _first_source(
            [
                ("hkex:list-of-securities", self._fetch_hk_stock_hkex),
                ("akshare:stock_hk_spot_em", self._fetch_hk_stock_em),
                ("akshare:stock_hk_spot", self._fetch_hk_stock_sina),
            ],
            min_rows=500,
        )

    async def _fetch_futures_sina(self) -> pd.DataFrame:
        """并发拉取新浪品种目录与主力连续合约，规避 akshare 的 20 秒总超时。"""
        async with _http_client() as client:
            script_response = await _http_get(client, SINA_FUTURES_SCRIPT_URL)
            script = script_response.content.decode("gb18030", errors="ignore")
            active_script = "\n".join(line.split("//", 1)[0] for line in script.splitlines())
            nodes = list(
                dict.fromkeys(
                    re.findall(r"['\"]([a-z][a-z0-9_]*_qh)['\"]", active_script, flags=re.IGNORECASE)
                )
            )
            if not nodes:
                raise RuntimeError("新浪期货品种目录为空")

            semaphore = asyncio.Semaphore(10)

            async def fetch_node(node: str) -> list[dict[str, Any]]:
                async with semaphore:
                    response = await _http_get(
                        client,
                        SINA_FUTURES_DATA_URL,
                        params={
                            "page": "1",
                            "num": "20",
                            "sort": "position",
                            "asc": "0",
                            "node": node,
                            "base": "futures",
                        },
                        attempts=2,
                    )
                    payload = response.json()
                return payload if isinstance(payload, list) else []

            outcomes = await asyncio.gather(
                *(fetch_node(node) for node in nodes),
                return_exceptions=True,
            )

        rows: list[dict[str, Any]] = []
        failures: list[str] = []
        for node, outcome in zip(nodes, outcomes, strict=True):
            if isinstance(outcome, Exception):
                failures.append(f"{node}: {type(outcome).__name__}: {outcome}")
                continue
            for row in outcome:
                symbol = str(row.get("symbol") or "").strip().upper()
                name = str(row.get("name") or "").strip()
                if symbol.endswith("0") and "连续" in name:
                    rows.append(
                        {
                            "symbol": symbol,
                            "name": name or symbol,
                            "exchange": str(row.get("exchange") or ""),
                        }
                    )
                    break
        if len(rows) < 20:
            detail = failures[0] if failures else "未发现连续合约"
            raise RuntimeError(f"新浪期货主力列表仅 {len(rows)} 条：{detail}")

        frame = pd.DataFrame(rows).drop_duplicates(subset=["symbol"])
        return frame[["symbol", "name"]]

    async def _fetch_futures_akshare(self) -> pd.DataFrame:
        import akshare as ak  # noqa: PLC0415

        raw = await run_blocking(ak.futures_display_main_sina)
        code_col = pick_column(raw, "symbol", "代码", "合约代码")
        name_col = pick_column(raw, "name", "名称", "品种")
        if code_col is None or name_col is None:
            raise ValueError(f"futures_display_main_sina 列名无法识别：{list(raw.columns)[:8]}")
        return pd.DataFrame(
            {
                "symbol": raw[code_col].astype(str).str.strip().str.upper(),
                "name": raw[name_col].astype(str).str.strip(),
            }
        )

    async def _fetch_futures(self) -> tuple[pd.DataFrame, str]:
        return await _first_source(
            [
                ("sina:futures-main-direct", self._fetch_futures_sina),
                ("akshare:futures_display_main_sina", self._fetch_futures_akshare),
            ],
            min_rows=20,
        )

    async def refresh(
        self, markets: list[MarketKey] | None = None, *, max_symbols: int | None = None
    ) -> dict[str, Any]:
        """从上游刷新标的字典并落盘；单个市场失败不影响其它市场。"""
        async with self._lock:
            targets = markets or [MarketKey(item) for item in settings.sync_markets if item]
            limit = max_symbols or settings.symbols_max
            now = datetime.now().isoformat(timespec="seconds")
            frames: list[pd.DataFrame] = []
            detail: dict[str, Any] = {}
            run_status: dict[str, dict[str, Any]] = {}
            errors: list[str] = []
            previous = self.load(force=True).copy()

            fetchers = {
                MarketKey.A_SHARE: self._fetch_a_share,
                MarketKey.US_STOCK: self._fetch_us_stock,
                MarketKey.HK_STOCK: self._fetch_hk_stock,
                MarketKey.FUTURES: self._fetch_futures,
            }

            for market in targets:
                previous_block = previous[previous["market"] == market.value]
                base = self._catalog_frame()
                base = base[base["market"] == market.value]
                fetcher = fetchers.get(market)
                if fetcher is None or market in CATALOG_ONLY:
                    frames.append(base)
                    detail[market.value] = len(base)
                    run_status[market.value] = {
                        "state": "success",
                        "updated_at": now,
                        "last_success_at": now,
                        "source": "catalog",
                        "error": "",
                    }
                    continue
                try:
                    raw, source = await fetcher()
                    raw = raw.dropna(subset=["symbol"]).drop_duplicates(subset=["symbol"])
                    raw = raw.head(limit)
                    block = pd.DataFrame(
                        {
                            "market": market.value,
                            "symbol": raw["symbol"].astype(str),
                            "name": raw["name"].fillna("").astype(str),
                            "exchange": raw["symbol"].map(
                                lambda value, target=market: _exchange_of(target, value)
                            ),
                            "industry": "",
                            "currency": MARKET_INFO[market].currency,
                            "source": source,
                            "updated_at": now,
                        }
                    )
                    # 内置目录补充行业等人工信息；中文名不应被官方英文名覆盖。
                    known = pd.concat([previous_block, base], ignore_index=True)
                    industry_map = dict(zip(known["symbol"], known["industry"], strict=False))
                    block["industry"] = block["symbol"].map(industry_map).fillna("")
                    name_map = {
                        str(symbol): str(name)
                        for symbol, name in zip(known["symbol"], known["name"], strict=False)
                        if str(name).strip()
                    }
                    block["name"] = block.apply(
                        _preferred_name,
                        axis=1,
                        known_names=name_map,
                    )
                    merged = pd.concat([previous_block, base, block], ignore_index=True)
                    merged = merged.drop_duplicates(subset=["symbol"], keep="last")
                    frames.append(merged)
                    detail[market.value] = len(merged)
                    run_status[market.value] = {
                        "state": "success",
                        "updated_at": now,
                        "last_success_at": now,
                        "source": source,
                        "error": "",
                    }
                except Exception as exc:  # noqa: BLE001
                    message = f"{market.value}: {type(exc).__name__}: {exc}"
                    errors.append(message)
                    previous_status = self.market_status.get(market.value, {})
                    run_status[market.value] = {
                        "state": "failed",
                        "updated_at": now,
                        "last_success_at": str(previous_status.get("last_success_at") or ""),
                        "error": message,
                    }
                    logger.warning("标的字典刷新失败 {}：{}", market.value, exc)
                    fallback = previous_block if not previous_block.empty else base
                    frames.append(fallback)
                    detail[market.value] = len(fallback)

            frame = pd.concat(frames, ignore_index=True) if frames else self._catalog_frame()
            frame = frame.drop_duplicates(subset=["market", "symbol"], keep="last")
            self._persist(frame)
            self._frame = frame
            self._loaded_at = time.time()
            self.last_refresh = now
            self.market_status.update(run_status)
            self.last_error = "；".join(errors)
            return {
                "total": int(len(frame)),
                "markets": detail,
                "market_status": {
                    market: dict(value) for market, value in self.market_status.items()
                },
                "updated_at": now,
            }

    # ------------------------------------------------------------------ 查询
    def search(
        self, keyword: str, market: MarketKey | None = None, limit: int = 30
    ) -> list[SymbolInfo]:
        frame = self.load()
        if market is not None:
            frame = frame[frame["market"] == market.value]
        if frame.empty:
            return []

        text = keyword.strip().upper()
        if not text:
            head = frame.head(limit)
        else:
            symbols = frame["symbol"].astype(str).str.upper()
            names = frame["name"].astype(str).str.upper()
            industries = frame["industry"].fillna("").astype(str).str.upper()
            mask = (
                symbols.str.contains(text, regex=False, na=False)
                | names.str.contains(text, regex=False, na=False)
                | industries.str.contains(text, regex=False, na=False)
            )
            subset = frame[mask].copy()
            if subset.empty:
                return []
            subset["__score"] = 60
            upper_symbols = subset["symbol"].astype(str).str.upper()
            upper_names = subset["name"].astype(str).str.upper()
            upper_industries = subset["industry"].fillna("").astype(str).str.upper()
            subset.loc[upper_industries.str.contains(text, regex=False, na=False), "__score"] = 50
            subset.loc[upper_names.str.contains(text, regex=False, na=False), "__score"] = 30
            subset.loc[upper_symbols.str.contains(text, regex=False, na=False), "__score"] = 20
            subset.loc[upper_symbols.str.startswith(text, na=False), "__score"] = 10
            subset.loc[upper_symbols == text, "__score"] = 0
            head = subset.sort_values(["__score", "market", "symbol"]).head(limit)

        order = {key.value: index for index, key in enumerate(MARKET_INFO)}
        items = [
            SymbolInfo(
                symbol=str(row["symbol"]),
                name=str(row["name"]),
                market=MarketKey(row["market"]),
                exchange=str(row["exchange"] or ""),
                currency=str(row["currency"] or ""),
                industry=str(row["industry"] or ""),
                extra={"source": str(row["source"] or "")},
            )
            for _, row in head.iterrows()
        ]
        items.sort(key=lambda item: order.get(item.market.value, 99))
        return items

    def stats(self) -> dict[str, Any]:
        frame = self.load()
        counts: dict[str, int] = {}
        if not frame.empty:
            counts = {
                str(key): int(value)
                for key, value in frame["market"].value_counts().to_dict().items()
            }
        path = settings.symbols_path
        return {
            "total": int(len(frame)),
            "markets": counts,
            "file": str(path),
            "size_bytes": path.stat().st_size if path.exists() else 0,
            "updated_at": self.last_refresh,
            "refresh_hours": settings.symbols_refresh_hours,
            "stale": self.is_stale(),
            "market_status": {
                market: dict(value) for market, value in self.market_status.items()
            },
            "last_error": self.last_error,
        }

    def is_stale(self) -> bool:
        if not self.last_refresh:
            return True
        try:
            stamp = datetime.fromisoformat(self.last_refresh)
        except ValueError:
            return True
        age = (datetime.now() - stamp).total_seconds()
        if age > max(1, settings.symbols_refresh_hours) * 3600:
            return True
        return any(value.get("state") == "failed" for value in self.market_status.values())


symbol_cache = SymbolCache()
