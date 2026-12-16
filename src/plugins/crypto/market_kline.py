from __future__ import annotations
import asyncio
import pandas as pd
from nonebot.adapters.onebot.v11.message import MessageSegment
from nonebot.log import logger
from . import binance_market as bm
from .utils import as_float, as_int, kline_limit, normalize_interval
from .market_data import okx_apis, normalize_source
OKX_BARS = {"1m": ("1m", 60), "5m": ("5m", 300), "15m": ("15m", 900), "1h": ("1H", 3600),
    "4h": ("4H", 14400), "1d": ("1Dutc", 86400), "3d": ("3Dutc", 259200), "1w": ("1Wutc", 604800)}

def with_bands(dataframe: pd.DataFrame) -> pd.DataFrame:
    dataframe["20ma"] = dataframe["Close"].rolling(window=20).mean()
    std = dataframe["Close"].rolling(window=20).std()
    dataframe["upper_band"] = dataframe["20ma"] + 2 * std
    dataframe["lower_band"] = dataframe["20ma"] - 2 * std
    return dataframe

def build_dataframe(rows: list[dict], display_limit: int | None = None) -> pd.DataFrame:
    times = pd.to_datetime([row["open_time"] for row in rows], unit="ms", utc=True)
    times = times.tz_convert("Asia/Shanghai")
    dataframe = with_bands(pd.DataFrame({
                "Open": [row["open"] for row in rows],
                "High": [row["high"] for row in rows],
                "Low": [row["low"] for row in rows],
                "Close": [row["close"] for row in rows],
                "Volume": [row["quote_volume"] for row in rows]},
            index=pd.DatetimeIndex(times)))
    return dataframe.iloc[-display_limit:] if display_limit and len(dataframe) > display_limit else dataframe

def load_positions(symbol: str) -> list[dict]:
    if not symbol or not bm.has_credentials(): return []
    try: rows = bm.get_position_risk()
    except Exception as exc:
        logger.debug(f"读取 {symbol} 持仓失败：{type(exc).__name__}")
        return []
    result = []
    for row in rows:
        if str(row.get("symbol") or "").upper() != symbol.upper(): continue
        amount = as_float(row.get("positionAmt"), 0.0)
        entry = as_float(row.get("entryPrice"), 0.0)
        mark = as_float(row.get("markPrice"), 0.0)
        if amount == 0 or entry <= 0: continue
        leverage = max(as_int(row.get("leverage"), 0), 1)
        side = str(row.get("positionSide") or "BOTH").upper()
        side = side if side in ("LONG", "SHORT") else ("LONG" if amount > 0 else "SHORT")
        pnl = as_float(row.get("unRealizedProfit"), 0.0)
        notional = abs(as_float(row.get("notional"), 0.0)) or abs(amount) * mark
        margin = notional / leverage if leverage else 0.0
        result.append({
            "symbol": symbol, "side": side, "amount": abs(amount), "entry": entry, "mark": mark,
            "pnl": pnl, "pnl_pct": pnl / margin * 100 if margin > 0 else 0.0,
            "leverage": leverage, "margin_type": str(row.get("marginType") or ""), "notional": notional,
            "opened_at": position_opened_at(symbol, side, abs(amount))})
    return result

def position_opened_at(symbol: str, side: str, amount: float) -> int:
    try: trades = bm.get_account_trades(symbol, limit=1000)
    except Exception: return 0
    opening_side = "BUY" if side == "LONG" else "SELL"
    rows = sorted(trades, key=lambda item: as_int(item.get("time"), 0), reverse=True)
    need = float(amount)
    stamp = 0
    for trade in rows:
        if str(trade.get("side") or "").upper() != opening_side: continue
        filled = abs(as_float(trade.get("qty"), 0.0))
        if filled <= 0: continue
        stamp = as_int(trade.get("time"), 0)
        need -= filled
        if need <= 1e-9: break
    return stamp if need <= 1e-9 else 0

