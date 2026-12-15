# -*- coding: utf-8 -*-
"""
运行时状态与路径单点（从 bot.py 抽出）

为什么需要这个模块：
    bot.py 里有 21 个模块级可变全局（can_send_messages、user_queues、chat_contexts、
    user_timers、recurring_reminders …），由不同函数以 `global` 语句读写。
    拆分后这些状态必须只有一个归属，否则会出现「模块 A 改了、模块 B 看到旧值」
    的隐蔽 bug —— 这是单文件拆多模块最典型的翻车点。

    runtime 就是那个唯一归属：所有跨模块共享的可变状态都放这里，
    其他模块一律 `from . import runtime` 后通过 `runtime.xxx` 访问，
    **不再使用 `global` 语句**。

依赖规则：
    - runtime 不依赖 wechatbot 包内任何其他模块（只依赖 logging_setup 取 logger）
    - 因此它处于依赖图最底层，任何模块都可以安全导入它

注意：本模块在 import 期只做「定义」，不连接微信、不启动线程、不读写用户数据。
"""

import logging
import os
import threading
from typing import Any, Dict, List, Optional

from .logging_setup import logger

__all__ = [
    "root_dir", "user_names", "prompt_mapping",
    "CHAT_CONTEXTS_FILE", "USER_TIMERS_FILE", "RECURRING_REMINDERS_FILE",
    "group_chat_cache", "group_cache_lock",
    "user_queues", "queue_lock", "chat_contexts",
    "recurring_reminders", "recurring_reminder_lock",
    "active_timers", "timer_lock", "next_timer_id",
    "user_timers", "user_wait_times", "emoji_timer", "emoji_timer_lock",
    "can_send_messages", "is_sending_message",
    "user_last_msg", "bot_last_sent_msg",
    "program_start_time", "last_received_message_timestamp",
    "get_root_dir",
]

# ============================================================================
# 路径
# ============================================================================

def get_root_dir() -> str:
    """
    项目根目录（即 bot.py 所在目录 / wechatbot 包的上一级）。

    与原 bot.py 的 `root_dir = os.path.dirname(os.path.abspath(__file__))` 等价：
    bot.py 就在项目根目录下，而本模块位于 <root>/wechatbot/，故取两级。
    """
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


root_dir = get_root_dir()

# ============================================================================
# 用户配置派生（由 main 在启动前用 config.LISTEN_LIST 填充）
# ============================================================================
# 说明：这两个字典在 bot.py 里是 import 期由 LISTEN_LIST 推导的。
#       为避免 runtime 直接依赖 config（config 是用户可改文件，且 WebUI 会动态写它），
#       这里只提供空容器 + 一个初始化函数，由 bot.py 在导入后立即调用。
user_names: List[str] = []
prompt_mapping: Dict[str, str] = {}


def init_user_mapping(listen_list) -> None:
    """按 config.LISTEN_LIST 初始化 user_names / prompt_mapping（保持原语义）。"""
    global user_names, prompt_mapping
    user_names = [entry[0] for entry in listen_list]
    prompt_mapping = {entry[0]: entry[1] for entry in listen_list}


# ============================================================================
# 持久化文件名 / 常量
# ============================================================================
CHAT_CONTEXTS_FILE = "chat_contexts.json"      # 聊天上下文存储文件
USER_TIMERS_FILE = "user_timers.json"          # 用户计时器状态文件
RECURRING_REMINDERS_FILE = "recurring_reminders.json"  # 重复/长期提醒文件

# ============================================================================
# 群聊类型缓存
# ============================================================================
group_chat_cache: Dict[str, bool] = {}          # {user_name: is_group_chat}
group_cache_lock = threading.Lock()

# ============================================================================
# 消息队列与聊天上下文
# ============================================================================
user_queues: Dict[str, Dict[str, Any]] = {}     # {user_id: {'messages': [...], ...}}
queue_lock = threading.Lock()                   # 队列访问锁
chat_contexts: Dict[str, List[Dict[str, str]]] = {}  # {user_id: [{'role','content'}]}

# ============================================================================
# 提醒（重复 / 长期一次性）
# ============================================================================
recurring_reminders: List[Dict[str, Any]] = []
recurring_reminder_lock = threading.RLock()

# 短期一次性提醒定时器：{(user_id, timer_id): Timer}
active_timers: Dict[Any, Any] = {}
timer_lock = threading.Lock()
next_timer_id = 0

# ============================================================================
# 主动消息计时器
# ============================================================================
user_timers: Dict[str, float] = {}
user_wait_times: Dict[str, float] = {}
emoji_timer: Optional[Any] = None
emoji_timer_lock = threading.Lock()

# ============================================================================
# 发送状态
# ============================================================================
# can_send_messages 使用 threading.Event 保证多线程下的原子性：
#   - set()  == 允许发送
#   - clear() == 暂停发送（如正在识别图片）
can_send_messages = threading.Event()
can_send_messages.set()
is_sending_message = False

# ============================================================================
# 拍一拍 / 撤回 功能所需的消息对象引用
# ============================================================================
user_last_msg: Dict[str, Any] = {}        # {user_id: msg} 用户最后发送的消息
bot_last_sent_msg: Dict[str, Any] = {}    # {user_id: msg} 机器人最后发送的消息

# ============================================================================
# 定时重启相关
# ============================================================================
program_start_time = 0.0                  # 程序启动时间戳
last_received_message_timestamp = 0.0     # 最后一次活动时间戳

logger.debug("runtime 模块已初始化，root_dir=%s", root_dir)
