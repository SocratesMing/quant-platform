"""六大市场的元数据与内置品种目录。

目录用于：搜索兜底、合成行情、以及前端首屏的默认品种。
"""

from __future__ import annotations

from app.schemas.market import MarketInfo, MarketKey, Period, SymbolInfo

DEFAULT_PERIODS: list[Period] = [
    Period.M1,
    Period.M5,
    Period.M15,
    Period.M30,
    Period.H1,
    Period.D1,
    Period.W1,
]

MARKET_INFO: dict[MarketKey, MarketInfo] = {
    MarketKey.A_SHARE: MarketInfo(
        key=MarketKey.A_SHARE,
        name="A 股",
        currency="CNY",
        timezone="Asia/Shanghai",
        periods=DEFAULT_PERIODS,
        # A 股行情中心默认品种不包含贵州茅台（600519），避免首页默认展示个股行情
        default_symbols=["000001", "300750", "601318", "000858", "600036"],
        source="akshare:stock_zh_a_spot_em",
        description="沪深京三市股票，支持日线与分钟线，前/后复权。",
        trading_hours="09:30-11:30, 13:00-15:00",
    ),
    MarketKey.FUTURES: MarketInfo(
        key=MarketKey.FUTURES,
        name="期货",
        currency="CNY",
        timezone="Asia/Shanghai",
        periods=DEFAULT_PERIODS,
        default_symbols=["RB0", "IF0", "AU0", "CU0", "M0", "SC0"],
        source="akshare:futures_zh_daily_sina",
        description="国内商品与金融期货主连合约，含持仓量字段。",
        trading_hours="09:00-15:00, 21:00-次日 02:30",
    ),
    MarketKey.METALS: MarketInfo(
        key=MarketKey.METALS,
        name="贵金属",
        currency="CNY",
        timezone="Asia/Shanghai",
        periods=DEFAULT_PERIODS,
        default_symbols=["Au99.99", "Au(T+D)", "Ag(T+D)", "XAUUSD", "XAGUSD"],
        source="akshare:spot_hist_sge",
        description="上金所现货延期与伦敦金/银报价。",
        trading_hours="09:00-15:30, 20:00-次日 02:30",
    ),
    MarketKey.FOREX: MarketInfo(
        key=MarketKey.FOREX,
        name="外汇",
        currency="MULTI",
        timezone="Asia/Shanghai",
        periods=DEFAULT_PERIODS,
        default_symbols=["EURUSD", "USDCNH", "GBPUSD", "USDJPY", "AUDUSD"],
        source="akshare:fx_spot_quote",
        description="主要货币对即期报价，支持 7x24 合成分钟线。",
        trading_hours="7x24",
    ),
    MarketKey.US_STOCK: MarketInfo(
        key=MarketKey.US_STOCK,
        name="美股",
        currency="USD",
        timezone="America/New_York",
        periods=DEFAULT_PERIODS,
        default_symbols=["AAPL", "NVDA", "MSFT", "TSLA", "SPY"],
        source="akshare:stock_us_hist",
        description="纳斯达克 / 纽交所股票与 ETF。",
        trading_hours="21:30-次日 04:00 (北京时间)",
    ),
    MarketKey.HK_STOCK: MarketInfo(
        key=MarketKey.HK_STOCK,
        name="港股",
        currency="HKD",
        timezone="Asia/Hong_Kong",
        periods=DEFAULT_PERIODS,
        default_symbols=["00700", "09988", "03690", "00941", "01810"],
        source="akshare:stock_hk_hist",
        description="港交所主板股票，支持港股通标的。",
        trading_hours="09:30-12:00, 13:00-16:00",
    ),
}