def plot(dataframe: pd.DataFrame, title: str, symbol: str = "", interval: str = "", source: str = "Binance", positions: list[dict] | None = None) -> MessageSegment | str:
    try:
        from .kline_chart import build_kline_card
        output_path = asyncio.run(build_kline_card(dataframe, title, symbol, interval, source, positions))
    except Exception as exc:
        logger.exception(f"绘制 {title} 失败")
        return f"K 线图生成失败：{type(exc).__name__}"
    if not output_path: return "K 线图生成失败：截图失败"
    return MessageSegment.image("file:///" + output_path)

def binance_kline(crypto_name: str, time_interval: str) -> MessageSegment | str:
    try: interval = normalize_interval(time_interval)
    except (bm.BinanceError, ValueError) as exc: return f"K 线获取失败：{exc}"
    try: symbol = bm.resolve_symbol(crypto_name)
    except bm.BinanceError as exc: return f"K 线获取失败：{exc}"
    if not symbol: return f"找不到对应的币种：{crypto_name}（Binance USDT 永续）"
    display_limit = kline_limit()
    try: rows = bm.get_klines(symbol, interval, limit=display_limit + 20)
    except bm.BinanceError as exc: return f"行情获取失败：{exc}"
    except Exception as exc:
        logger.exception(f"获取 {symbol} K 线失败")
        return f"行情获取失败：{type(exc).__name__}"
    if len(rows) < 20: return f"{symbol} 的 K 线数据不足（仅 {len(rows)} 根），暂时无法绘制"
    return plot(build_dataframe(rows, display_limit), f"{symbol} {interval} Kline | Binance", symbol, interval, "Binance", load_positions(symbol))

def okx_kline(crypto_name: str, time_interval: str) -> MessageSegment | str:
    try: interval = normalize_interval(time_interval)
    except (bm.BinanceError, ValueError) as exc: return f"K 线获取失败：{exc}"
    entry = OKX_BARS.get(interval)
    if not entry: return f"OKX 暂不支持 {interval} 周期，可用：{', '.join(OKX_BARS)}"
    bar = entry[0]
    instrument = f"{str(crypto_name).strip().upper()}-USDT-SWAP"
    try:
        market, public = okx_apis()
        instruments = public.get_instruments(instType="SWAP")["data"]
    except Exception as exc: return f"OKX 行情获取失败：{type(exc).__name__}: {exc}"
    symbols = {item.get("instId") for item in instruments if item.get("settleCcy") == "USDT"}
    if instrument not in symbols: return f"找不到对应的币种：{crypto_name}（OKX USDT 永续）"
    display_limit = kline_limit()
    try: result = market.get_candlesticks(instId=instrument, bar=bar, limit=str(display_limit + 20))["data"]
    except Exception as exc: return f"OKX K 线获取失败：{type(exc).__name__}: {exc}"
    rows = list(reversed(result))
    if len(rows) < 20: return f"{instrument} 的 K 线数据不足（仅 {len(rows)} 根），暂时无法绘制"
    rows = [{
            "open_time": int(row[0]),
            "open": float(row[1]),
            "high": float(row[2]),
            "low": float(row[3]),
            "close": float(row[4]),
            "quote_volume": float(row[7])} for row in rows]
    try: position_symbol = bm.resolve_symbol(crypto_name)
    except Exception: position_symbol = None
    return plot(build_dataframe(rows, display_limit), f"{instrument} {interval} Kline | OKX", instrument, interval, "OKX", load_positions(position_symbol or ""))

def get_crypto_kline(crypto_name: str, time_interval: str = "15m", source: str = "bn") -> MessageSegment | str:
    try: source = normalize_source(source)
    except ValueError as exc: return f"K 线获取失败：{exc}"
    try: return okx_kline(crypto_name, time_interval) if source == "okx" else binance_kline(crypto_name, time_interval)
    except Exception as exc:
        logger.exception(f"{source} K 线处理失败")
        return f"K 线获取失败：{type(exc).__name__}: {exc}"
