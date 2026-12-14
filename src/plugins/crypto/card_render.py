import asyncio
import time
from typing import Any
from nonebot.log import logger
from utils.chrome import Chrome, file_url
from utils.fonts import get_font_path
from utils.utils import get_output_path, load_asset_html

FONT_PLACEHOLDERS = {
    "{{FONT_NOVA_URL}}": get_font_path("binance-nova"),
    "{{FONT_NOVA_MEDIUM_URL}}": get_font_path("binance-nova-medium"),
    "{{FONT_NOVA_SEMIBOLD_URL}}": get_font_path("binance-nova-semibold"),
    "{{FONT_NOVA_BOLD_URL}}": get_font_path("binance-nova-bold"),
    "{{FONT_SANS_URL}}": get_font_path("sourcehan-sans"),
    "{{FONT_EMOJI_URL}}": get_font_path("noto-color-emoji"),
}

def style_block(css: str) -> str:
    for placeholder, url in FONT_PLACEHOLDERS.items():
        css = css.replace(placeholder, file_url(url))
    return f"<style>{css}</style>"

def render(template_name: str, css_name: str, values: dict[str, Any]) -> str:
    page, css = load_asset_html(template_name.removesuffix(".html"), "crypto_card_base", css_name.removesuffix(".css"))
    page = page.replace("{{STYLE_BLOCK}}", style_block(css))
    html_keys = {key for key in values if key.endswith("_HTML")}
    for key, value in values.items():
        if key not in html_keys:
            page = page.replace("{{" + key + "}}", str(value))
    for key in html_keys:
        page = page.replace("{{" + key + "}}", str(values[key]))
    return page

def output_path(kind: str, symbol: str) -> str:
    safe_symbol = "".join(ch for ch in str(symbol) if ch.isalnum() or ch in "-_") or "symbol"
    stamp = time.time_ns() // 1_000_000
    return get_output_path(f"crypto_{kind}_{safe_symbol}_{stamp}")

async def shoot(page: str, output_path: str) -> str:
    async with Chrome() as chrome:
        await chrome.screenshot_html(page, output_path, "card-root", device_scale=2.0)
    return output_path

async def build(template_name: str, css_name: str, kind: str, symbol: str, values: dict[str, Any]) -> str | None:
    try: page = await asyncio.to_thread(render, template_name, css_name, values)
    except Exception as exc:
        logger.warning(f"Binance {kind} 卡片模板渲染失败: {type(exc).__name__}: {exc}")
        return None
    try: return await shoot(page, output_path(kind, symbol))
    except Exception as exc:
        logger.warning(f"Binance {kind} 卡片截图失败: {type(exc).__name__}: {exc}")
        return None

async def build_positions_card(data: dict[str, Any]) -> str | None:
    return await build("crypto_positions_card.html", "crypto_positions_card.css","positions", str(data.get("COUNT") or "positions"), data)

async def build_receipt_card(kind: str, data: dict[str, Any]) -> str | None:
    is_open = kind == "open"
    return await build("crypto_receipt_open.html" if is_open else "crypto_receipt_close.html", "crypto_receipt_card.css", "open" if is_open else "close",
        str(data.get("SYMBOL") or kind), data)

async def build_pnl_card(data: dict[str, Any]) -> str | None:
    return await build("crypto_pnl_card.html", "crypto_pnl_card.css", "pnl", "7d", data)
