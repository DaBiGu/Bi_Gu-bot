from __future__ import annotations
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from pydantic import BaseModel, Field

INTERVALS = {"1m": 60000, "3m": 180000, "5m": 300000, "15m": 900000, "30m": 1800000, "1h": 3600000, "2h": 7200000,
             "4h": 14400000, "6h": 21600000, "8h": 28800000, "12h": 43200000, "1d": 86400000, "3d": 259200000, "1w": 604800000, "1M": 2592000000}
ALIASES = {"1D": "1d", "3D": "3d", "1W": "1w"}
TZ = timezone(timedelta(hours=8))
ORDER_TYPE_CN = {"MARKET": "市价", "LIMIT": "限价", "STOP": "止损限价", "STOP_MARKET": "止损市价", "TAKE_PROFIT": "止盈限价",
    "TAKE_PROFIT_MARKET": "止盈市价", "TRAILING_STOP_MARKET": "追踪止损", "LIQUIDATION": "强平"}

class Config(BaseModel):
    crypto_volume_scan_top: int = Field(default=400, ge=1, le=1000)
    crypto_volume_scan_threshold: float = Field(default=3.0, gt=0)
    crypto_volume_scan_max_results: int = Field(default=20, ge=1, le=100)
    crypto_kline_limit: int = Field(default=96, ge=20, le=1500)
    crypto_binance_timeout: int = Field(default=15000, ge=5000)

def setting(name: str, env_name: str, default: Any) -> Any:
    try:
        from nonebot import get_driver
        value = getattr(get_driver().config, name, None)
        if value not in (None, ""):
            return value
    except Exception:
        pass
    value = os.getenv(env_name)
    return value if value not in (None, "") else default

def as_int(value: Any, default: int) -> int:
    try: return int(value)
    except (TypeError, ValueError): return default

def as_float(value: Any, default: float) -> float:
    try: return float(value)
    except (TypeError, ValueError): return default

def to_float(value: Any, default: float = 0.0) -> float:
    return as_float(value, default)

def to_int(value: Any, default: int = 0) -> int:
    return as_int(value, default)

def format_ms(ms: Any) -> str:
    try: return datetime.fromtimestamp(int(ms) / 1000, TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError): return "-"

def ago(ts: float) -> str:
    if not ts: return "从未"
    seconds = max(0, int(time.time() - ts))
    if seconds < 60: return f"{seconds} 秒前"
    if seconds < 3600: return f"{seconds // 60} 分钟前"
    return f"{seconds // 3600} 小时前"

def tone(value: float) -> str:
    if value > 0: return "up"
    if value < 0: return "down"
    return "flat"

def margin_mode_cn(value: Any) -> str:
    text = str(value or "").lower()
    if text in ("isolated", "isolated_margin"): return "逐仓"
    if text in ("cross", "crossed", "cross_margin"): return "全仓"
    return ""

def mode_text(margin_type: Any, leverage: int) -> str:
    parts = [item for item in (margin_mode_cn(margin_type), f"{leverage}x" if leverage > 0 else "") if item]
    return " · ".join(parts) if parts else "--"

def base_asset(symbol: str) -> str:
    upper = str(symbol).upper()
    return upper[:-4] if upper.endswith("USDT") and len(upper) > 4 else upper

def duration_text(start_ms: int, end_ms: int) -> str:
    if start_ms <= 0 or end_ms <= 0 or end_ms < start_ms: return "--"
    seconds = int((end_ms - start_ms) / 1000)
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes = remainder // 60
    parts: list[str] = []
    if days: parts.append(f"{days}天")
    if hours: parts.append(f"{hours}时")
    if minutes or not parts: parts.append(f"{minutes}分")
    return "".join(parts)

def price(value: float, symbol: str) -> str:
    from . import binance_market as bm
    try:
        info = bm.get_symbol_info(symbol)
        decimals = int(info.get("price_precision") or 0)
        if decimals > 0: return f"{value:,.{min(decimals, 10)}f}"
        return bm.format_price(value, symbol)
    except Exception:
        return f"{value:,.8f}".rstrip("0").rstrip(".")

def qty(value: float, symbol: str) -> str:
    from . import binance_market as bm
    try: return bm.format_qty(value, symbol)
    except Exception: return f"{abs(value):g}"

def normalize_interval(interval: str) -> str:
    value = ALIASES.get(str(interval or "").strip(), str(interval or "").strip())
    if value not in INTERVALS:
        raise ValueError(f"不支持的时间间隔：{interval}；可用值：{', '.join(INTERVALS)}")
    return value

def kline_limit() -> int:
    return max(20, min(as_int(setting("crypto_kline_limit", "CRYPTO_KLINE_LIMIT", 96), 96), 1500))

def volume_scan_top() -> int:
    return max(1, min(as_int(setting("crypto_volume_scan_top", "CRYPTO_VOLUME_SCAN_TOP", 400), 400), 1000))

def volume_scan_threshold() -> float:
    return max(1.0, as_float(setting("crypto_volume_scan_threshold", "CRYPTO_VOLUME_SCAN_THRESHOLD", 3.0), 3.0))

def volume_scan_max_results() -> int:
    return max(1, min(as_int(setting("crypto_volume_scan_max_results", "CRYPTO_VOLUME_SCAN_MAX_RESULTS", 20), 20), 100))