def _sym(
    symbol: str,
    name: str,
    market: MarketKey,
    exchange: str,
    industry: str = "",
    base: float | None = None,
) -> SymbolInfo:
    """base 为合成行情的基准价，取近似真实量级，保证离线演示不会出现离谱价格。"""
    return SymbolInfo(
        symbol=symbol,
        name=name,
        market=market,
        exchange=exchange,
        currency=MARKET_INFO[market].currency,
        industry=industry,
        extra={"base_price": base} if base else {},
    )


SYMBOL_CATALOG: dict[MarketKey, list[SymbolInfo]] = {
    MarketKey.A_SHARE: [
        _sym("000001", "平安银行", MarketKey.A_SHARE, "SZSE", "银行", base=11.5),
        _sym("300750", "宁德时代", MarketKey.A_SHARE, "SZSE", "电池", base=180.0),
        _sym("601318", "中国平安", MarketKey.A_SHARE, "SSE", "保险", base=45.0),
        _sym("000858", "五粮液", MarketKey.A_SHARE, "SZSE", "白酒", base=110.0),
        _sym("600036", "招商银行", MarketKey.A_SHARE, "SSE", "银行", base=38.0),
        _sym("002594", "比亚迪", MarketKey.A_SHARE, "SZSE", "汽车", base=250.0),
        _sym("601899", "紫金矿业", MarketKey.A_SHARE, "SSE", "有色金属", base=18.0),
        _sym("688981", "中芯国际", MarketKey.A_SHARE, "SSE", "半导体", base=45.0),
        _sym("000300", "沪深300指数", MarketKey.A_SHARE, "CSI", "指数", base=3600.0),
        # 贵州茅台仍在目录内（可被搜索 / 合成行情使用），只是不再作为默认展示品种
        _sym("600519", "贵州茅台", MarketKey.A_SHARE, "SSE", "白酒", base=1257.0),
    ],
    MarketKey.FUTURES: [
        _sym("RB0", "螺纹钢主连", MarketKey.FUTURES, "SHFE", "黑色", base=3096.0),
        _sym("IF0", "沪深300主连", MarketKey.FUTURES, "CFFEX", "金融", base=4200.0),
        _sym("IC0", "中证500主连", MarketKey.FUTURES, "CFFEX", "金融", base=6000.0),
        _sym("AU0", "沪金主连", MarketKey.FUTURES, "SHFE", "贵金属", base=560.0),
        _sym("AG0", "沪银主连", MarketKey.FUTURES, "SHFE", "贵金属", base=7200.0),
        _sym("CU0", "沪铜主连", MarketKey.FUTURES, "SHFE", "有色", base=72000.0),
        _sym("M0", "豆粕主连", MarketKey.FUTURES, "DCE", "农产品", base=3000.0),
        _sym("SC0", "原油主连", MarketKey.FUTURES, "INE", "能源", base=520.0),
    ],
    MarketKey.METALS: [
        _sym("Au99.99", "黄金现货", MarketKey.METALS, "SGE", "贵金属", base=947.0),
        _sym("Au(T+D)", "黄金延期", MarketKey.METALS, "SGE", "贵金属", base=947.0),
        _sym("Ag(T+D)", "白银延期", MarketKey.METALS, "SGE", "贵金属", base=11200.0),
        _sym("XAUUSD", "伦敦金", MarketKey.METALS, "OTC", "贵金属", base=4381.0),
        _sym("XAGUSD", "伦敦银", MarketKey.METALS, "OTC", "贵金属", base=66.9),
        _sym("PT99.95", "铂金现货", MarketKey.METALS, "SGE", "贵金属", base=380.0),
    ],
    MarketKey.FOREX: [
        _sym("EURUSD", "欧元美元", MarketKey.FOREX, "OTC", "欧系", base=1.1700),
        _sym("USDCNH", "美元离岸人民币", MarketKey.FOREX, "OTC", "人民币", base=6.6868),
        _sym("USDCNY", "美元人民币", MarketKey.FOREX, "CFETS", "人民币", base=6.6900),
        _sym("GBPUSD", "英镑美元", MarketKey.FOREX, "OTC", "欧系", base=1.3400),
        _sym("USDJPY", "美元日元", MarketKey.FOREX, "OTC", "日系", base=150.20),
        _sym("AUDUSD", "澳元美元", MarketKey.FOREX, "OTC", "商品货币", base=0.6600),
        _sym("USDCHF", "美元瑞郎", MarketKey.FOREX, "OTC", "欧系", base=0.8000),
    ],
    MarketKey.US_STOCK: [
        _sym("AAPL", "苹果", MarketKey.US_STOCK, "NASDAQ", "科技", base=337.0),
        _sym("NVDA", "英伟达", MarketKey.US_STOCK, "NASDAQ", "半导体", base=180.0),
        _sym("MSFT", "微软", MarketKey.US_STOCK, "NASDAQ", "科技", base=520.0),
        _sym("TSLA", "特斯拉", MarketKey.US_STOCK, "NASDAQ", "汽车", base=420.0),
        _sym("SPY", "标普500 ETF", MarketKey.US_STOCK, "NYSE", "ETF", base=650.0),
        _sym("QQQ", "纳指100 ETF", MarketKey.US_STOCK, "NASDAQ", "ETF", base=580.0),
        _sym("GOOGL", "谷歌", MarketKey.US_STOCK, "NASDAQ", "科技", base=250.0),
        _sym("AMZN", "亚马逊", MarketKey.US_STOCK, "NASDAQ", "消费", base=230.0),
    ],
    MarketKey.HK_STOCK: [
        _sym("00700", "腾讯控股", MarketKey.HK_STOCK, "HKEX", "科技", base=426.0),
        _sym("09988", "阿里巴巴-W", MarketKey.HK_STOCK, "HKEX", "科技", base=120.0),
        _sym("03690", "美团-W", MarketKey.HK_STOCK, "HKEX", "消费", base=100.0),
        _sym("00941", "中国移动", MarketKey.HK_STOCK, "HKEX", "电信", base=80.0),
        _sym("01810", "小米集团-W", MarketKey.HK_STOCK, "HKEX", "科技", base=25.0),
        _sym("00939", "建设银行", MarketKey.HK_STOCK, "HKEX", "银行", base=7.0),
        _sym("02318", "中国平安", MarketKey.HK_STOCK, "HKEX", "保险", base=55.0),
    ],
}


