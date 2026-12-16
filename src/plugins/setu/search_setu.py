from typing import List, Dict

from nonebot import logger
from PicImageSearch import AnimeTrace, Ascii2D, Iqdb, Network, SauceNAO
from passwords import get_passwords

SAUCENAO_MIN_SIMILARITY = 80.0
IQDB_MIN_SIMILARITY = 80.0
ENGINE_ORDER = ("SauceNAO", "IQDB", "Ascii2D", "AnimeTrace")


def get_first_url(item, *fields):
    for field in fields:
        value = getattr(item, field, None)
        if isinstance(value, str) and value.startswith("http"): return value
    for field in fields:
        value = getattr(item, field, None)
        if isinstance(value, list):
            for entry in value:
                href = getattr(entry, "href", entry)
                if isinstance(href, str) and href.startswith("http"): return href
    return ""


def sauce_rows(response, limit):
    rows = []
    for item in response.raw[:limit]:
        row = {"engine": "SauceNAO"}
        if getattr(item, "title", ""): row["title"] = str(item.title)
        similarity = getattr(item, "similarity", None)
        if similarity is not None: row["similarity"] = f"{float(similarity):.2f}"
        if getattr(item, "author", ""): row["author"] = str(item.author)
        url = get_first_url(item, "url") or get_first_url(item, "ext_urls")
        if url: row["url"] = url
        rows.append(row)
    high = any(float(getattr(item, "similarity", 0) or 0) >= SAUCENAO_MIN_SIMILARITY for item in response.raw)
    return rows, high


def ascii2d_rows(response, limit):
    rows = []
    for item in response.raw[:limit]:
        row = {"engine": "Ascii2D"}
        if getattr(item, "title", ""): row["title"] = str(item.title)
        if getattr(item, "author", ""): row["author"] = str(item.author)
        url = get_first_url(item, "url", "url_list")
        if url: row["url"] = url
        if len(row) > 1: rows.append(row)
    high = any(bool(row.get("url")) for row in rows)
    return rows, high


def iqdb_rows(response, limit):
    rows = []
    for item in response.raw[:limit]:
        row = {"engine": "IQDB"}
        if getattr(item, "source", ""): row["title"] = str(item.source)
        similarity = getattr(item, "similarity", None)
        if similarity is not None: row["similarity"] = f"{float(similarity):.2f}"
        if getattr(item, "url", ""): row["url"] = str(item.url)
        if getattr(item, "size", ""): row["detail"] = str(item.size)
        if len(row) > 1: rows.append(row)
    high = any(float(getattr(item, "similarity", 0) or 0) >= IQDB_MIN_SIMILARITY for item in response.raw)
    return rows, high


def animetrace_rows(response, limit):
    rows = []
    for item in response.raw[:limit]:
        characters = getattr(item, "characters", []) or []
        if not characters: continue
        row = {"engine": "AnimeTrace", "title": " / ".join(f"{character.name} ({character.work})" for character in characters)}
        rows.append(row)
    return rows, bool(rows)


async def search_setu(setu_url: str, search_num: int = 1, proxy: str = "") -> List[Dict[str, str]]:
    limit = max(search_num, 1)
    fallback = None
    async with Network(proxies=proxy or None) as client:
        for engine in ENGINE_ORDER:
            try:
                if engine == "SauceNAO":
                    response = await SauceNAO(api_key=get_passwords("saucenao_api"), numres=limit, client=client).search(url=setu_url)
                    rows, high = sauce_rows(response, limit)
                elif engine == "Ascii2D":
                    response = await Ascii2D(client=client).search(url=setu_url)
                    rows, high = ascii2d_rows(response, limit)
                elif engine == "IQDB":
                    response = await Iqdb(client=client).search(url=setu_url)
                    rows, high = iqdb_rows(response, limit)
                else:
                    response = await AnimeTrace(client=client).search(url=setu_url)
                    rows, high = animetrace_rows(response, limit)
            except Exception:
                logger.debug(f"setu search failed on {engine}", exc_info=True)
                continue
            if rows and fallback is None: fallback = rows
            if high: return rows
    return fallback or []
