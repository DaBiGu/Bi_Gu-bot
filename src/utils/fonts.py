import os
from PIL import ImageFont

FONTS = {"noto-sans": os.getcwd() + "/src/assets/fonts/NotoSansCJKsc-VF.otf",
         "noto-sans-regular": os.getcwd() + "/src/assets/fonts/NotoSansSC-Regular.ttf",
         "yahei-consolas": os.getcwd() + "/src/assets/fonts/YaHei-consolas-hybrid.ttf",
         "xi_bei-bao": os.getcwd() + "/src/assets/fonts/xi_bei_bao.ttf",
         "roboto-mono": os.getcwd() + "/src/assets/fonts/RobotoMono-Regular.ttf",
         "xiaolai": os.getcwd() + "/src/assets/fonts/XiaolaiSC-Regular.ttf",
         "HYWenHei-65W": os.getcwd() + "/src/assets/fonts/HYWenHei-65W.ttf",
         "HYWenHei-85W": os.getcwd() + "/src/assets/fonts/HYWenHei-85W.otf",
         "Saira": os.getcwd() + "/src/assets/fonts/Saira-Regular.ttf",
         "sourcehan-sans": os.getcwd() + "/src/assets/fonts/SourceHanSansSC-Regular.ttf",
         "noto-color-emoji": os.getcwd() + "/src/assets/fonts/NotoColorEmoji-Regular.ttf",
         "binance-nova": os.getcwd() + "/src/assets/fonts/BinanceNova-Regular.woff2",
         "binance-nova-medium": os.getcwd() + "/src/assets/fonts/BinanceNova-Medium.woff2",
         "binance-nova-semibold": os.getcwd() + "/src/assets/fonts/BinanceNova-SemiBold.woff2",
         "binance-nova-bold": os.getcwd() + "/src/assets/fonts/BinanceNova-Bold.woff2",}

def get_font_path(font_name: str) -> str:
    return FONTS[font_name]

def get_font(font_name: str, size: int, weight: int = None) -> ImageFont:
    font = ImageFont.truetype(FONTS[font_name], size)
    if weight: font.set_variation_by_axes([weight])
    return font
