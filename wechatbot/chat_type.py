# -*- coding: utf-8 -*-
"""
聊天窗口类型判断（群聊 / 私聊）—— 从 bot.py 抽出

搬运的三个函数（逻辑逐字未改）：
    get_chat_type_info(user_name)    实时查询某聊天窗口是群聊还是私聊
    update_group_chat_cache()        批量刷新缓存
    is_user_group_chat(user_name)    查询缓存（未命中则实时查询）

两处等价改写：
    1. `wx` → wx_registry.get_wx()（避免业务模块反向依赖 bot.py）
    2. 缓存与用户列表改为本模块统一持有：
         - 缓存字典/锁：原先 bot.py 里的 group_chat_cache / group_cache_lock
           （仅本组函数使用，故随函数一起搬走，不再占用 runtime）
         - 用户列表：调用时从 config.LISTEN_LIST 读取，支持 WebUI 改完即生效

失败语义保持不变：查不到一律按「私聊」处理，绝不抛异常打断消息流程。
"""

import threading

from .logging_setup import logger
from .wx_registry import get_wx

__all__ = [
    "get_chat_type_info",
    "update_group_chat_cache",
    "is_user_group_chat",
    "group_chat_cache",
    "clear_group_chat_cache",
]

# 群聊类型缓存：{user_name: is_group_chat}
group_chat_cache = {}
group_cache_lock = threading.Lock()


def _listen_user_names():
    """调用时从 config.py 读取监听用户列表（读不到则返回空列表）。"""
    try:
        import config
        return [entry[0] for entry in getattr(config, "LISTEN_LIST", []) or []]
    except Exception as e:
        logger.warning(f"读取 LISTEN_LIST 失败: {e}")
        return []


def get_chat_type_info(user_name):
    """
    获取指定用户的聊天窗口类型信息（群聊或私聊）

    Args:
        user_name (str): 用户昵称

    Returns:
        bool: True表示群聊，False表示私聊，None表示未找到或出错
    """
    try:
        wx = get_wx()
        if wx is None:
            logger.warning("wx 客户端未注册，无法判断聊天类型")
            return None

        # 获取所有聊天窗口
        chats = wx.GetAllSubWindow()
        for chat in chats:
            chat_info = chat.ChatInfo()
            # 获取聊天窗口的名称/标识符
            chat_who = getattr(chat, 'who', None) or chat_info.get('who', None)

            # 只处理匹配的聊天窗口
            if chat_who == user_name:
                chat_type = chat_info.get('chat_type')
                is_group = (chat_type == 'group')
                logger.info(f"找到用户 '{user_name}' 的聊天类型: {chat_type} ({'群聊' if is_group else '私聊'})")
                return is_group

        logger.warning(f"未找到用户 '{user_name}' 的聊天窗口信息")
        return None

    except Exception as e:
        logger.error(f"获取用户 '{user_name}' 聊天类型时出错: {e}")
        return None


def update_group_chat_cache():
    """
    更新群聊缓存信息
    """
    global group_chat_cache

    try:
        with group_cache_lock:
            logger.info("开始更新群聊类型缓存...")
            for user_name in _listen_user_names():
                chat_type_result = get_chat_type_info(user_name)
                if chat_type_result is not None:
                    group_chat_cache[user_name] = chat_type_result
                    logger.info(f"缓存用户 '{user_name}': {'群聊' if chat_type_result else '私聊'}")
                else:
                    logger.warning(f"无法确定用户 '{user_name}' 的聊天类型，将默认处理为私聊")
                    group_chat_cache[user_name] = False

            logger.info(f"群聊类型缓存更新完成，共缓存 {len(group_chat_cache)} 个用户信息")

    except Exception as e:
        logger.error(f"更新群聊缓存时出错: {e}")


def is_user_group_chat(user_name):
    """
    检查指定用户是否为群聊

    Args:
        user_name (str): 用户昵称

    Returns:
        bool: True表示群聊，False表示私聊
    """
    with group_cache_lock:
        # 如果缓存中没有该用户信息，则实时获取
        if user_name not in group_chat_cache:
            chat_type_result = get_chat_type_info(user_name)
            if chat_type_result is not None:
                group_chat_cache[user_name] = chat_type_result
            else:
                # 如果无法获取，默认为私聊
                group_chat_cache[user_name] = False

        return group_chat_cache.get(user_name, False)


def clear_group_chat_cache():
    """清空缓存（测试与配置变更时使用）。"""
    with group_cache_lock:
        group_chat_cache.clear()
