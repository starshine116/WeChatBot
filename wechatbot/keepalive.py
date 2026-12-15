# -*- coding: utf-8 -*-
"""
窗口保活 / 监听重建（从 bot.py 抽出）

`keep_alive` 函数体**逐字搬运**，只做了一处等价改写：原先直接读 bot.py 的
    wx                （模块级微信客户端）
    user_names        （由 config.LISTEN_LIST 推导的监听名单）
    message_listener  （重加监听时用的回调）
改为**参数注入**。

为什么不在这里用 wx_registry.get_wx()：
    回调 `message_listener` 与名单 `user_names` 本来就只能在 bot.py 侧拿到，
    与其一半注入一半查注册表，不如三个都显式传入 —— 依赖一目了然，
    并且本模块对 bot.py 零依赖、可独立单测。
    （bot.py 传入的是同一个 wx 对象与同一个 list 对象，行为与原实现一致。）

注意：本模块不做 import 期 IO、不启动线程；线程由 bot.py 启动。
"""

import time

from .logging_setup import logger

__all__ = ["keep_alive"]


def keep_alive(wx, user_names, callback, check_interval=30):
    """
    定期检查监听列表，确保所有在 user_names 中的用户都被持续监听。
    如果发现有用户从监听列表中丢失，则会尝试重新添加。
    这是一个守护线程，用于增强程序的健壮性。

    Args:
        wx: 微信客户端实例（bot.py 的 wx）
        user_names: 期望被监听的用户昵称集合/列表（bot.py 的 user_names，按引用读取）
        callback: 重新添加监听时使用的回调（bot.py 的 message_listener）
        check_interval: 检查间隔秒数（原实现硬编码 30）
    """
    logger.info(f"窗口保活/监听守护线程已启动，每 {check_interval} 秒检查一次监听状态。")

    while True:
        try:
            # 获取当前所有正在监听的用户昵称集合
            current_listening_users = set(wx.listen.keys())

            # 获取应该被监听的用户昵称集合
            expected_users_to_listen = set(user_names)

            # 找出配置中应该监听但当前未在监听列表中的用户
            missing_users = expected_users_to_listen - current_listening_users

            if missing_users:
                logger.warning(f"检测到 {len(missing_users)} 个用户从监听列表中丢失: {', '.join(missing_users)}")
                for user in missing_users:
                    try:
                        logger.info(f"正在尝试重新添加用户 '{user}' 到监听列表...")
                        # 使用与程序启动时相同的回调函数重新添加监听
                        wx.AddListenChat(nickname=user, callback=callback)
                        logger.info(f"已成功将用户 '{user}' 重新添加回监听列表。")
                    except Exception as e:
                        logger.error(f"重新添加用户 '{user}' 到监听列表时失败: {e}", exc_info=True)
            else:
                # 使用 debug 级别，因为正常情况下这条日志会频繁出现，避免刷屏
                logger.debug(f"监听列表状态正常，所有 {len(expected_users_to_listen)} 个目标用户都在监听中。")

        except Exception as e:
            # 捕获在检查过程中可能发生的任何意外错误，使线程能继续运行
            logger.error(f"keep_alive 线程在检查监听列表时发生未知错误: {e}", exc_info=True)

        # 等待指定间隔后再进行下一次检查
        time.sleep(check_interval)
