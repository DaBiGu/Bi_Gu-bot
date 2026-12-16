from __future__ import annotations
import threading, time
from typing import Any
from urllib.parse import urlparse
from passwords import get_passwords
from .utils import as_float, as_int, normalize_interval, setting

try:
    from binance_common.configuration import ConfigurationRestAPI, ConfigurationWebSocketStreams
    from binance_sdk_derivatives_trading_usds_futures.derivatives_trading_usds_futures import DerivativesTradingUsdsFutures
    import binance_common.utils as sdk_utils
    SDK_AVAILABLE = True
    SDK_ERROR = ""
except Exception as exc:
    ConfigurationRestAPI = ConfigurationWebSocketStreams = DerivativesTradingUsdsFutures = None
    sdk_utils = None
    SDK_AVAILABLE = False
    SDK_ERROR = f"{type(exc).__name__}: {exc}"

local = threading.local()
exchange_lock = threading.RLock()
exchange_info: dict[str, Any] | None = None
exchange_info_ts = 0.0
leverage_lock = threading.RLock()
leverage_brackets: dict[str, list[dict[str, Any]]] | None = None
leverage_ts = 0.0
clock_offset_ms = 0
clock_sync_ts = 0.0
clock_lock = threading.Lock()

class BinanceError(Exception): pass
class BinanceConfigError(BinanceError): pass
class BinanceNetworkError(BinanceError): pass
class BinanceAPIError(BinanceError): pass

def system_proxy() -> dict[str, Any] | None:
    try:
        from requests.utils import getproxies
        raw = getproxies().get("https") or getproxies().get("http")
    except Exception: return None
    if not raw: return None
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname: return None
    data: dict[str, Any] = {"host": parsed.hostname, "port": parsed.port or 80, "protocol": parsed.scheme}
    if parsed.username: data["auth"] = (parsed.username, parsed.password or "")
    return data

def proxy_url() -> str | None:
    proxy = system_proxy()
    if not proxy: return None
    auth = ""
    if proxy.get("auth"): auth = f"{proxy['auth'][0]}:{proxy['auth'][1]}@"
    return f"{proxy.get('protocol', 'http')}://{auth}{proxy['host']}:{proxy['port']}"

def sync_clock(force: bool = False) -> None:
    global clock_offset_ms, clock_sync_ts
    if not SDK_AVAILABLE: return
    with clock_lock:
        if not force and clock_sync_ts and time.time() - clock_sync_ts < 600: return
        try:
            import requests
            proxy = proxy_url()
            response = requests.get("https://fapi.binance.com/fapi/v1/time", proxies={"http": proxy, "https": proxy} if proxy else None, timeout=10)
            response.raise_for_status()
            clock_offset_ms = int(response.json()["serverTime"]) - int(time.time() * 1000)
            clock_sync_ts = time.time()
        except Exception:
            clock_sync_ts = time.time()
            return
        if not getattr(sdk_utils, "_crypto_clock_patched", False):
            sdk_utils.get_timestamp = lambda: int(time.time() * 1000) + clock_offset_ms
            sdk_utils._crypto_clock_patched = True

def read_password(*ids: str) -> str:
    for password_id in ids:
        try: value = get_passwords(password_id)
        except Exception: continue
        if value and str(value).strip(): return str(value).strip()
    return ""

def get_credentials() -> tuple[str, str] | None:
    key = read_password("binance_api_key", "binance_key")
    secret = read_password("binance_api_secret", "binance_api_secret_key", "binance_secret_key")
    return (key, secret) if len(key) >= 10 and len(secret) >= 10 else None

def has_credentials() -> bool:
    return get_credentials() is not None

def masked_key() -> str:
    credentials = get_credentials()
    if not credentials: return "未配置"
    key = credentials[0]
    return f"{key[:4]}****{key[-4:]}" if len(key) > 10 else key[:2] + "****"

def require_sdk() -> None:
    if not SDK_AVAILABLE: raise BinanceConfigError(f"Binance SDK 不可用（需要 Python 3.11+）：{SDK_ERROR}")
    
def client() -> Any:
    require_sdk()
    sync_clock()
    current = getattr(local, "client", None)
    if current is not None: return current
    credentials = get_credentials()
    kwargs: dict[str, Any] = {"timeout": max(5000, as_int(setting("crypto_binance_timeout", "CRYPTO_BINANCE_TIMEOUT", 15000), 15000))}
    if credentials:
        kwargs["api_key"] = credentials[0]
        kwargs["api_secret"] = credentials[1]
    proxy = system_proxy()
    if proxy: kwargs["proxy"] = proxy
    current = DerivativesTradingUsdsFutures(config_rest_api=ConfigurationRestAPI(**kwargs))
    local.client = current
    return current

