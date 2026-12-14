import asyncio
import logging
from typing import Any
import nonebot
from nonebot import get_driver
from nonebot.permission import SUPERUSER
from nonebot.plugin import PluginMetadata
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageSegment, Bot
from .utils import Config
from . import binance_market as bm
from .market_data import get_market_data
from .market_kline import get_crypto_kline
from .fear_greed_index import get_market_fear_greed_index
from .binance_sync import BinanceLiveSync
from utils import global_plugin_ctrl

logger = logging.getLogger("crypto")
__plugin_meta__ = PluginMetadata(
    name="crypto",
    description="",
    usage="",
    config=Config,
)
driver = get_driver()
crypto_plugin = global_plugin_ctrl.create_plugin(
    names=["crypto"],
    description="binance/okx 永续行情与实盘同步",
    help_info="""
                /crypto [-bn|-okx] 查看对应交易所 USDT 永续 2 小时成交额异动（默认 bn）
                /crypto index 查看当日市场恐慌 & 贪婪指数
                /crypto [name] [-bn|-okx] 查看 [name] 币种过去 24 小时的 15 分钟 K 线图
                /crypto [name] [interval] [-bn|-okx] 返回 [name] 币种的 K 线图，如 15m/1h/4h/1d
                /crypto sync on|off 开启/关闭本群实盘同步（仅超级用户）
                /crypto sync status 查看同步状态
                /crypto sync positions 推送当前持仓图片卡片（仅超级用户）
                /crypto sync pnl [days] 推送盈亏统计图片卡片（仅超级用户）
              """,
    default_on=True,
    priority=1,
)
crypto = crypto_plugin.base_plugin
live_sync = BinanceLiveSync()
bot_loop: asyncio.AbstractEventLoop | None = None

def dispatch_group_message(group_id: int, message: Any, kind: str) -> None:
    loop = bot_loop
    if loop is None or loop.is_closed():
        logger.warning("实盘同步: bot 事件循环不可用，跳过群 %s 的%s", group_id, kind)
        return

    async def deliver() -> Any:
        try:
            bot = nonebot.get_bot()
            return await bot.send_group_msg(group_id=group_id, message=message)
        except Exception:
            logger.exception("实盘同步: 向群 %s 发送%s失败", group_id, kind)
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        loop.create_task(deliver())
        return
    try: asyncio.run_coroutine_threadsafe(deliver(), loop)
    except Exception: logger.exception("实盘同步: 提交群 %s 的%s失败", group_id, kind)

def sync_sender(group_id: int, text: str) -> None:
    dispatch_group_message(group_id, text, "消息")

def sync_image_sender(group_id: int, path: str) -> None:
    dispatch_group_message(group_id, MessageSegment.image("file:///" + path), "卡片")
    
live_sync.set_sender(sync_sender)
live_sync.set_image_sender(sync_image_sender)

async def sync_command(event: GroupMessageEvent, parts: list[str], bot: Bot) -> Any:
    if not await SUPERUSER(bot, event): await crypto.finish("实盘同步仅限超级用户使用")
    sub = parts[0].lower() if parts else "status"
    if sub in ("on", "开启"):
        try:
            if not live_sync.started: await asyncio.to_thread(live_sync.start)
            live_sync.subscribe(event.group_id)
        except bm.BinanceConfigError as exc: await crypto.finish(f"实盘同步开启失败：{exc}")
        except Exception as exc:
            logger.exception("实盘同步开启失败")
            await crypto.finish(f"实盘同步开启失败：{type(exc).__name__}: {exc}")
        await crypto.finish("已开启本群实盘同步\n\n" + live_sync.status_text())
    if sub in ("off", "关闭"):
        live_sync.unsubscribe(event.group_id)
        if not live_sync.subscribers():
            await asyncio.to_thread(live_sync.stop)
            await crypto.finish("已关闭本群实盘同步，当前没有订阅群，同步已停止")
        await crypto.finish("已关闭本群实盘同步")
    if sub in ("status", "状态"): await crypto.finish(live_sync.status_text())
    if sub in ("positions", "position", "持仓"):
        try:
            from .card_render import build_positions_card
            data = await asyncio.to_thread(live_sync.positions_card_data)
            path = await build_positions_card(data)
        except Exception as exc:
            logger.exception("Binance 持仓卡片生成失败")
            await crypto.finish(f"持仓查询失败：{type(exc).__name__}: {exc}")
        if path: await crypto.finish(MessageSegment.image("file:///" + path))
        await crypto.finish(await asyncio.to_thread(live_sync.positions_text))
    if sub in ("pnl", "盈亏"):
        days = 1
        if len(parts) > 1:
            try: days = int(parts[1])
            except ValueError: await crypto.finish("天数需要是整数，例如：/crypto sync pnl 7")
        try:
            from .card_render import build_pnl_card
            data = await asyncio.to_thread(live_sync.pnl_card_data, days)
            path = await build_pnl_card(data)
        except Exception as exc:
            logger.exception("Binance 盈亏卡片生成失败")
            await crypto.finish(f"盈亏统计失败：{type(exc).__name__}: {exc}")
        if path: await crypto.finish(MessageSegment.image("file:///" + path))
        await crypto.finish(await asyncio.to_thread(live_sync.pnl_text, days))
    await crypto.finish("用法：/crypto sync on|off|status|positions|pnl [days]")

@crypto.handle()
async def crypto_handle(event: GroupMessageEvent, bot: Bot, args=CommandArg()):
    if not crypto_plugin.check_plugin_ctrl(event.group_id): await crypto.finish("该插件在本群中已关闭")
    cmd_params = args.extract_plain_text().strip()
    if not cmd_params:
        message = await asyncio.to_thread(get_market_data)
        await crypto.finish(message=message)
    if crypto_plugin.check_base_plugin_functions(cmd_params): return
    if cmd_params.lower() == "index":
        message = await asyncio.to_thread(get_market_fear_greed_index)
        await crypto.finish(message=message)
    parts = cmd_params.split()
    source = "bn"
    if parts and parts[-1].lower() in ("-bn", "-okx"):
        source = parts[-1][1:].lower()
        parts = parts[:-1]
    if not parts:
        message = await asyncio.to_thread(get_market_data, source)
        await crypto.finish(message=message)
    if parts[0].lower() == "sync": await sync_command(event, parts[1:], bot)
    if len(parts) == 1:
        message = await asyncio.to_thread(get_crypto_kline, parts[0], "15m", source)
        await crypto.finish(message=message)
    if len(parts) == 2:
        message = await asyncio.to_thread(get_crypto_kline, parts[0], parts[1], source)
        await crypto.finish(message=message)
    if len(parts) > 2:
        await crypto.finish("参数过多，用法：/crypto [name] [interval] [-bn|-okx]")
    await crypto.finish("用法：/crypto [name] [interval] [-bn|-okx]")
crypto.append_handler(crypto_handle)

@driver.on_startup
async def startup_crypto_live() -> None:
    global bot_loop
    bot_loop = asyncio.get_running_loop()
    live_sync.set_sender(sync_sender)
    live_sync.set_image_sender(sync_image_sender)
    if not bm.has_credentials():
        logger.info("实盘同步未配置 binance_api_key/binance_api_secret，跳过自动启动")
        return
    try:
        await asyncio.to_thread(live_sync.start)
        logger.info("实盘同步已自动启动")
    except Exception: logger.exception("实盘同步自动启动失败")

@driver.on_shutdown
async def shutdown_crypto_live() -> None:
    try: await asyncio.to_thread(live_sync.stop)
    except Exception: logger.exception("实盘同步停止失败")
