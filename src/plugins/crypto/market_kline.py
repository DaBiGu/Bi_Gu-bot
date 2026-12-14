from __future__ import annotations
import os, threading, time, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import mplfinance as mpf
import pandas as pd
from nonebot.adapters.onebot.v11.message import MessageSegment
from nonebot.log import logger
from utils.utils import get_copyright_str, get_output_path
from . import binance_market as bm
from .utils import kline_limit, normalize_interval
from .market_data import okx_apis, normalize_source

PLOT_LOCK = threading.Lock()
DARK_STYLE = {
    "base_mpl_style": "dark_background",
    "marketcolors": {
        "candle": {"up": "#3dc985", "down": "#ef4f60"},
        "edge": {"up": "#3dc985", "down": "#ef4f60"},
        "wick": {"up": "#3dc985", "down": "#ef4f60"},
        "ohlc": {"up": "green", "down": "red"},
        "volume": {"up": "#247252", "down": "#82333f"},
        "vcedge": {"up": "green", "down": "red"},
        "vcdopcod": False,
        "alpha": 1,
    },
    "mavcolors": ("#ad7739", "#a63ab2", "#62b8ba"),
    "facecolor": "#1b1f24",
    "gridcolor": "#2c2e31",
    "gridstyle": "--",
    "y_on_right": True,
    "rc": {
        "axes.grid": True,
        "axes.grid.axis": "y",
        "axes.edgecolor": "#474d56",
        "axes.titlecolor": "red",
        "figure.facecolor": "#161a1e",
        "figure.titlesize": "x-large",
        "figure.titleweight": "semibold",
    },
    "base_mpf_style": "binance-dark",
}
OKX_BARS = {"1m": ("1m", 60), "5m": ("5m", 300), "15m": ("15m", 900), "1h": ("1H", 3600),
    "4h": ("4H", 14400), "1d": ("1Dutc", 86400), "3d": ("3Dutc", 259200), "1w": ("1Wutc", 604800)}

def with_bands(dataframe: pd.DataFrame) -> pd.DataFrame:
    dataframe["20ma"] = dataframe["Close"].rolling(window=20).mean()
    std = dataframe["Close"].rolling(window=20).std()
    dataframe["upper_band"] = dataframe["20ma"] + 2 * std
    dataframe["lower_band"] = dataframe["20ma"] - 2 * std
    return dataframe

def build_dataframe(rows: list[dict]) -> pd.DataFrame:
    times = pd.to_datetime([row["open_time"] for row in rows], unit="ms", utc=True)
    times = times.tz_convert("Asia/Shanghai")
    return with_bands(pd.DataFrame({
                "Open": [row["open"] for row in rows],
                "High": [row["high"] for row in rows],
                "Low": [row["low"] for row in rows],
                "Close": [row["close"] for row in rows],
                "Volume": [row["quote_volume"] for row in rows]},
            index=pd.DatetimeIndex(times)))

def plot(dataframe: pd.DataFrame, title: str) -> MessageSegment | str:
    try:
        bands = [
            mpf.make_addplot(dataframe["20ma"], color="#f52fe4", width=1),
            mpf.make_addplot(dataframe["upper_band"], color="#f0b30c", width=1),
            mpf.make_addplot(dataframe["lower_band"], color="#872ff5", width=1),
        ]
        with PLOT_LOCK:
            fig, axes = mpf.plot(dataframe, type="candle", volume=True, style=DARK_STYLE,
                title=title, figratio=(20, 12), panel_ratios=(4, 1), addplot=bands,
                ylabel_lower="Volume (USDT)", returnfig=True, block=False)
            fig.text(0.8, 0.92, get_copyright_str(), ha="center", fontsize=10, color="white")
            output_path = get_output_path("crypto_kline")
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            try: fig.savefig(output_path)
            finally: plt.close(fig)
    except Exception as exc:
        logger.exception(f"绘制 {title} 失败")
        return f"K 线图生成失败：{type(exc).__name__}"
    return MessageSegment.image("file:///" + output_path)

def binance_kline(crypto_name: str, time_interval: str) -> MessageSegment | str:
    try: interval = normalize_interval(time_interval)
    except (bm.BinanceError, ValueError) as exc: return f"K 线获取失败：{exc}"
    try: symbol = bm.resolve_symbol(crypto_name)
    except bm.BinanceError as exc: return f"K 线获取失败：{exc}"
    if not symbol: return f"找不到对应的币种：{crypto_name}（Binance USDT 永续）"
    try: rows = bm.get_klines(symbol, interval, limit=kline_limit())
    except bm.BinanceError as exc: return f"行情获取失败：{exc}"
    except Exception as exc:
        logger.exception(f"获取 {symbol} K 线失败")
        return f"行情获取失败：{type(exc).__name__}"
    if len(rows) < 20: return f"{symbol} 的 K 线数据不足（仅 {len(rows)} 根），暂时无法绘制"
    return plot(build_dataframe(rows), f"{symbol} {interval} Kline | Binance")

def okx_kline(crypto_name: str, time_interval: str) -> MessageSegment | str:
    try: interval = normalize_interval(time_interval)
    except (bm.BinanceError, ValueError) as exc: return f"K 线获取失败：{exc}"
    entry = OKX_BARS.get(interval)
    if not entry: return f"OKX 暂不支持 {interval} 周期，可用：{', '.join(OKX_BARS)}"
    bar, seconds = entry
    instrument = f"{str(crypto_name).strip().upper()}-USDT-SWAP"
    try:
        market, public = okx_apis()
        instruments = public.get_instruments(instType="SWAP")["data"]
    except Exception as exc: return f"OKX 行情获取失败：{type(exc).__name__}: {exc}"
    symbols = {item.get("instId") for item in instruments if item.get("settleCcy") == "USDT"}
    if instrument not in symbols: return f"找不到对应的币种：{crypto_name}（OKX USDT 永续）"
    before_time = int(round(time.time() * 1000)) - int(3600000 * 24 / 900 * seconds)
    try: result = market.get_candlesticks(instId=instrument, bar=bar, before=before_time)["data"]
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
    return plot(build_dataframe(rows), f"{instrument} {interval} Kline | OKX")

def get_crypto_kline(crypto_name: str, time_interval: str = "15m", source: str = "bn") -> MessageSegment | str:
    try: source = normalize_source(source)
    except ValueError as exc: return f"K 线获取失败：{exc}"
    try: return okx_kline(crypto_name, time_interval) if source == "okx" else binance_kline(crypto_name, time_interval)
    except Exception as exc:
        logger.exception(f"{source} K 线处理失败")
        return f"K 线获取失败：{type(exc).__name__}: {exc}"
