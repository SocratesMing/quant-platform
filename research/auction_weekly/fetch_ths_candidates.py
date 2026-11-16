"""Build a broader current main-board/GEM candidate universe from THS industries.

The THS industry page exposes current market cap, PE, and turnover amount. These
fields are used only to choose a research pool; all historical weekly filters are
recomputed from point-in-time price, outstanding shares, and filed EPS.
"""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import akshare as ak
import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
OUTPUT = DATA_DIR / "ths_candidates.json"
ALLOWED_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003", "300", "301")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
    )
}


def parse_amount(text: str) -> float:
    value = text.strip()
    match = re.match(r"([0-9.]+)(亿|万)?", value)
    if not match:
        return 0.0
    number = float(match.group(1))
    unit = match.group(2)
    if unit == "亿":
        number *= 1e8
    elif unit == "万":
        number *= 1e4
    return number


def fetch_page(url: str, retries: int = 3) -> BeautifulSoup:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            response = requests.get(url, headers=HEADERS, timeout=20)
            response.raise_for_status()
            return BeautifulSoup(response.text, "lxml")
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.5 + attempt * 0.8)
    raise RuntimeError(str(last))


def page_count(soup: BeautifulSoup) -> int:
    node = soup.select_one(".page_info")
    if node:
        match = re.search(r"/(\d+)", node.get_text(" ", strip=True))
        if match:
            return max(1, int(match.group(1)))
    return 1


def parse_rows(soup: BeautifulSoup, industry: str) -> list[dict[str, Any]]:
    table = soup.select_one("table.m-table")
    if table is None:
        return []
    headers = [item.get_text(strip=True) for item in table.select("thead th")]
    index = {name: position for position, name in enumerate(headers)}
    output: list[dict[str, Any]] = []
    for row in table.select("tbody tr"):
        cells = [item.get_text(strip=True) for item in row.select("td")]
        if len(cells) < len(headers):
            continue
        symbol = cells[index.get("代码", 1)]
        name = cells[index.get("名称", 2)]
        if not symbol.isdigit() or not symbol.startswith(ALLOWED_PREFIXES) or "ST" in name.upper():
            continue
        market_cap = parse_amount(cells[index.get("流通市值", -1)])
        pe = parse_amount(cells[index.get("市盈率", -1)])
        amount = parse_amount(cells[index.get("成交额", -1)])
        if not (5e9 < market_cap < 5e10) or pe <= 0:
            continue
        output.append(
            {
                "symbol": symbol,
                "name": name,
                "sector": industry,
                "current_market_cap": market_cap,
                "current_pe": pe,
                "current_amount": amount,
            }
        )
    return output


def fetch_industry(name: str, code: str) -> tuple[str, list[dict[str, Any]], str]:
    base = f"https://q.10jqka.com.cn/thshy/detail/code/{code}/"
    try:
        first = fetch_page(base)
        count = page_count(first)
        rows = parse_rows(first, name)
        for page in range(2, count + 1):
            soup = fetch_page(f"{base}page/{page}/")
            rows.extend(parse_rows(soup, name))
            time.sleep(0.05)
        return name, rows, ""
    except Exception as exc:  # noqa: BLE001
        return name, [], f"{type(exc).__name__}: {exc}"


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    industries = ak.stock_board_industry_name_ths()
    names = [
        (str(row["name"]), str(row["code"]))
        for row in industries.to_dict("records")
    ]
    print(f"THS industries: {len(names)}")
    failures: list[dict[str, str]] = []
    by_industry: dict[str, list[dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {
            pool.submit(fetch_industry, name, code): (name, code)
            for name, code in names
        }
        for index, future in enumerate(as_completed(futures), 1):
            name, rows, error = future.result()
            if error:
                failures.append({"industry": name, "error": error})
            by_industry[name] = rows
            if index % 10 == 0 or index == len(names):
                print(f"industry progress {index}/{len(names)}")

    selected: dict[str, dict[str, Any]] = {}
    for rows in by_industry.values():
        for row in sorted(rows, key=lambda item: item["current_amount"], reverse=True)[:10]:
            selected[row["symbol"]] = row

    if len(selected) < 100:
        raise RuntimeError(f"candidate universe too small: {len(selected)}")
    metadata = {
        symbol: {
            "name": row["name"],
            "sector": row["sector"],
            "current_market_cap": row["current_market_cap"],
            "current_pe": row["current_pe"],
            "current_amount": row["current_amount"],
        }
        for symbol, row in selected.items()
    }
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "symbols": sorted(selected),
        "metadata": metadata,
        "industry_sizes": {name: len(rows) for name, rows in by_industry.items()},
        "failures": failures,
    }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"selected {len(selected)} candidates across {len(by_industry)} industries -> {OUTPUT}")


if __name__ == "__main__":
    main()