def call(method: str, *args: Any, **kwargs: Any) -> Any:
    try: return getattr(client().rest_api, method)(*args, **kwargs).data()
    except BinanceError: raise
    except Exception as exc:
        text = str(exc)
        if any(word in text.lower() for word in ("proxy", "connect", "timeout", "timed out", "network", "ssl")):
            raise BinanceNetworkError(text) from exc
        raise BinanceAPIError(text) from exc
    
def dump(value: Any) -> Any:
    if hasattr(value, "model_dump"): return value.model_dump(by_alias=True, exclude_none=True)
    return value

def get_exchange_info(force: bool = False) -> dict[str, Any]:
    global exchange_info, exchange_info_ts
    now = time.time()
    with exchange_lock:
        if not force and exchange_info is not None and now - exchange_info_ts < 3600: return exchange_info
    data = dump(call("exchange_information"))
    with exchange_lock:
        exchange_info = data
        exchange_info_ts = time.time()
    return data

def decimal_places(step: str | None) -> int:
    if not step: return 8
    text = str(step)
    return len(text.split(".", 1)[1].rstrip("0")) if "." in text else 0

def list_usdt_perpetuals(force: bool = False) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in get_exchange_info(force=force).get("symbols", []):
        if item.get("contractType") != "PERPETUAL" or item.get("status") != "TRADING" or item.get("quoteAsset") != "USDT": continue
        filters = {f.get("filterType"): f for f in item.get("filters", [])}
        result.append({
                "symbol": item["symbol"],
                "base_asset": item.get("baseAsset", ""),
                "price_precision": as_int(item.get("pricePrecision"), 8),
                "quantity_precision": as_int(item.get("quantityPrecision"), 8),
                "tick_size": filters.get("PRICE_FILTER", {}).get("tickSize"),
                "step_size": filters.get("LOT_SIZE", {}).get("stepSize"),
                "min_qty": as_float(filters.get("LOT_SIZE", {}).get("minQty"), 0),
                "min_notional": as_float(filters.get("MIN_NOTIONAL", {}).get("notional"), 0)})
    return result

def get_symbol_info(symbol: str, force: bool = False) -> dict[str, Any] | None:
    symbol = str(symbol).upper()
    return next((item for item in list_usdt_perpetuals(force=force) if item["symbol"] == symbol), None)

def resolve_symbol(name: str) -> str | None:
    raw = str(name or "").strip().upper()
    for sep in ("/", "-", "_", " "): raw = raw.replace(sep, "")
    if not raw: return None
    items = list_usdt_perpetuals()
    symbols = {item["symbol"] for item in items}
    for candidate in (raw, raw + "USDT", "1000" + raw + "USDT", "1M" + raw + "USDT"):
        if candidate in symbols: return candidate
    return next((item["symbol"] for item in items if item["base_asset"] == raw), None)

def get_klines(symbol: str, interval: str = "15m", limit: int = 96, start_time: int | None = None, end_time: int | None = None) -> list[dict[str, Any]]:
    try: interval = normalize_interval(interval)
    except ValueError as exc: raise BinanceConfigError(str(exc)) from exc
    limit = max(1, min(as_int(limit, 96), 1500))
    data = call("kline_candlestick_data", symbol=symbol, interval=interval, limit=limit, start_time=start_time, end_time=end_time)
    return [{
            "open_time": int(row[0]),
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "volume": float(row[5]),
            "close_time": int(row[6]),
            "quote_volume": float(row[7]),
            "trades": int(row[8])} for row in data]

def get_24hr_tickers() -> list[dict[str, Any]]:
    data = call("ticker24hr_price_change_statistics").actual_instance
    if isinstance(data, dict): data = [data]
    return [dump(item) for item in data]

def get_position_risk() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in call("position_information_v2"):
        row = dump(item)
        if abs(as_float(row.get("positionAmt"), 0)) > 0: rows.append(row)
    return rows

def get_account() -> dict[str, Any]:
    return dump(call("account_information_v3"))

def get_leverage_brackets(force: bool = False) -> dict[str, list[dict[str, Any]]]:
    global leverage_brackets, leverage_ts
    now = time.time()
    with leverage_lock:
        if not force and leverage_brackets is not None and now - leverage_ts < 3600: return leverage_brackets
    data = call("notional_and_leverage_brackets")
    rows = data if isinstance(data, list) else getattr(data, "actual_instance", data)
    result = {str(row.get("symbol")): list(row.get("brackets") or []) for row in (dump(item) for item in rows)}
    with leverage_lock:
        leverage_brackets = result
        leverage_ts = time.time()
    return result