def get_market_info(market: MarketKey | str) -> MarketInfo:
    key = MarketKey(market)
    return MARKET_INFO[key]


def find_symbol(market: MarketKey, symbol: str) -> SymbolInfo | None:
    target = symbol.strip().upper()
    for item in SYMBOL_CATALOG.get(market, []):
        if item.symbol.upper() == target:
            return item
    return None


def search_catalog(market: MarketKey | None, keyword: str, limit: int = 20) -> list[SymbolInfo]:
    """在内置目录中做模糊搜索（关键词匹配置信度优先）。"""
    text = keyword.strip().upper()
    markets = [market] if market else list(SymbolKeyOrder())
    scored: list[tuple[int, SymbolInfo]] = []
    for key in markets:
        for item in SYMBOL_CATALOG.get(key, []):
            candidate_symbol = item.symbol.upper()
            candidate_name = item.name.upper()
            if not text:
                scored.append((50, item))
            elif candidate_symbol == text:
                scored.append((0, item))
            elif candidate_symbol.startswith(text):
                scored.append((10, item))
            elif text in candidate_symbol:
                scored.append((20, item))
            elif text in candidate_name:
                scored.append((30, item))
            elif text in item.industry.upper():
                scored.append((60, item))
    scored.sort(key=lambda pair: (pair[0], pair[1].market.value, pair[1].symbol))
    return [item for _, item in scored[:limit]]


def SymbolKeyOrder() -> list[MarketKey]:
    """保持与 MARKET_INFO 声明一致的展示顺序。"""
    return list(MARKET_INFO.keys())
