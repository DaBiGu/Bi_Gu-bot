import asyncio
import html
import math
from typing import Any
import pandas as pd
from utils.utils import get_copyright_str
from .card_render import build

UP, DOWN = "#0ecb81", "#f6465d"
GOLD, UPPER, LOWER = "#f0b90b", "#ff8a65", "#64b5f6"
ENTRY = "#64b5f6"
GRID, AXIS, MUTED = "#232830", "#2b3139", "#848e9c"
W, H = 1320, 740
X0, X1 = 12, 1200
PT, PH, PB = 18, 500, 518
VT, VH, VB, LABEL_Y = 536, 115, 651, 700

def price_decimals(value: float) -> int:
    a = abs(float(value))
    return 2 if a >= 1000 else 4 if a >= 1 else 6 if a >= 0.01 else 8

def fmt_price(value: float) -> str:
    return f"{float(value):,.{price_decimals(value)}f}"

def fmt_change(value: float, basis: float) -> str:
    return f"{float(value):+,.{price_decimals(basis)}f}"

def fmt_volume(value: float) -> str:
    value = float(value)
    for unit, size in (("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs(value) >= size: return f"{value / size:.2f}{unit}"
    return f"{value:.2f}"

def nice_step(span: float) -> float:
    raw = span / 5
    exponent = 10 ** math.floor(math.log10(max(raw, 1e-12)))
    fraction = raw / exponent
    nice = 1 if fraction <= 1 else 2 if fraction <= 2 else 5 if fraction <= 5 else 10
    return nice * exponent

def axis_ticks(low: float, high: float) -> list[float]:
    step = nice_step(high - low)
    start = math.floor(low / step) * step
    ticks = []
    value = start
    while value <= high + step * 0.001:
        if value >= low - step * 0.001: ticks.append(value)
        value += step
    return ticks or [low, high]

def line_path(records: list[dict], key: str, x, y) -> str:
    parts, started = [], False
    for i, item in enumerate(records):
        value = item.get(key)
        if value is None or (isinstance(value, float) and math.isnan(value)): started = False
        else:
            parts.append(("M" if not started else "L") + f"{x(i):.1f},{y(float(value)):.1f}")
            started = True
    return " ".join(parts)

def kline_values(dataframe: pd.DataFrame, title: str, symbol: str, interval: str, source: str, positions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    records = []
    for index, row in dataframe.iterrows():
        records.append({
            "time": index, "open": float(row["Open"]), "high": float(row["High"]),
            "low": float(row["Low"]), "close": float(row["Close"]),
            "volume": float(row["Volume"]), "ma20": float(row["20ma"]) if pd.notna(row["20ma"]) else None,
            "upper": float(row["upper_band"]) if pd.notna(row["upper_band"]) else None,
            "lower": float(row["lower_band"]) if pd.notna(row["lower_band"]) else None,
        })
    first, last = records[0], records[-1]
    position_items = []
    for item in positions or []:
        try:
            entry = float(item.get("entry") or 0)
            pnl = float(item.get("pnl") or 0)
            pct = float(item.get("pnl_pct") or 0)
        except (TypeError, ValueError):
            continue
        if entry <= 0 or not math.isfinite(entry):
            continue
        side = str(item.get("side") or "LONG").upper()
        opened_at = item.get("opened_at")
        index = None
        if opened_at:
            try:
                stamp = pd.Timestamp(int(opened_at), unit="ms", tz="UTC").tz_convert("Asia/Shanghai")
                index = None
                for i, row in enumerate(records):
                    if row["time"] <= stamp: index = i
                    else: break
            except (TypeError, ValueError, OverflowError):
                index = None
        position_items.append({"entry": entry, "pnl": pnl, "pnl_pct": pct, "side": "LONG" if side == "LONG" else "SHORT", "index": index})
    values = [item["low"] for item in records] + [item["high"] for item in records]
    values += [v for item in records for v in (item["upper"], item["lower"]) if v is not None]
    low, high = min(values), max(values)
    if high <= low: high = low + max(abs(low) * 0.01, 1e-8)
    pad = (high - low) * 0.06
    low, high = low - pad, high + pad
    step = (X1 - X0) / len(records)
    x = lambda i: X0 + (i + 0.5) * step
    y = lambda value: PT + (high - value) / (high - low) * PH
    body_width = max(3.0, min(12.0, step * 0.70))
    wick_width = 2
    max_volume = max(item["volume"] for item in records) or 1
    ticks = axis_ticks(low, high)
    label_step = max(1, math.ceil(len(records) / 4))
    label_indexes = list(range(0, len(records), label_step))
    if len(records) - 1 not in label_indexes and len(records) - 1 - label_indexes[-1] >= label_step // 2:
        label_indexes.append(len(records) - 1)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img">']
    parts.append('<g font-family="BinanceNova, CryptoCardSans, sans-serif">')
    for tick in ticks:
        ty = y(tick)
        parts.append(f'<line x1="{X0}" y1="{ty:.1f}" x2="{X1}" y2="{ty:.1f}" stroke="{GRID}" stroke-width="1"/>')
        parts.append(f'<text x="{X1 + 8}" y="{ty + 8:.1f}" fill="{MUTED}" font-size="21">{html.escape(fmt_price(tick))}</text>')
    for i in label_indexes:
        lx = x(i)
        parts.append(f'<line x1="{lx:.1f}" y1="{PT}" x2="{lx:.1f}" y2="{VB}" stroke="{GRID}" stroke-width="1" opacity="0.55"/>')
        stamp = records[i]["time"]
        label = stamp.strftime("%m-%d %H:%M" if interval not in {"1d", "3d", "1w"} else "%m-%d")
        anchor = "start" if lx < 90 else "end" if lx > X1 - 90 else "middle"
        parts.append(f'<text x="{lx:.1f}" y="{LABEL_Y}" text-anchor="{anchor}" fill="{MUTED}" font-size="26">{label}</text>')
    upper_points = [(x(i), y(item["upper"])) for i, item in enumerate(records) if item["upper"] is not None]
    lower_points = [(x(i), y(item["lower"])) for i, item in enumerate(records) if item["lower"] is not None]
    if len(upper_points) > 1 and len(lower_points) > 1:
        polygon = upper_points + list(reversed(lower_points))
        points = " ".join(f"{px:.1f},{py:.1f}" for px, py in polygon)
        parts.append(f'<polygon points="{points}" fill="rgba(240,185,11,0.06)"/>')
    parts.append(f'<line x1="{X0}" y1="{VB}" x2="{X1}" y2="{VB}" stroke="{AXIS}" stroke-width="1"/>')
    for i, item in enumerate(records):
        height = max(1.5, item["volume"] / max_volume * VH)
        color = UP if item["close"] >= item["open"] else DOWN
        parts.append(f'<rect x="{x(i) - body_width / 2:.1f}" y="{VB - height:.1f}" width="{body_width:.1f}" height="{height:.1f}" fill="{color}" opacity="0.36"/>')
    parts.append(f'<text x="{X0}" y="{VT - 10}" fill="{MUTED}" font-size="20">VOL</text>')
    parts.append(f'<text x="{X1 + 12}" y="{VT + 18}" fill="{MUTED}" font-size="20">{html.escape(fmt_volume(max_volume))}</text>')
    for key, color, width in (("upper", UPPER, 1.3), ("lower", LOWER, 1.3)):
        path = line_path(records, key, x, y)
        if path: parts.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round"/>')
    ma_path = line_path(records, "ma20", x, y)
    if ma_path: parts.append(f'<path d="{ma_path}" fill="none" stroke="{GOLD}" stroke-width="1.7" stroke-linejoin="round"/>')
    for i, item in enumerate(records):
        color = UP if item["close"] >= item["open"] else DOWN
        cx = x(i)
        parts.append(f'<line x1="{cx:.1f}" y1="{y(item["high"]):.1f}" x2="{cx:.1f}" y2="{y(item["low"]):.1f}" stroke="{color}" stroke-width="{wick_width}"/>')
        top = min(y(item["open"]), y(item["close"]))
        height = max(2.0, abs(y(item["open"]) - y(item["close"])))
        parts.append(f'<rect x="{cx - body_width / 2:.1f}" y="{top:.1f}" width="{body_width:.1f}" height="{height:.1f}" fill="{color}"/>')
    last_y = y(last["close"])
    parts.append(f'<line x1="{X0}" y1="{last_y:.1f}" x2="{X1}" y2="{last_y:.1f}" stroke="{GOLD}" stroke-width="1" stroke-dasharray="4 5" opacity="0.7"/>')
    tag_y = max(PT + 17, min(PB - 17, last_y))
    parts.append(f'<rect x="{X1 + 2}" y="{tag_y - 17:.1f}" width="116" height="34" rx="4" fill="#332a12"/>')
    parts.append(f'<text x="{X1 + 8}" y="{tag_y + 7:.1f}" fill="{GOLD}" font-size="21">{html.escape(fmt_price(last["close"]))}</text>')
    label_ys = []
    for item in position_items:
        py = max(PT + 26, min(PB - 26, y(item["entry"])))
        color = UP if item["pnl"] > 0 else DOWN if item["pnl"] < 0 else GOLD
        parts.append(f'<line x1="{X0}" y1="{py:.1f}" x2="{X1}" y2="{py:.1f}" stroke="{ENTRY}" stroke-width="2.4" stroke-dasharray="9 7" opacity="0.95"/>')
        side = "多" if item["side"] == "LONG" else "空"
        text = f'{side} 盈亏 {item["pnl"]:+,.2f} USDT'
        if item["pnl_pct"]:
            text += f' ({item["pnl_pct"]:+.2f}%)'
        chip_w = min(620.0, max(300.0, len(text) * 15.0 + 32))
        chip_y = max(PT + 22, min(PB - 22, py))
        while any(abs(chip_y - old) < 48 for old in label_ys):
            chip_y += 48
            if chip_y > PB - 22:
                chip_y = max(PT + 22, py - 48)
                break
        label_ys.append(chip_y)
        parts.append(f'<rect x="{X0 + 8}" y="{chip_y - 22:.1f}" width="{chip_w:.1f}" height="44" rx="7" fill="#11161d" stroke="{color}" stroke-width="2.2"/>')
        parts.append(f'<text x="{X0 + 20}" y="{chip_y + 9:.1f}" fill="{color}" font-size="26" font-weight="600">{html.escape(text)}</text>')
        tag_y = max(PT + 17, min(PB - 17, py))
        tag_x = X1 - 140
        parts.append(f'<rect x="{tag_x}" y="{tag_y - 17:.1f}" width="136" height="34" rx="4" fill="#1b2430" stroke="{ENTRY}" stroke-width="2.2"/>')
        parts.append(f'<text x="{tag_x + 9}" y="{tag_y + 8:.1f}" fill="{ENTRY}" font-size="24">{html.escape(fmt_price(item["entry"]))}</text>')
    for item in position_items:
        index = item.get("index")
        if index is None: continue
        cx = x(index)
        color = UP if item["side"] == "LONG" else DOWN
        if item["side"] == "LONG":
            tip_y = y(records[index]["low"]) + 4
            cy = min(PB - 20, tip_y + 26)
            tri = f'<polygon points="{cx:.1f},{tip_y:.1f} {cx - 7:.1f},{cy - 15:.1f} {cx + 7:.1f},{cy - 15:.1f}" fill="{color}"/>'
            label = "B"
        else:
            tip_y = y(records[index]["high"]) - 4
            cy = max(PT + 20, tip_y - 26)
            tri = f'<polygon points="{cx:.1f},{tip_y:.1f} {cx - 7:.1f},{cy + 15:.1f} {cx + 7:.1f},{cy + 15:.1f}" fill="{color}"/>'
            label = "S"
        parts.append(tri)
        parts.append(f'<rect x="{cx - 17:.1f}" y="{cy - 17:.1f}" width="34" height="34" rx="7" fill="{color}"/>')
        parts.append(f'<text x="{cx:.1f}" y="{cy + 9:.1f}" text-anchor="middle" fill="#fff" font-size="24" font-weight="700">{label}</text>')
    parts.append("</g></svg>")
    change = last["close"] - first["open"]
    change_pct = change / first["open"] * 100 if first["open"] else 0
    tone = "up" if change > 0 else "down" if change < 0 else "flat"
    legend = [
        f'<span><i style="background:{GOLD}"></i>MA20 {fmt_price(last["ma20"]) if last["ma20"] is not None else "--"}</span>',
        f'<span><i style="background:{UPPER}"></i>BOLL 上 {fmt_price(last["upper"]) if last["upper"] is not None else "--"}</span>',
        f'<span><i style="background:{LOWER}"></i>BOLL 下 {fmt_price(last["lower"]) if last["lower"] is not None else "--"}</span>',
    ]
    return {
        "TITLE": html.escape(title), "SYMBOL": html.escape(symbol), "SOURCE": html.escape(source),
        "INTERVAL": html.escape(interval), "LAST": fmt_price(last["close"]), "TONE": tone,
        "CHANGE": fmt_change(change, last["close"]), "CHANGE_PCT": f"{change_pct:+.2f}%",
        "LEGEND_HTML": "".join(legend), "SVG_HTML": "".join(parts), "COPYRIGHT": html.escape(get_copyright_str()),
    }

async def build_kline_card(dataframe: pd.DataFrame, title: str, symbol: str, interval: str, source: str, positions: list[dict[str, Any]] | None = None) -> str | None:
    values = await asyncio.to_thread(kline_values, dataframe, title, symbol, interval, source, positions)
    return await build("crypto_kline.html", "crypto_kline.css", "kline", symbol, values)
