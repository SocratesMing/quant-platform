"""Generate the live Monday-after-auction five-stock signal.

The command refuses to run before 09:25, on non-Monday dates, without an
auction price, or with fewer than five eligible names.  Historical research
uses Monday open as the auction proxy; live output requires a real 09:25 quote.

Examples::

    backend/.venv/Scripts/python.exe research/auction_weekly/signal_today.py
    backend/.venv/Scripts/python.exe research/auction_weekly/signal_today.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time as time_module
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import akshare as ak
import pandas as pd
import py_mini_racer
import requests
from akshare.datasets import get_ths_js
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
BACKEND = REPO / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import settings
from app.services.appconfig.store import app_config
from app.services.market.auction import AuctionSnapshotError, auction_service
from fetch_ths_candidates import fetch_industry
from strategy import (
    select_weekly_five,
    technical_components,
    weights_from_params,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
UNIVERSE_FILE = ROOT / "data" / "ths_candidates.json"
OUTPUT_DIR = ROOT / "results" / "live"
ALLOWED_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003", "300", "301")
MIN_CAP = 5_000_000_000.0
MAX_CAP = 50_000_000_000.0
THS_FLOW_REFERER = "http://data.10jqka.com.cn/funds/hyzjl/"
THS_BASE_FLOW_URL = (
    "http://data.10jqka.com.cn/funds/hyzjl/field/"
    "tradezdf/order/desc/ajax/1/free/1/"
)
THS_FIVE_DAY_FLOW_URL = (
    "http://data.10jqka.com.cn/funds/hyzjl/board/5/field/je/"
    "order/desc/page/1/ajax/1/free/1/"
)


class SignalUnavailable(RuntimeError):
    """The requested signal cannot be emitted with compliant real data."""


def allowed_board(symbol: str) -> bool:
    return str(symbol).zfill(6).startswith(ALLOWED_PREFIXES)


def parse_amount(value: Any) -> float:
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else 0.0
    text = str(value or "").strip().replace(",", "")
    match = re.search(r"([-+]?[0-9]+(?:\.[0-9]+)?)\s*(亿|万)?", text)
    if match is None:
        return 0.0
    number = float(match.group(1))
    if match.group(2) == "亿":
        number *= 1e8
    elif match.group(2) == "万":
        number *= 1e4
    return number


def parse_ths_flow_amount(value: Any) -> float:
    """THS industry-flow tables report bare numbers in 亿元."""
    text = str(value or "").strip()
    if isinstance(value, (int, float)) or not re.search(r"[亿万]", text):
        return parse_amount(value) * 1e8
    return parse_amount(value)


def _normalize_ths_industry_flow_frame(frame: pd.DataFrame) -> pd.DataFrame:
    name_column = next(
        (column for column in frame.columns if "行业" in str(column)),
        None,
    )
    net_column = next(
        (column for column in frame.columns if "净额" in str(column)),
        None,
    )
    if name_column is None or net_column is None:
        raise SignalUnavailable("同花顺 5 日行业资金流表格字段变化")

    data = pd.DataFrame(
        {
            "行业": frame[name_column].astype(str).str.strip(),
            "main_net_inflow": frame[net_column].map(parse_ths_flow_amount),
            "industry_code": "",
        }
    )
    data = data[
        (data["行业"] != "")
        & (data["行业"].str.lower() != "nan")
        & data["main_net_inflow"].notna()
    ]
    if data.empty:
        raise SignalUnavailable("同花顺 5 日行业资金流为空")
    return data.sort_values("main_net_inflow", ascending=False).reset_index(drop=True)


def parse_ths_industry_flow_html(html: str) -> pd.DataFrame:
    """Parse the five-day industry table without relying on its removed page_info span."""
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table")
    if table is None:
        raise SignalUnavailable("同花顺 5 日行业资金流页面没有数据表")
    headers = [
        header.get_text(" ", strip=True)
        for header in table.select("thead th")
    ]
    name_index = next(
        (index for index, header in enumerate(headers) if "行业" in header),
        None,
    )
    net_index = next(
        (index for index, header in enumerate(headers) if "净额" in header),
        None,
    )
    if name_index is None or net_index is None:
        raise SignalUnavailable("同花顺 5 日行业资金流表格字段变化")

    records: list[dict[str, Any]] = []
    for row in table.select("tbody tr"):
        cells = row.find_all("td")
        if len(cells) <= max(name_index, net_index):
            continue
        name = cells[name_index].get_text(" ", strip=True)
        if not name:
            continue
        link = cells[name_index].find("a", href=True)
        match = re.search(r"/detail/code/(\d+)", str(link.get("href") if link else ""))
        records.append(
            {
                "行业": name,
                "main_net_inflow": parse_ths_flow_amount(
                    cells[net_index].get_text(" ", strip=True)
                ),
                "industry_code": match.group(1) if match else "",
            }
        )
    if not records:
        raise SignalUnavailable("同花顺 5 日行业资金流为空")
    return pd.DataFrame(records).sort_values(
        "main_net_inflow", ascending=False
    ).reset_index(drop=True)


def _load_ths_js() -> str:
    return Path(get_ths_js("ths.js")).read_text(encoding="utf-8")


def _fetch_ths_industry_flow_page(timeout: int) -> pd.DataFrame:
    js_code = py_mini_racer.MiniRacer()
    js_code.eval(_load_ths_js())
    headers = {
        "Accept": "text/html, */*; q=0.01",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "hexin-v": js_code.call("v"),
        "Host": "data.10jqka.com.cn",
        "Pragma": "no-cache",
        "Referer": THS_FLOW_REFERER,
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "X-Requested-With": "XMLHttpRequest",
    }
    with requests.Session() as session:
        # A landing request establishes the same browser context as the web page
        # and materially reduces the intermittent anti-bot redirect page.
        session.get(THS_FLOW_REFERER, headers=headers, timeout=timeout).raise_for_status()
        # The live page's JS normally issues this request before the five-day
        # query. Repeating it keeps the anti-bot token warm and is required on
        # this host, where skipping it intermittently returns an empty table.
        session.get(THS_BASE_FLOW_URL, headers=headers, timeout=timeout).raise_for_status()
        response = session.get(THS_FIVE_DAY_FLOW_URL, headers=headers, timeout=timeout)
        response.raise_for_status()
    # The endpoint declares no reliable charset; its historical pages are GBK.
    html = response.content.decode("gbk", errors="replace")
    return parse_ths_industry_flow_html(html)


def fetch_top_sector_flows(limit: int = 5) -> pd.DataFrame:
    """THS five-day industry main-fund net inflow, ranked in CNY amount.

    AKShare currently assumes a ``page_info`` span that the live endpoint no
    longer returns.  Fetch the net-amount-sorted first page directly and retry
    transient anti-bot pages before falling back to AKShare.
    """
    errors: list[str] = []
    timeout = max(5, int(settings.akshare_timeout))
    for attempt in range(3):
        try:
            data = _fetch_ths_industry_flow_page(timeout)
            break
        except Exception as exc:  # noqa: BLE001 - retry upstream anti-bot pages
            errors.append(f"attempt {attempt + 1}: {type(exc).__name__}: {exc}")
            if attempt < 2:
                time_module.sleep(0.8 * (attempt + 1))
    else:
        try:
            frame = ak.stock_fund_flow_industry(symbol="5日排行")
            data = _normalize_ths_industry_flow_frame(frame)
        except Exception as exc:
            errors.append(f"akshare: {type(exc).__name__}: {exc}")
            raise SignalUnavailable(
                "同花顺 5 日行业资金流获取失败：" + "；".join(errors)
            ) from exc

    data = data[data["main_net_inflow"] > 0].sort_values(
        "main_net_inflow", ascending=False
    )
    if len(data) < limit:
        raise SignalUnavailable(f"净流入为正的行业不足 {limit} 个")
    return data.head(limit).reset_index(drop=True)


def load_cached_metadata() -> dict[str, dict[str, Any]]:
    if not UNIVERSE_FILE.exists():
        return {}
    payload = json.loads(UNIVERSE_FILE.read_text(encoding="utf-8"))
    return {
        str(symbol): dict(row)
        for symbol, row in (payload.get("metadata") or {}).items()
        if isinstance(row, dict)
    }


def candidate_rows_for_sectors(
    sectors: list[str],
    *,
    cached: dict[str, dict[str, Any]],
    workers: int = 3,
    sector_codes: dict[str, str] | None = None,
) -> pd.DataFrame:
    """Fetch current compliant names for each of the top-five industries."""
    code_by_name = {
        str(name): str(code)
        for name, code in (sector_codes or {}).items()
        if str(code).strip()
    }
    missing = [name for name in sectors if name not in code_by_name]
    if missing:
        try:
            industry_frame = ak.stock_board_industry_name_ths()
            code_by_name.update(
                {
                    str(row["name"]): str(row["code"])
                    for row in industry_frame.to_dict("records")
                }
            )
        except Exception as exc:
            raise SignalUnavailable(f"同花顺行业代码表获取失败：{exc}") from exc

    missing = [name for name in sectors if name not in code_by_name]
    if missing:
        raise SignalUnavailable(f"行业代码表缺少：{', '.join(missing)}")

    rows: list[dict[str, Any]] = []
    failures: list[str] = []
    with ThreadPoolExecutor(max_workers=max(1, min(5, workers))) as pool:
        futures = {
            pool.submit(fetch_industry, name, code_by_name[name]): name
            for name in sectors
        }
        for future in as_completed(futures):
            name, items, error = future.result()
            if error:
                failures.append(f"{name}: {error}")
            rows.extend(items)

    # A partial page fetch is allowed only when the cached universe still
    # supplies enough independently checked names for that exact industry.
    fetched_sectors = {str(row["sector"]) for row in rows}
    for name in sectors:
        if name in fetched_sectors:
            continue
        rows.extend(
            {
                **row,
                "symbol": symbol,
                "sector": name,
            }
            for symbol, row in cached.items()
            if str(row.get("sector")) == name
        )
    if failures:
        rows.append({"fetch_warnings": failures})

    data = pd.DataFrame([row for row in rows if "symbol" in row])
    if data.empty:
        raise SignalUnavailable("前 5 净流入行业没有取得任何候选股")
    data["symbol"] = data["symbol"].astype(str).str.zfill(6)
    data = data[data["symbol"].map(allowed_board)]
    data["name"] = data["name"].astype(str)
    data = data[~data["name"].str.upper().str.contains("ST", regex=False)]
    data["current_market_cap"] = data["current_market_cap"].map(parse_amount)
    data["current_pe"] = data["current_pe"].map(parse_amount)
    data["current_amount"] = data["current_amount"].map(parse_amount)
    data = data[
        (data["current_market_cap"] > MIN_CAP)
        & (data["current_market_cap"] < MAX_CAP)
        & (data["current_pe"] > 0)
    ]
    return data.drop_duplicates("symbol", keep="last").reset_index(drop=True)


def fetch_auction_snapshot(
    symbols: list[str],
    *,
    provider: Any | None = None,
    stage: str = "final",
) -> dict[str, dict[str, Any]]:
    """Official Fuyao auction snapshot: /api/a-share/auction/snapshot."""
    try:
        snapshots = auction_service.fetch_sync(
            symbols,
            stage=stage,
            provider=provider,
        )
    except AuctionSnapshotError as exc:
        raise SignalUnavailable(f"Fuyao 集合竞价快照获取失败：{exc}") from exc
    return {
        symbol: {
            **snapshot.to_dict(),
            "previous_close": snapshot.pre_close_price,
        }
        for symbol, snapshot in snapshots.items()
    }


def _provider() -> Any:
    app_config.apply()
    if not settings.fuyao_api_key.strip():
        raise SignalUnavailable("Fuyao API Key 未配置，无法使用官方 marketdb SDK")
    try:
        from marketdb.providers import RestProvider
    except ImportError as exc:  # pragma: no cover
        raise SignalUnavailable("Fuyao marketdb SDK 未安装") from exc
    return RestProvider(
        base_url="https://fuyao.aicubes.cn",
        api_key=settings.fuyao_api_key,
        timeout=settings.fuyao_timeout,
        max_retries=3,
        backoff_seconds=1.0,
        min_interval_seconds=0.2,
    )


def fetch_history_fuyao(
    symbol: str,
    signal_date: date,
    *,
    provider: Any,
    previous_close: float,
) -> pd.DataFrame:
    """Fetch forward-adjusted daily history and align it to the auction price."""
    end_dt = datetime.combine(signal_date, time(0, 0), tzinfo=SHANGHAI)
    start_dt = end_dt - pd.Timedelta(days=300)
    thscode = f"{symbol}.SH" if symbol.startswith(("5", "6", "9")) else f"{symbol}.SZ"
    try:
        rows = provider.historical(
            thscode=thscode,
            start_ms=round(start_dt.timestamp() * 1000),
            end_ms=round(end_dt.timestamp() * 1000) - 1,
            interval="1d",
            adjust="forward",
        )
    except Exception as exc:
        raise SignalUnavailable(f"Fuyao SDK 历史行情失败 {symbol}：{exc}") from exc
    parsed: list[dict[str, Any]] = []
    for item in rows:
        try:
            stamp = int(item["date_ms"])
            close = float(item["close_price"])
        except (KeyError, TypeError, ValueError):
            continue
        if close <= 0:
            continue
        parsed.append(
            {
                "date": datetime.fromtimestamp(stamp / 1000, tz=SHANGHAI).date(),
                "open": float(item.get("open_price") or close),
                "high": float(item.get("high_price") or close),
                "low": float(item.get("low_price") or close),
                "close": close,
                "volume": float(item.get("volume") or 0.0),
            }
        )
    frame = pd.DataFrame(parsed).sort_values("date").tail(140)
    if len(frame) < 80:
        raise SignalUnavailable(f"{symbol} 可用历史不足 80 天")
    latest_close = float(frame["close"].iloc[-1])
    scale = previous_close / latest_close
    for column in ("open", "high", "low", "close"):
        frame[column] = frame[column].astype(float) * scale
    return frame.drop(columns=["date"]).reset_index(drop=True)


def build_candidates(
    rows: pd.DataFrame,
    auctions: dict[str, dict[str, Any]],
    signal_date: date,
    *,
    provider: Any,
    workers: int = 6,
) -> pd.DataFrame:
    histories: dict[str, pd.DataFrame] = {}

    def one(row: pd.Series) -> tuple[str, pd.DataFrame | None, str]:
        symbol = str(row["symbol"])
        auction = auctions.get(symbol)
        if auction is None:
            return symbol, None, "Fuyao 竞价快照没有该股票"
        try:
            return (
                symbol,
                fetch_history_fuyao(
                    symbol,
                    signal_date,
                    provider=provider,
                    previous_close=float(auction["previous_close"]),
                ),
                "",
            )
        except Exception as exc:  # noqa: BLE001
            return symbol, None, str(exc)

    errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(one, row) for _, row in rows.iterrows()]
        for future in as_completed(futures):
            symbol, history, error = future.result()
            if history is None:
                errors[symbol] = error
            else:
                histories[symbol] = history

    output: list[dict[str, Any]] = []
    for _, row in rows.iterrows():
        symbol = str(row["symbol"])
        history = histories.get(symbol)
        auction = auctions.get(symbol)
        if history is None or auction is None:
            continue
        components = technical_components(history, float(auction["auction_price"]))
        if components is None:
            continue
        float_market_cap = float(auction.get("float_market_cap") or 0.0)
        output.append(
            {
                **row.to_dict(),
                **auction,
                "current_market_cap": float_market_cap or row["current_market_cap"],
                **components,
            }
        )
    frame = pd.DataFrame(output)
    frame.attrs["errors"] = errors
    return frame


def enforce_signal_time(now: datetime, *, force: bool = False) -> date:
    if force:
        return now.date()
    if now.weekday() != 0:
        raise SignalUnavailable("本策略仅在周一输出；如需补算请显式使用 --force")
    if now.time() < time(9, 25):
        raise SignalUnavailable("当前尚未完成 09:25 集合竞价，拒绝用昨日收盘冒充竞价数据")
    return now.date()


def generate_signal(
    *,
    now: datetime | None = None,
    force: bool = False,
    weights: dict[str, float] | None = None,
    workers: int = 6,
) -> dict[str, Any]:
    now = now or datetime.now(SHANGHAI)
    signal_date = enforce_signal_time(now, force=force)
    sector_flows = fetch_top_sector_flows(5)
    sectors = sector_flows["行业"].astype(str).tolist()
    sector_codes = {
        str(row["行业"]): str(row.get("industry_code") or "")
        for _, row in sector_flows.iterrows()
    }
    cached = load_cached_metadata()
    rows = candidate_rows_for_sectors(
        sectors,
        cached=cached,
        workers=workers,
        sector_codes=sector_codes,
    )
    provider = _provider()
    auctions = fetch_auction_snapshot(
        rows["symbol"].astype(str).tolist(), provider=provider, stage="final"
    )
    candidates = build_candidates(
        rows,
        auctions,
        signal_date,
        provider=provider,
        workers=workers,
    )
    candidates = candidates[
        (candidates["current_market_cap"] > MIN_CAP)
        & (candidates["current_market_cap"] < MAX_CAP)
        & (candidates["current_pe"] > 0)
    ]
    if len(candidates) < 5:
        detail = candidates.attrs.get("errors") or {}
        sample = list(detail.items())[:5]
        raise SignalUnavailable(
            f"完成竞价和指标计算后仅 {len(candidates)} 只合格股票，少于 5 只；"
            f"示例原因={sample}"
        )
    selected = select_weekly_five(candidates, weights or weights_from_params())
    sector_payload = [
        {
            "name": str(row["行业"]),
            "main_net_inflow": float(row["main_net_inflow"]),
            "period": "5日",
            "source": "同花顺行业资金流",
        }
        for _, row in sector_flows.iterrows()
    ]
    return {
        "signal_date": signal_date.isoformat(),
        "generated_at": now.isoformat(timespec="seconds"),
        "status": "ok",
        "schedule": "Monday 09:25 auction completed; exit at final close of week",
        "sector_rank_metric": "5-day main-fund net inflow amount (CNY)",
        "top_sectors": sector_payload,
        "score_weights": weights or weights_from_params(),
        "picks": [
            {
                "rank": index + 1,
                "symbol": row.symbol,
                "name": row["name"],
                "sector": row["sector"],
                "auction_price": round(float(row.auction_price), 4),
                "auction_gap": round(float(row.auction), 6),
                "auction_volume": float(row.auction_volume),
                "auction_amount": float(row.auction_amount),
                "auction_unmatched": float(row.auction_unmatched),
                "auction_turnover_pct": float(row.auction_turnover_pct),
                "auction_yesterday_ratio_pct": float(row.auction_yesterday_ratio_pct),
                "auction_volume_ratio": float(row.auction_volume_ratio),
                "open_price": float(row.open_price),
                "score": round(float(row.score), 6),
                "components": {
                    component: round(float(getattr(row, component)), 6)
                    for component in ("boll", "macd", "ema", "kdj", "adx")
                },
                "market_cap": round(float(row.current_market_cap), 2),
                "pe_ttm": round(float(row.current_pe), 4),
            }
            for index, row in selected.iterrows()
        ],
        "data_sources": {
            "auction": "Fuyao /api/a-share/auction/snapshot?stage=final",
            "history": "Fuyao marketdb SDK，日线 forward adjust",
            "sector_flow": "同花顺 5 日行业主力净流入金额",
            "market_cap_pe": "同花顺行业成分页当前流通市值与市盈率",
        },
        "limitations": [
            "仿真在 09:26 按最新行情撮合，实际成交价仍可能与 09:25 竞价价不同。",
            "行业成分页未给出点时历史行业归属，实盘信号使用当前行业归属。",
            "PE 使用同花顺行业成分页当前口径；历史回测使用当时可用 EPS。",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="周一集合竞价后输出恰好 5 只股票")
    parser.add_argument("--force", action="store_true", help="跳过周一/09:25 时间检查，仅用于补算")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写入 results/live")
    parser.add_argument("--workers", type=int, default=6, help="Fuyao 并发数")
    args = parser.parse_args()
    try:
        payload = generate_signal(force=args.force, workers=args.workers)
    except SignalUnavailable as exc:
        print(json.dumps({"status": "unavailable", "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(2) from exc
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    if not args.dry_run:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUTPUT_DIR / f"{payload['signal_date']}.json").write_text(rendered, encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
