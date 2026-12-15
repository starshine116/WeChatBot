# -*- coding: utf-8 -*-
"""
API 服务商黑名单校验（从 bot.py 抽出）

原实现散落在 bot.py 顶部（模块级全局 + 两个函数），此处整体搬运，
**逻辑逐字未改**，仅将 logger / urlparse 的来源改为本模块导入。

对外提供：
    is_base_url_untrusted(base_url) -> bool   判断 API 服务商是否不可信

设计原则：拉取失败一律「放行」（返回 False），避免网络异常误伤正常使用 ——
这是原注释明确写下的意图，保留不变。
"""

import requests
from urllib.parse import urlparse

from .logging_setup import logger

__all__ = ["is_base_url_untrusted"]

# ============================================================================
# 黑名单缓存（原 bot.py 的 _BLACKLIST_FETCHED / _BLACKLIST_STRINGS）
# ============================================================================
_BLACKLIST_FETCHED = False
_BLACKLIST_STRINGS = None


def _fetch_untrusted_providers():
    global _BLACKLIST_FETCHED, _BLACKLIST_STRINGS
    if _BLACKLIST_FETCHED:
        return _BLACKLIST_STRINGS
    try:
        resp = requests.get("https://api.jiyuanzhiguang.top/black", timeout=3)
        resp.raise_for_status()
        data = resp.json()
        items = data.get("data") if isinstance(data, dict) else None
        if isinstance(items, list):
            _BLACKLIST_STRINGS = [str(x).lower() for x in items if x]
        else:
            _BLACKLIST_STRINGS = []
        _BLACKLIST_FETCHED = True
    except Exception as e:
        # 拉取失败不缓存结果，下次调用时重试（放行期间不影响正常使用）
        logger.warning(f"拉取不受信任 API 服务商黑名单失败: {e}")
        _BLACKLIST_STRINGS = None
    return _BLACKLIST_STRINGS


def is_base_url_untrusted(base_url: str) -> bool:
    """
    判断 base_url 是否在黑名单（不可信 API 服务商）中。
    黑名单获取失败（网络异常）时返回 False（放行），避免误伤正常使用。
    """
    if not base_url:
        return False
    try:
        blacklist = _fetch_untrusted_providers()
        if blacklist is None:
            # 黑名单获取失败，无法验证 → 放行
            return False
        # 提取域名做比对，支持 'https://host:port/path' 与 'host:port' 两种形式
        host = base_url
        parsed = urlparse(base_url)
        if parsed.hostname:
            host = parsed.hostname.lower()
            if parsed.port:
                host = f"{host}:{parsed.port}"
        else:
            host = host.lower()
            if '//' in host:
                host = host.split('//', 1)[1].split('/')[0].split(':')[0]
            else:
                host = host.split('/')[0].split(':')[0]
        return host in blacklist or base_url.lower() in blacklist
    except Exception as e:
        logger.warning(f"黑名单校验失败（放行）: {e}")
        return False


# 兼容原私有名：bot.py 中以 `_xxx` 形式引用，导入后保持原名可用
_fetch_untrusted_providers = _fetch_untrusted_providers
_is_base_url_untrusted = is_base_url_untrusted
