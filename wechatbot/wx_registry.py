# -*- coding: utf-8 -*-
"""
微信客户端注册表（依赖注入点）

为什么需要它：
    有些业务模块（如 chat_type 判断群聊/私聊）需要访问微信客户端 `wx`
    和机器人自身昵称 `ROBOT_WX_NAME`。若让这些模块直接 `import bot`，
    会形成循环依赖（bot → 业务模块 → bot）。

    所以这里只做一个「注册表」：bot.py 在 import 期把 wx 与昵称注册进来，
    业务模块通过 get_wx() / get_robot_name() 取用。
    这样平台依赖是单向注入的，业务模块对 bot 零依赖。

注意：
    - 本模块不连接微信、不做任何 IO
    - 未注册时 get_wx() 返回 None，调用方需自行判空（保留原代码的容错语义）
"""

from typing import Any, Optional

from .logging_setup import logger

__all__ = ["register_wx", "register_robot_name", "get_wx", "get_robot_name",
           "is_registered"]

_wx_client: Optional[Any] = None
_robot_name: Optional[str] = None


def register_wx(client: Any) -> None:
    """注册微信客户端实例（由 bot.py 在初始化成功后调用）。"""
    global _wx_client
    _wx_client = client
    logger.debug("wx 客户端已注册到 wx_registry")


def register_robot_name(name: Optional[str]) -> None:
    """注册机器人自身微信昵称（用于群聊 @ 识别）。"""
    global _robot_name
    _robot_name = name
    logger.debug(f"机器人昵称已注册: {name!r}")


def get_wx() -> Optional[Any]:
    """取微信客户端；未注册时返回 None。"""
    return _wx_client


def get_robot_name() -> Optional[str]:
    """取机器人自身昵称；未注册时返回 None。"""
    return _robot_name


def is_registered() -> bool:
    """是否已注册客户端（便于启动自检与测试）。"""
    return _wx_client is not None
