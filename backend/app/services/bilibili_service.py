"""Bilibili video search with WBI signature."""
from __future__ import annotations

import hashlib
import time
import urllib.parse
from typing import List

import httpx

_SEARCH_API = "https://api.bilibili.com/x/web-interface/wbi/search/type"
_WBI_NAV_API = "https://api.bilibili.com/x/web-interface/nav"
_BILI_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://www.bilibili.com/",
}

_MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]


def _get_mixin_key(raw: str) -> str:
    if len(raw) < 64:
        return ""
    return "".join(raw[i] for i in _MIXIN_KEY_ENC_TAB)[:32]


_wbi_cache: tuple[str, str] = ("", "")
_wbi_cache_ts: float = 0
_WBI_CACHE_TTL = 3600  # 1 hour


def _get_wbi_keys() -> tuple[str, str]:
    import logging
    global _wbi_cache, _wbi_cache_ts
    now = time.time()
    if _wbi_cache[0] and now - _wbi_cache_ts < _WBI_CACHE_TTL:
        return _wbi_cache
    try:
        resp = httpx.get(_WBI_NAV_API, headers=_BILI_HEADERS, timeout=10)
        data = resp.json().get("data", {})
        img_url = data.get("wbi_img", {}).get("img_url", "")
        sub_url = data.get("wbi_img", {}).get("sub_url", "")
        img_key = img_url.rsplit("/", 1)[-1].split(".")[0] if img_url else ""
        sub_key = sub_url.rsplit("/", 1)[-1].split(".")[0] if sub_url else ""
        _wbi_cache = (img_key, sub_key)
        _wbi_cache_ts = now
        return img_key, sub_key
    except Exception as exc:
        logging.getLogger(__name__).warning("Failed to fetch Bilibili WBI keys: %s", exc)
        return _wbi_cache if _wbi_cache[0] else ("", "")


def _sign_wbi(params: dict) -> dict:
    img_key, sub_key = _get_wbi_keys()
    mixin_key = _get_mixin_key(img_key + sub_key)
    params["wts"] = int(time.time())
    params = dict(sorted(params.items()))
    if not mixin_key:
        return params
    query = urllib.parse.urlencode(params)
    wbi_sign = hashlib.md5((query + mixin_key).encode()).hexdigest()
    params["w_rid"] = wbi_sign
    return params


def search_videos(keyword: str, page: int = 1, page_size: int = 10, order: str = "totalrank") -> dict:
    """Search bilibili videos with WBI signature. Returns structured results."""
    params = _sign_wbi({
        "keyword": keyword,
        "search_type": "video",
        "page": page,
        "page_size": page_size,
        "order": order,
    })

    headers = {**_BILI_HEADERS, "Referer": "https://search.bilibili.com"}

    try:
        resp = httpx.get(_SEARCH_API, params=params, headers=headers, timeout=15)
        data = resp.json()
    except Exception as e:
        return {"error": str(e), "results": [], "total": 0}

    if data.get("code") != 0:
        return {"error": data.get("message", "API error"), "results": [], "total": 0}

    results_data = data.get("data", {})
    raw_results = results_data.get("result", []) or []

    results = []
    for item in raw_results:
        title = item.get("title", "")
        # Strip HTML tags from title
        import re
        title = re.sub(r"<[^>]+>", "", title)

        results.append({
            "bvid": item.get("bvid", ""),
            "title": title,
            "author": item.get("author", ""),
            "play": item.get("play", 0),
            "danmaku": item.get("video_review", 0),
            "duration": item.get("duration", ""),
            "description": item.get("description", "")[:200],
            "pic": item.get("pic", ""),
            "url": f"https://www.bilibili.com/video/{item.get('bvid', '')}",
            "pubdate": item.get("pubdate", 0),
            "tag": item.get("tag", ""),
        })

    return {
        "keyword": keyword,
        "total": results_data.get("numResults", len(results)),
        "page": page,
        "page_size": page_size,
        "results": results,
    }


def search_and_summarize(keyword: str, top_k: int = 5) -> List[dict]:
    """Search bilibili and return top results with brief summary. For integration into resource generation."""
    data = search_videos(keyword, page_size=top_k)
    if data.get("error"):
        return []
    return data.get("results", [])[:top_k]