def get_income(start_time: int | None = None, end_time: int | None = None, income_type: str | None = None, limit: int = 1000) -> list[dict[str, Any]]:
    data = call("get_income_history", start_time=start_time, end_time=end_time, income_type=income_type, limit=max(1, min(as_int(limit, 1000), 1000)))
    return [dump(item) for item in data]

def get_account_trades(symbol: str, order_id: int | None = None, start_time: int | None = None, end_time: int | None = None, limit: int = 1000) -> list[dict[str, Any]]:
    data = call("account_trade_list", symbol=symbol, order_id=order_id, start_time=start_time, end_time=end_time, limit=max(1, min(as_int(limit, 1000), 1000)))
    return [dump(item) for item in data]

def create_listen_key() -> str:
    data = call("start_user_data_stream")
    key = str(getattr(data, "listen_key", "") or dump(data).get("listenKey") or "").strip()
    if not key: raise BinanceAPIError("创建 listenKey 失败：响应中没有 listenKey")
    return key

def keepalive_listen_key(listen_key: str = "") -> None:
    call("keepalive_user_data_stream")

def close_listen_key(listen_key: str = "") -> None:
    try: call("close_user_data_stream")
    except BinanceError:pass

def stream_client() -> Any:
    require_sdk()
    config = ConfigurationWebSocketStreams(proxy=system_proxy())
    return DerivativesTradingUsdsFutures(config_ws_streams=config)

def private_stream_url(listen_key: str) -> str:
    return f"wss://fstream.binance.com/private/ws/{listen_key}"

def event_to_dict(message: Any) -> dict[str, Any]:
    if isinstance(message, dict): return message
    raw = getattr(message, "actual_instance", message)
    data = dump(raw)
    extra = data.pop("additional_properties", {}) or {}
    if isinstance(extra, dict):
        for key, value in extra.items(): data.setdefault(key, value)
    if "e" not in data:
        name = type(raw).__name__
        data["e"] = {"OrderTradeUpdate": "ORDER_TRADE_UPDATE", "AccountUpdate": "ACCOUNT_UPDATE", "AccountConfigUpdate": "ACCOUNT_CONFIG_UPDATE", "MarginCall": "MARGIN_CALL"}.get(name, name)
    for key in ("o", "a"):
        child = data.get(key)
        if isinstance(child, dict):
            child_extra = child.pop("additional_properties", {}) or {}
            for name, value in child_extra.items(): child.setdefault(name, value)
    return data

def auto_price_decimals(value: float) -> int:
    value = abs(float(value))
    return 2 if value >= 1000 else (4 if value >= 1 else (6 if value >= 0.01 else 8))

def price_decimals(symbol: str | None) -> int:
    info = get_symbol_info(symbol) if symbol else None
    if not info: return 8
    return as_int(info.get("price_precision"), 8)

def quantity_decimals(symbol: str | None) -> int:
    info = get_symbol_info(symbol) if symbol else None
    if not info: return 8
    step = info.get("step_size")
    return decimal_places(step) if step else as_int(info.get("quantity_precision"), 8)

def decimal_text(value: float | None, decimals: int, absolute: bool = False, strip: bool = False) -> str:
    if value is None: return "-"
    number = abs(float(value)) if absolute else float(value)
    text = f"{number:,.{max(0, min(decimals, 10))}f}"
    return (text.rstrip("0").rstrip(".") if strip and "." in text else text) or "0"

def format_price(value: float | None, symbol: str | None = None) -> str:
    if value is None: return "-"
    decimals = auto_price_decimals(float(value))
    if symbol and SDK_AVAILABLE:
        try: decimals = price_decimals(symbol)
        except Exception: pass
    return decimal_text(value, decimals)

def format_qty(value: float | None, symbol: str | None = None) -> str:
    if value is None: return "-"
    decimals = auto_price_decimals(abs(float(value)))
    if symbol and SDK_AVAILABLE:
        try: decimals = quantity_decimals(symbol)
        except Exception: pass
    return decimal_text(value, decimals, absolute=True, strip=True)

def format_usdt(value: float | None, signed: bool = False) -> str:
    if value is None:
        return "-"
    return f"{float(value):+,.2f}" if signed else f"{float(value):,.2f}"

def format_pct(value: float | None, signed: bool = True) -> str:
    if value is None:
        return "-"
    return f"{float(value):+.2f}%" if signed else f"{float(value):.2f}%"

def compact_number(value: float) -> str:
    number = float(value)
    return f"{number / 100_000_000:.2f} 亿" if abs(number) >= 100_000_000 else (f"{number / 10_000:.2f} 万" if abs(number) >= 10_000 else f"{number:,.2f}")
