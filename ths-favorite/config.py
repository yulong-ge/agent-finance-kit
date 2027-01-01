from __future__ import annotations

import os
from typing import Dict

DEFAULT_HEADERS: Dict[str, str] = {
    "User-Agent": (
        "Hexin_Gphone/11.28.03 (Royal Flush) hxtheme/0 innerversion/G037.09.028.1.32 "
        "followPhoneSystemTheme/0 userid/000000000 getHXAPPAccessibilityMode/0 "
        "hxNewFont/1 isVip/0 getHXAPPFontSetting/normal getHXAPPAdaptOldSetting/0 okhttp/3.14.9"
    ),
}

API_BASE_URL: str = "https://ugc.10jqka.com.cn"
SELF_STOCK_V2_BASE_URL: str = "https://t.10jqka.com.cn"
SELF_STOCK_V2_LIST_PATH: str = "/newcircle/group/getSelfStockWithMarket/"
SELF_STOCK_V2_MODIFY_PATH: str = "/newcircle/group/modifySelfStock/"

ENDPOINTS = {
    "query_groups": "/optdata/selfgroup/open/api/group/v1/query",
    "add_item": "/optdata/selfgroup/open/api/content/v1/add",
    "delete_item": "/optdata/selfgroup/open/api/content/v1/delete",
    "add_group": "/optdata/selfgroup/open/api/group/v1/add",
    "delete_group": "/optdata/selfgroup/open/api/group/v1/delete",
    "share_group": "/optdata/sharing_service/open/api/sharing/v1/create",
}

_CACHE_DIR = os.path.expanduser(os.environ.get("THS_CACHE_DIR", "")) if os.environ.get("THS_CACHE_DIR") else ""


def _cache_path(env_override: str, filename: str) -> str:
    explicit = os.environ.get(env_override)
    if explicit:
        return os.path.expanduser(explicit)
    if _CACHE_DIR:
        return os.path.join(_CACHE_DIR, filename)
    return filename


GROUP_CACHE_FILE: str = _cache_path("THS_GROUP_CACHE", "ths_favorite_cache.json")
SELF_STOCK_CACHE_FILE: str = _cache_path("THS_SELF_STOCK_CACHE", "ths_self_stock_cache.json")
COOKIE_CACHE_FILE: str = _cache_path("THS_COOKIE_CACHE", "ths_cookie_cache.json")
COOKIE_CACHE_TTL_SECONDS: int = 24 * 60 * 60
SELF_STOCK_GROUP_ID: str = "__selfstock__"
SELF_STOCK_DEFAULT_NAME: str = "我的自选"

DEFAULT_FROM_PARAM: str = "sjcg_gphone"
GROUP_QUERY_TYPES: str = "0,1"
DEFAULT_HTTP_TIMEOUT: float = 10.0
SELF_STOCK_HTTP_TIMEOUT: float = 10.0
