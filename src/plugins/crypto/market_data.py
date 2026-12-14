from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, as_completed
import time
from typing import Any
from . import binance_market as bm
from .utils import INTERVALS, format_ms, normalize_interval, volume_scan_max_results, volume_scan_threshold, volume_scan_top
SOURCES = {"bn": "bn", "binance": "bn", "okx": "okx"}
STABLE_BASES = {"USDC", "FDUSD", "TUSD", "BUSD", "USDP", "DAI", "EUR", "USDT"}

def normalize_source(source: str | None = "bn") -> str:
    value = str(source or "bn").strip().lower()
    if value not in SOURCES: raise ValueError("数据源只支持 bn 或 okx")
    return SOURCES[value]

def okx_apis():
    import okx.MarketData as MarketData
    import okx.PublicData as PublicData
    from passwords import get_passwords
    info = {
        "flag": "0",
        "api_key": get_passwords("okx_api_key"),
        "api_secret_key": get_passwords("okx_api_secret_key"),
        "passphrase": get_passwords("okx_passphrase"),
    }
    return MarketData.MarketAPI(**info, debug=False), PublicData.PublicAPI(**info, debug=False)

def spike(symbol: str, previous: float, latest: float, close: float, threshold: float) -> dict | None:
    if previous <= 0 or latest <= 0: return None
    ratio = latest / previous
    if ratio < threshold: return None
    return {"symbol": symbol, "ratio": ratio, "latest_volume": latest, "previous_volume": previous, "change_pct": (ratio - 1) * 100, "close": close}

def scan_volume_spikes(threshold: float = 3.0, top: int = 400, interval: str = "2h", max_results: int = 20, timeout: float = 45) -> dict:
    interval = normalize_interval(interval)
    threshold = max(1.0, float(threshold))
    top = max(1, min(int(top), 1000))
    max_results = max(1, min(int(max_results), 100))
    items = [item for item in bm.list_usdt_perpetuals() if item["base_asset"] not in STABLE_BASES]
    tickers = {str(t.get("symbol")): t for t in bm.get_24hr_tickers()}
    ranked = sorted(items, key=lambda item: float(tickers.get(item["symbol"], {}).get("quoteVolume") or 0), reverse=True)[:top]
    now_ms = int(time.time() * 1000)
    interval_ms = INTERVALS[interval]
    results: list[dict] = []
    errors = 0
    executor = ThreadPoolExecutor(max_workers=min(8, max(1, len(ranked))))
    futures = {executor.submit(bm.get_klines, item["symbol"], interval, 3): item["symbol"] for item in ranked}
    try:
        for future in as_completed(futures, timeout=timeout):
            symbol = futures[future]
            try: rows = future.result()
            except Exception:
                errors += 1
                continue
            if len(rows) < 3: continue
            previous, latest = rows[-3], rows[-2]
            if latest["open_time"] + interval_ms * 2 < now_ms - 60_000: continue
            item = spike(symbol, previous["quote_volume"], latest["quote_volume"], latest["close"], threshold)
            if item: results.append(item)
    except FuturesTimeoutError: errors += 1
    finally:
        for future in futures: future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
    results.sort(key=lambda item: item["ratio"], reverse=True)
    return {"scanned": len(ranked), "errors": errors, "threshold": threshold, "interval": interval, "results": results[:max_results], "total_found": len(results)}

def volume_line(item: dict) -> str:
    return (
        f"{item['symbol']}  {bm.format_price(item['close'], item['symbol'])}"
        f"  |  2h 成交额 {bm.compact_number(item['latest_volume'])} USDT"
        f"  |  放大 {item['ratio']:.2f} 倍"
    )

def okx_line(item: dict) -> str:
    return (
        f"{item['symbol']}  |  2h 成交额 {bm.compact_number(item['latest_volume'])} USDT"
        f"  |  放大 {item['ratio']:.2f} 倍"
    )

def scan_report(source: str, threshold: float, scanned: int, found: int, results: list[dict], errors: int, extra: str = "", empty_extra: str = "", line_builder: Any = volume_line) -> str:
    now = format_ms(int(time.time() * 1000))
    header = f"===== {source} USDT 永续成交量异动 {now} ====="
    if not results: text = f"{header}\n最近 2 小时没有成交额放大到 {threshold:g} 倍的交易对（扫描 {scanned} 个{empty_extra or extra}）"
    else:
        lines = [header, f"扫描 {scanned} 个交易对{extra}，发现 {found} 个放大 {threshold:g} 倍以上："]
        lines.extend(line_builder(item) for item in results)
        if len(results) < found:
            lines.append(f"……仅显示前 {len(results)} 个")
        text = "\n".join(lines)
    if errors: text += f"\n（有 {errors} 个交易对请求失败，结果可能不完整）"
    return text

def binance_market_data() -> str:
    threshold = volume_scan_threshold()
    top = volume_scan_top()
    max_results = volume_scan_max_results()
    try:
        data = scan_volume_spikes(
            threshold=threshold,
            top=top,
            interval="2h",
            max_results=max_results,
        )
    except bm.BinanceError as exc: return f"成交量扫描失败：{exc}"
    except Exception as exc: return f"成交量扫描失败：{type(exc).__name__}"
    return scan_report("Binance", threshold, data["scanned"], data["total_found"], data["results"], data["errors"], f"（按 24h 成交额取前 {top}）", f"，按 24h 成交额取前 {top}")

def okx_market_data() -> str:
    threshold = volume_scan_threshold()
    market, public = okx_apis()
    instruments = public.get_instruments(instType="SWAP")["data"]
    symbols = [item["instId"] for item in instruments if item.get("settleCcy") == "USDT"]
    results = []
    errors = 0
    for symbol in symbols:
        try:
            before_time = int(round(time.time() * 1000)) - 3600000 * 5
            after_time = int(round(time.time() * 1000)) - 3600000
            result = market.get_candlesticks(instId=symbol, bar="2H", before=before_time, after=after_time)
            rows = [row for row in result.get("data", []) if len(row) > 7]
            if len(rows) < 2: continue
            item = spike(symbol, float(rows[1][7]), float(rows[0][7]), float(rows[0][4]), threshold)
            if not item: continue
            results.append(item)
        except Exception: errors += 1
    return scan_report("OKX", threshold, len(symbols), len(results), results, errors, line_builder=okx_line)

def get_market_data(source: str = "bn") -> str:
    try: source = normalize_source(source)
    except ValueError as exc: return f"成交量扫描失败：{exc}"
    try: return okx_market_data() if source == "okx" else binance_market_data()
    except Exception as exc: return f"{source.upper()} 成交量扫描失败：{type(exc).__name__}: {exc}"