from nonebot import get_plugin_config
from nonebot import logger
from nonebot.plugin import PluginMetadata
from nonebot.adapters.onebot.v11 import GroupMessageEvent
from nonebot.params import CommandArg
import os

from .config import Config
from .get_setu import get_setu
from .search_setu import search_setu

from utils import global_plugin_ctrl

__plugin_meta__ = PluginMetadata(
    name="setu",
    description="",
    usage="",
    config=Config,
)

config = get_plugin_config(Config)

_setu = global_plugin_ctrl.create_plugin(names = ["setu", "涩图"], description = "来点涩图",
                                         help_info = """
                                                        /setu 返回随机色图
                                                        /setu search 对消息记录中的图片回复该指令进行以图搜图
                                                        /setu [tags] 返回指定tags的色图; 可以传入多个tag, 以空格分隔
                                                     """,
                                         default_on = True, priority = 1)
                                         

setu = _setu.base_plugin

@setu.handle()
async def setu_handle(event: GroupMessageEvent, args = CommandArg()):
    if not _setu.check_plugin_ctrl(event.group_id): await setu.finish("该插件在本群中已关闭")
    if _setu.check_base_plugin_functions(cmd_params:=args.extract_plain_text()): return
    if cmd_params == "search":
        source_url = None
        if event.reply:
            for seg in event.reply.message:
                if seg.type == "image":
                    source_url = seg.data.get("url")
                    break
        if not source_url: await setu.finish("请回复一张图片后再发送 /setu search")
        try:
            result = await search_setu(source_url, proxy=config.picimagesearch_proxy or os.getenv("PICIMAGESEARCH_PROXY", ""))
        except Exception:
            logger.exception("setu search failed")
            await setu.finish("搜图失败，请稍后再试")
        if not result: await setu.finish("没有找到搜索结果")
        result_str = "Search result(s):\n"
        for item in result:
            result_str += f"{item}\n"
        await setu.finish(result_str)
    else:
        setu_tags = args.extract_plain_text().split(" ")
        message = await get_setu(setu_tags)
        await setu.finish(message = message)

setu.append_handler(setu_handle)
