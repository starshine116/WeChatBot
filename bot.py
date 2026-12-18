# -*- coding: utf-8 -*-

# ***********************************************************************
# Modified based on the KouriChat project
# Copyright of this modification: Copyright (C) 2025, iwyxdxl
# Licensed under GNU GPL-3.0 or higher, see the LICENSE file for details.
# 
# This file is part of WeChatBot, which includes modifications to the KouriChat project.
# The original KouriChat project's copyright and license information are preserved in the LICENSE file.
# For any further details regarding the license, please refer to the LICENSE file.
# ***********************************************************************

import sys
import base64
import requests
import logging
from datetime import datetime
import datetime as dt
import threading
import time
from openai import OpenAI
import random
from typing import Optional
import pyautogui
import shutil
import re
from PIL import Image
import io
import os
import sys as _sys

# --- 启动引导：确保项目根目录在 sys.path 中 ---
# 目的：无论从哪个工作目录启动 bot.py（Run.bat、config_editor 的 Popen、
# 计划任务、手动 python 绝对路径），下面的 `from config import *`、
# `from wechatbot... import` 以及 wechatbot 包内部的 `import config` 都能解析。
# 说明：`python bot.py` 时 Python 本会把脚本目录放进 sys.path[0]，
# 但 `Popen` 不传 cwd 时 cwd 可能不同；显式引导可消除这一脆弱点。
_PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if _PROJECT_ROOT not in _sys.path:
    _sys.path.insert(0, _PROJECT_ROOT)

# --- 启动引导 2：把工作目录固定到项目根 ---
# 本项目有若干相对路径（微信下载目录 "wxautox文件下载"、临时清理、以及部分
# 配置/记忆文件），从计划任务、服务或别的目录启动时 cwd 可能不是项目目录，
# 会表现为「服务器上找不到文件 / 清理不到临时目录」。这里直接锚定 cwd。
try:
    if os.path.abspath(os.getcwd()) != _PROJECT_ROOT:
        os.chdir(_PROJECT_ROOT)
except Exception:
    pass

from config import *
import queue
import json
from threading import Timer
from bs4 import BeautifulSoup
from urllib.parse import urlparse
import ctypes
import math
import difflib
os.environ["PROJECT_NAME"] = 'iwyxdxl/WeChatBot_WXAUTO_SE'

# 文档阅读功能模块（从 bot.py 拆出的独立模块，见 wechatbot/documents.py）
# 该包不在 import 期连接微信或启动线程，因此可安全在此导入
from wechatbot import documents as doc_reader
# 日志初始化（必须先于其他 wechatbot 子模块导入，见文件说明）
from wechatbot.logging_setup import AsyncHTTPHandler, setup_logging, logger, get_http_handler
# 微信表情 token 处理（修复模型自创 token 泄漏成文字的问题）
from wechatbot import stickers as sticker_util
try:
    # 优先使用本机已授权的定制私有库（不随本发布包分发）
    from wxautox4_wechatbot import WeChat
    from wxautox4_wechatbot.param import WxParam
except ImportError:
    # 回退到可由 Run.bat 从 PyPI 在线安装的公开 wxautox4 包
    from wxautox4 import WeChat
    from wxautox4.param import WxParam

WxParam.ENABLE_FILE_LOGGER = False
WxParam.FORCE_MESSAGE_XBIAS = True

# 生成用户昵称列表和prompt映射字典
user_names = [entry[0] for entry in LISTEN_LIST]
prompt_mapping = {entry[0]: entry[1] for entry in LISTEN_LIST}

# 编码检测和处理辅助函数
# 实现已迁至 wechatbot/fileio.py（消除重复实现），此处通过导入保持同名可用
from wechatbot.fileio import (
    safe_read_file_with_encoding,
    safe_write_file_with_encoding,
)

# 持续监听消息，并且收到消息后回复
wait = 1  # 设置1秒查看一次是否有新消息

# 获取程序根目录
root_dir = os.path.dirname(os.path.abspath(__file__))

# 动态配置读取已迁至 wechatbot/config_access.py（本行由重构脚本插入）
from wechatbot.config_access import get_dynamic_config

# 用户消息队列和聊天上下文管理
user_queues = {}  # {user_id: {'messages': [], 'last_message_time': 时间戳, ...}}
queue_lock = threading.Lock()  # 队列访问锁
chat_contexts = {}  # {user_id: [{'role': 'user', 'content': '...'}, ...]}
CHAT_CONTEXTS_FILE = os.path.join(root_dir, "chat_contexts.json") # 存储聊天上下文的文件名
USER_TIMERS_FILE = os.path.join(root_dir, "user_timers.json")  # 存储用户计时器状态的文件名

# 心跳相关全局变量
HEARTBEAT_INTERVAL = 5  # 秒
FLASK_SERVER_URL_BASE = f'http://localhost:{PORT}' # 使用从config导入的PORT

# --- REMINDER RELATED GLOBALS ---
RECURRING_REMINDERS_FILE = os.path.join(root_dir, "recurring_reminders.json") # 存储重复和长期一次性提醒的文件名
# recurring_reminders 结构:
# [{'reminder_type': 'recurring', 'user_id': 'xxx', 'time_str': 'HH:MM', 'content': '...'},
#  {'reminder_type': 'one-off', 'user_id': 'xxx', 'target_datetime_str': 'YYYY-MM-DD HH:MM', 'content': '...'}]
recurring_reminders = [] # 内存中加载的提醒列表
recurring_reminder_lock = threading.RLock() # 锁，用于处理提醒文件和列表的读写

active_timers = {} # { (user_id, timer_id): Timer_object } (用于短期一次性提醒 < 10min)
timer_lock = threading.Lock()
next_timer_id = 0


# 日志初始化已迁至 wechatbot/logging_setup.py
# 此处用一次调用替换原先的 formatter / AsyncHTTPHandler / logger / console_handler 模块级代码
logger = setup_logging(PORT)

# 获取微信窗口对象
try:
    logger.info("\033[32m正在初始化微信接口...\033[0m")
    wx = WeChat()
    logger.info("\033[32m微信接口初始化成功！\033[0m")
except Exception as e:
    logger.error("\033[31m━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\033[0m")
    logger.error("\033[31m初始化微信接口失败！\033[0m")
    logger.error(f"\033[31m错误: {e}\033[0m")
    logger.error("\033[31m━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\033[0m")
    logger.error("")
    logger.error("\033[33m📋 解决方案：\033[0m")
    logger.error("")
    logger.error("\033[36m方案1: 重启微信\033[0m")
    logger.error("\033[90m   → 适用场景: 出现'NoneType'或'窗口未找到'错误\033[0m")
    logger.error("\033[90m   → 操作步骤: 完全退出微信 → 重新打开 → 登录后再运行\033[0m")
    logger.error("")
    logger.error("\033[36m方案2: 重启Run.bat\033[0m")
    logger.error("\033[90m   → 适用场景: 刚导入配置，出现404错误\033[0m")
    logger.error("\033[90m   → 操作步骤: 关闭当前窗口 → 重新运行Run.bat\033[0m")
    logger.error("")
    logger.error("\033[36m方案3: 检查微信版本\033[0m")
    logger.error("\033[90m   → 适用场景: 上述方法无效，可能版本不兼容\033[0m")
    logger.error("\033[90m   → 要求版本: 微信4.1.2及以上(实测4.1.7可用)\033[0m")
    logger.error(f"\033[90m   → 下载地址: https://www.123865.com/s/tB1wvd-LWaAA\033[0m")
    logger.error("")
    logger.error("\033[31m━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\033[0m")
    exit(1)
# 获取登录用户的名字
ROBOT_WX_NAME = wx.nickname

# 把微信客户端与机器人昵称注册给业务模块（依赖注入，避免业务模块反向 import bot）
from wechatbot.wx_registry import register_wx, register_robot_name
register_wx(wx)
register_robot_name(ROBOT_WX_NAME)

# 存储用户的计时器和随机等待时间
user_timers = {}
user_wait_times = {}
emoji_timer = None
emoji_timer_lock = threading.Lock()
# 全局变量，控制消息发送状态
# can_send_messages 使用 threading.Event 保证多线程下的原子性：
#   - set()  == 允许发送
#   - clear() == 暂停发送（如正在识别图片）
can_send_messages = threading.Event()
can_send_messages.set()
is_sending_message = False

# 用于拍一拍功能的全局变量
user_last_msg = {}  # {user_id: msg对象} 存储每个用户最后发送的消息对象
bot_last_sent_msg = {}  # {user_id: wx.GetLastMessage()} 存储机器人发送给每个用户的最后一条消息

# --- 定时重启相关全局变量 ---
program_start_time = 0.0 # 程序启动时间戳
last_received_message_timestamp = 0.0 # 最后一次活动（收到/处理消息）的时间戳

# API 服务商黑名单校验已迁至 wechatbot/security.py
from wechatbot.security import (
    is_base_url_untrusted,
    _is_base_url_untrusted,
    _fetch_untrusted_providers,
)

# 初始化OpenAI客户端
client = OpenAI(
    api_key=DEEPSEEK_API_KEY,
    base_url=DEEPSEEK_BASE_URL
)

#初始化在线 AI 客户端 (如果启用)
online_client: Optional[OpenAI] = None
if ENABLE_ONLINE_API:
    try:
        online_client = OpenAI(
            api_key=ONLINE_API_KEY,
            base_url=ONLINE_BASE_URL
        )
        logger.info("联网搜索 API 客户端已初始化。")
    except Exception as e:
        logger.error(f"初始化联网搜索 API 客户端失败: {e}", exc_info=True)
        ENABLE_ONLINE_API = False # 初始化失败则禁用该功能
        logger.warning("由于初始化失败，联网搜索功能已被禁用。")

# 初始化辅助模型客户端 (如果启用)
assistant_client: Optional[OpenAI] = None
if ENABLE_ASSISTANT_MODEL:
    try:
        assistant_client = OpenAI(
            api_key=ASSISTANT_API_KEY,
            base_url=ASSISTANT_BASE_URL
        )
        logger.info("辅助模型 API 客户端已初始化。")
    except Exception as e:
        logger.error(f"初始化辅助模型 API 客户端失败: {e}", exc_info=True)
        ENABLE_ASSISTANT_MODEL = False # 初始化失败则禁用该功能
        logger.warning("由于初始化失败，辅助模型功能已被禁用。")

# 时间工具已迁至 wechatbot/time_util.py
from wechatbot.time_util import parse_time, is_quiet_time

# 网页正文抓取已迁至 wechatbot/web_fetch.py
from wechatbot.web_fetch import fetch_and_extract_text

# 聊天类型判断已迁至 wechatbot/chat_type.py
# （原先的 group_chat_cache / group_cache_lock 也随函数一起搬走，本文件不再保留副本）
from wechatbot.chat_type import get_chat_type_info, update_group_chat_cache, is_user_group_chat

# ── 主动消息的 AI 自行判定（新增）──────────────────────────────────────
# 模型判定“此刻不该开口”时回复的哨兵标记；必须与 config.py 的 AUTO_MESSAGE 中写法一致
AUTO_MESSAGE_SKIP_TOKEN = '[不发送]'

def _split_auto_message_skip(reply):
    """
    识别模型关于“是否主动发消息”的判定结果。

    参数:
        reply (str): 主模型针对主动消息触发器生成的回复。

    返回:
        (should_send, content)
        - 回复里没有以标记开头     -> (True,  原始回复)              # 兼容旧行为
        - 回复以标记开头           -> (False, 去掉标记后的剩余内容)  # 判定此刻不发送

    说明:
        只认“以标记开头”，避免角色正常聊天里写到“不发送”三个字被误判成不发送。
    """
    if not reply:
        return False, ''
    text = reply.strip()
    if text.startswith(AUTO_MESSAGE_SKIP_TOKEN):
        return False, text[len(AUTO_MESSAGE_SKIP_TOKEN):].strip()
    return True, text

def check_user_timeouts():
    """
    检查用户是否超时未活动，并将主动消息加入队列以触发联网检查流程。
    线程持续运行，根据动态配置决定是否执行主动消息逻辑。
    """
    global last_received_message_timestamp # 引用全局变量
    
    while True:
        try:
            # 动态检查配置，如果关闭则跳过但不退出线程
            if not get_dynamic_config('ENABLE_AUTO_MESSAGE', ENABLE_AUTO_MESSAGE):
                time.sleep(5)  # 配置关闭时短暂休眠，以便快速响应配置变更
                continue
                
            current_epoch_time = time.time()

            for user in user_names:
                last_active = user_timers.get(user)
                wait_time = user_wait_times.get(user)

                if isinstance(last_active, (int, float)) and isinstance(wait_time, (int, float)):
                    if current_epoch_time - last_active >= wait_time and not is_quiet_time():
                        # 检查是否启用了忽略群聊主动消息的配置
                        if IGNORE_GROUP_CHAT_FOR_AUTO_MESSAGE and is_user_group_chat(user):
                            logger.info(f"用户 {user} 是群聊且配置为忽略群聊主动消息，跳过发送主动消息")
                            # 重置计时器以避免频繁检查
                            reset_user_timer(user)
                            continue
                        
                        # 构造主动消息（模拟用户消息格式）
                        formatted_now = datetime.now().strftime("%Y-%m-%d %A %H:%M:%S")
                        auto_content = f"触发主动发消息：[{formatted_now}] {AUTO_MESSAGE}"
                        logger.info(f"为用户 {user} 生成主动消息并加入队列: {auto_content}")

                        # 将主动消息加入队列（模拟用户消息）
                        enqueue_user_message(user, auto_content, sender_name=user)

                        # 更新全局的最后消息活动时间戳，因为机器人主动发消息也算一种活动
                        last_received_message_timestamp = time.time()

                        # 重置计时器（不触发 on_user_message）
                        reset_user_timer(user)
                        
            time.sleep(10)  # 正常工作时的检查间隔
            
        except Exception as e:
            logger.error(f"主动消息检查线程异常: {e}", exc_info=True)
            time.sleep(10)  # 异常时也要休眠避免忙等

def reset_user_timer(user):
    user_timers[user] = time.time()
    user_wait_times[user] = get_random_wait_time()

# 主动消息随机等待时长已迁至 wechatbot/reminders.py

# 当接收到用户的新消息时，调用此函数
def on_user_message(user):
    if user not in user_names:
        user_names.append(user)
    reset_user_timer(user)

# Prompt 组装已迁至 wechatbot/conversation.py
             
# 加载聊天上下文
def load_chat_contexts():
    """从文件加载聊天上下文。"""
    global chat_contexts # 声明我们要修改全局变量
    try:
        if os.path.exists(CHAT_CONTEXTS_FILE):
            with open(CHAT_CONTEXTS_FILE, 'r', encoding='utf-8') as f:
                loaded_contexts = json.load(f)
                if isinstance(loaded_contexts, dict):
                    chat_contexts = loaded_contexts
                    logger.info(f"成功从 {CHAT_CONTEXTS_FILE} 加载 {len(chat_contexts)} 个用户的聊天上下文。")
                else:
                    logger.warning(f"{CHAT_CONTEXTS_FILE} 文件内容格式不正确（非字典），将使用空上下文。")
                    chat_contexts = {} # 重置为空
        else:
            logger.info(f"{CHAT_CONTEXTS_FILE} 未找到，将使用空聊天上下文启动。")
            chat_contexts = {} # 初始化为空
    except json.JSONDecodeError:
        logger.error(f"解析 {CHAT_CONTEXTS_FILE} 失败，文件可能已损坏。将使用空上下文。")
        # 可以考虑在这里备份损坏的文件
        # shutil.copy(CHAT_CONTEXTS_FILE, CHAT_CONTEXTS_FILE + ".corrupted")
        chat_contexts = {} # 重置为空
    except Exception as e:
        logger.error(f"加载聊天上下文失败: {e}", exc_info=True)
        chat_contexts = {} # 出现其他错误也重置为空，保证程序能启动

# 对话上下文合并已迁至 wechatbot/conversation.py（本行由重构脚本插入）
from wechatbot.conversation import merge_context, get_user_prompt

# 保存聊天上下文
def save_chat_contexts():
    """将当前聊天上下文保存到文件。"""
    global chat_contexts
    temp_file_path = CHAT_CONTEXTS_FILE + ".tmp"
    try:
        # 创建要保存的上下文副本，以防在写入时被其他线程修改
        # 如果在 queue_lock 保护下调用，则直接使用全局 chat_contexts 即可
        contexts_to_save = dict(chat_contexts) # 创建浅拷贝
        # --- 新增：保存前合并每个用户的上下文 ---
        for user in contexts_to_save:
            contexts_to_save[user] = merge_context(contexts_to_save[user])
        # --- END ---
        with open(temp_file_path, 'w', encoding='utf-8') as f:
            json.dump(contexts_to_save, f, ensure_ascii=False, indent=4)
        shutil.move(temp_file_path, CHAT_CONTEXTS_FILE) # 原子替换
        logger.debug(f"聊天上下文已成功保存到 {CHAT_CONTEXTS_FILE}")
    except Exception as e:
        logger.error(f"保存聊天上下文到 {CHAT_CONTEXTS_FILE} 失败: {e}", exc_info=True)
        if os.path.exists(temp_file_path):
            try:
                os.remove(temp_file_path) # 清理临时文件
            except OSError:
                pass # 忽略清理错误

def get_deepseek_response(message, user_id, store_context=True, is_summary=False):
    """
    从 DeepSeek API 获取响应，确保正确的上下文处理，并持久化上下文。

    参数:
        message (str): 用户的消息或系统提示词（用于工具调用）。
        user_id (str): 用户或系统组件的标识符。
        store_context (bool): 是否将此交互存储到聊天上下文中。
                              对于工具调用（如解析或总结），设置为 False。
    """
    try:
        # 每次调用都重新加载聊天上下文，以应对文件被外部修改的情况
        load_chat_contexts()
        
        logger.info(f"调用 Chat API - ID: {user_id}, 是否存储上下文: {store_context}, 消息: {message[:100]}...") # 日志记录消息片段

        messages_to_send = []
        context_limit = MAX_GROUPS * 2  # 最大消息总数（不包括系统消息）

        if store_context:
            # --- 处理需要上下文的常规聊天消息 ---
            # 1. 获取该用户的系统提示词
            try:
                user_prompt = get_user_prompt(user_id)
                messages_to_send.append({"role": "system", "content": user_prompt})
            except FileNotFoundError as e:
                logger.error(f"用户 {user_id} 的提示文件错误: {e}，使用默认提示。")
                messages_to_send.append({"role": "system", "content": "你是一个乐于助人的助手。"})

            # 2. 管理并检索聊天历史记录
            with queue_lock: # 确保对 chat_contexts 的访问是线程安全的
                if user_id not in chat_contexts:
                    chat_contexts[user_id] = []

                # 在添加当前消息之前获取现有历史记录
                history = list(chat_contexts.get(user_id, []))  # 获取副本

                # 如果历史记录超过限制，则进行裁剪
                if len(history) > context_limit:
                    history = history[-context_limit:]  # 保留最近的消息

                # 将历史消息添加到 API 请求列表中
                messages_to_send.extend(history)

                # 3. 将当前用户消息添加到 API 请求列表中
                messages_to_send.append({"role": "user", "content": message})

                # 4. 在准备 API 调用后更新持久上下文
                # 将用户消息添加到持久存储中
                chat_contexts[user_id].append({"role": "user", "content": message})
                # 如果需要，裁剪持久存储（在助手回复后会再次裁剪）
                if len(chat_contexts[user_id]) > context_limit + 1:  # +1 因为刚刚添加了用户消息
                    chat_contexts[user_id] = chat_contexts[user_id][-(context_limit + 1):]
                
                # 保存上下文到文件
                save_chat_contexts() # 在用户消息添加后保存一次

        else:
            # --- 处理工具调用（如提醒解析、总结） ---
            messages_to_send.append({"role": "user", "content": message})
            logger.info(f"工具调用 (store_context=False)，ID: {user_id}。仅发送提供的消息。")

        # --- 调用 API ---
        reply = call_chat_api_with_retry(messages_to_send, user_id, is_summary=is_summary)

        # --- 如果需要，存储助手回复到上下文中 ---
        if store_context:
            with queue_lock: # 再次获取锁来更新和保存
                if user_id not in chat_contexts:
                   chat_contexts[user_id] = []  # 安全初始化 (理论上此时应已存在)

                chat_contexts[user_id].append({"role": "assistant", "content": reply})

                if len(chat_contexts[user_id]) > context_limit:
                    chat_contexts[user_id] = chat_contexts[user_id][-context_limit:]
                
                # 保存上下文到文件
                save_chat_contexts() # 在助手回复添加后再次保存
        
        return reply

    except Exception as e:
        logger.error(f"Chat 调用失败 (ID: {user_id}): {str(e)}", exc_info=True)
        return "抱歉，我现在有点忙，稍后再聊吧。"


# 思考标签清理已迁至 wechatbot/ai_client.py（本行由重构脚本插入）
from wechatbot.ai_client import strip_before_thought_tags
from wechatbot.llm_compat import create_completion_compat

def call_chat_api_with_retry(messages_to_send, user_id, max_retries=2, is_summary=False):
    """
    调用 Chat API 并在第一次失败或返回空结果时重试。

    参数:
        messages_to_send (list): 要发送给 API 的消息列表。
        user_id (str): 用户或系统组件的标识符。
        max_retries (int): 最大重试次数。

    返回:
        str: API 返回的文本回复。
    """
    if _is_base_url_untrusted(DEEPSEEK_BASE_URL):
        logger.error("抱歉，您所使用的API服务商不受信任，请联系网站管理员")
        raise RuntimeError("抱歉，您所使用的API服务商不受信任，请联系网站管理员")

    attempt = 0
    while attempt <= max_retries:
        try:
            logger.debug(f"发送给 API 的消息 (ID: {user_id}): {messages_to_send}")

            response = create_completion_compat(
                client.chat.completions.create,
                logger=logger,
                model=MODEL,
                messages=messages_to_send,
                temperature=TEMPERATURE,
                max_tokens=MAX_TOKEN,
                stream=False
            )

            if response.choices:
                # 检查API是否返回了空的消息内容
                message_content = response.choices[0].message.content
                if message_content is None:
                    logger.error(f"API返回了空的信息，可能是因为触发了安全检查机制，请修改Prompt并清空上下文再试 (ID: {user_id})")
                    logger.error(f"错误请求消息体模型: {MODEL}")
                    logger.error(json.dumps(messages_to_send, ensure_ascii=False, indent=2))
                    logger.error(f"完整响应对象: {response}")
                else:
                    content = message_content.strip()
                    if content and "[image]" not in content and content != "ext":
                        filtered_content = strip_before_thought_tags(content)
                        if filtered_content:
                            return filtered_content
            else:
                # 记录错误日志 - 无选择项
                logger.error(f"API返回了空的选择项 (ID: {user_id})")
                logger.error(f"错误请求消息体模型: {MODEL}")
                logger.error(json.dumps(messages_to_send, ensure_ascii=False, indent=2))
                logger.error(f"完整响应对象: {response}")

            # 如果到这里说明内容为空或过滤后为空
            if response.choices and response.choices[0].message.content is not None:
                logger.error(f"API返回了空的内容或内容被过滤 (ID: {user_id})")
            logger.error(f"错误请求消息体模型: {MODEL}")
            logger.error(json.dumps(messages_to_send, ensure_ascii=False, indent=2))

        except Exception as e:
            logger.error(f"错误请求消息体: {MODEL}")
            logger.error(json.dumps(messages_to_send, ensure_ascii=False, indent=2))
            error_info = str(e)
            logger.error(f"自动重试：第 {attempt + 1} 次调用 {MODEL}失败 (ID: {user_id}) 原因: {error_info}", exc_info=False)

            # 细化错误分类
            if "real name verification" in error_info:
                logger.error("\033[31m错误：API 服务商反馈请完成实名认证后再使用！\033[0m")
                break  # 终止循环，不再重试
            elif "rate limit" in error_info:
                logger.error("\033[31m错误：API 服务商反馈当前访问 API 服务频次达到上限，请稍后再试！\033[0m")
            elif "payment required" in error_info:
                logger.error("\033[31m错误：API 服务商反馈您正在使用付费模型，请先充值再使用或使用免费额度模型！\033[0m")
                break  # 终止循环，不再重试
            elif "user quota" in error_info or "is not enough" in error_info or "UnlimitedQuota" in error_info:
                logger.error("\033[31m错误：API 服务商反馈，你的余额不足，请先充值再使用! 如有余额，请检查令牌是否为无限额度。\033[0m")
                break  # 终止循环，不再重试
            elif "Api key is invalid" in error_info:
                logger.error("\033[31m错误：API 服务商反馈 API KEY 不可用，请检查配置选项！\033[0m")
            elif "service unavailable" in error_info:
                logger.error("\033[31m错误：API 服务商反馈服务器繁忙，请稍后再试！\033[0m")
            elif "sensitive words detected" in error_info or "sensitive" in error_info:
                logger.error("\033[31m错误：Prompt或消息中含有敏感词，无法生成回复，请联系API服务商！\033[0m")
                if ENABLE_SENSITIVE_CONTENT_CLEARING:
                    logger.warning(f"已开启敏感词自动清除上下文功能，开始清除用户 {user_id} 的聊天上下文和临时记忆")
                    clear_chat_context(user_id)
                    clear_memory_temp_files(user_id)  # 清除临时记忆文件
                break  # 终止循环，不再重试
            else:
                logger.error("\033[31m未知错误：" + error_info + "\033[0m")

        attempt += 1

    raise RuntimeError("抱歉，我现在有点忙，稍后再聊吧。")

def get_assistant_response(message, user_id, is_summary=False):
    """
    从辅助模型 API 获取响应，专用于判断型任务（表情、联网、提醒解析等）。
    不存储聊天上下文，仅用于辅助判断。

    参数:
        message (str): 要发送给辅助模型的消息。
        user_id (str): 用户或系统组件的标识符。

    返回:
        str: 辅助模型返回的文本回复。
    """
    if not assistant_client:
        logger.warning(f"辅助模型客户端未初始化，回退使用主模型。用户ID: {user_id}")
        # 回退到主模型
        return get_deepseek_response(message, user_id, store_context=False, is_summary=is_summary)
    
    try:
        logger.info(f"调用辅助模型 API - ID: {user_id}, 消息: {message[:100]}...")
        
        messages_to_send = [{"role": "user", "content": message}]
        
        # 调用辅助模型 API
        reply = call_assistant_api_with_retry(messages_to_send, user_id, is_summary=is_summary)
        
        return reply

    except Exception as e:
        logger.error(f"辅助模型调用失败 (ID: {user_id}): {str(e)}", exc_info=True)
        logger.warning(f"辅助模型调用失败，回退使用主模型。用户ID: {user_id}")
        # 回退到主模型
        return get_deepseek_response(message, user_id, store_context=False, is_summary=is_summary)

def call_assistant_api_with_retry(messages_to_send, user_id, max_retries=2, is_summary=False):
    """
    调用辅助模型 API 并在第一次失败或返回空结果时重试。

    参数:
        messages_to_send (list): 要发送给辅助模型的消息列表。
        user_id (str): 用户或系统组件的标识符。
        max_retries (int): 最大重试次数。

    返回:
        str: 辅助模型返回的文本回复。
    """
    attempt = 0
    while attempt <= max_retries:
        try:
            logger.debug(f"发送给辅助模型 API 的消息 (ID: {user_id}): {messages_to_send}")

            response = create_completion_compat(
                assistant_client.chat.completions.create,
                logger=logger,
                model=ASSISTANT_MODEL,
                messages=messages_to_send,
                temperature=ASSISTANT_TEMPERATURE,
                max_tokens=ASSISTANT_MAX_TOKEN,
                stream=False
            )

            if response.choices:
                # 检查辅助模型API是否返回了空的消息内容
                message_content = response.choices[0].message.content
                if message_content is None:
                    logger.error(f"辅助模型API返回了空的信息，可能是因为触发了安全检查机制，请修改Prompt并清空上下文再试 (ID: {user_id})")
                    logger.error(f"辅助模型错误请求消息体: {ASSISTANT_MODEL}")
                    logger.error(json.dumps(messages_to_send, ensure_ascii=False, indent=2))
                    logger.error(f"完整响应对象: {response}")
                else:
                    content = message_content.strip()
                    if content and "[image]" not in content:
                        filtered_content = strip_before_thought_tags(content)
                        if filtered_content:
                            return filtered_content
            else:
                # 记录错误日志 - 无选择项
                logger.error(f"辅助模型API返回了空的选择项 (ID: {user_id})")
                logger.error(f"辅助模型错误请求消息体: {ASSISTANT_MODEL}")
                logger.error(json.dumps(messages_to_send, ensure_ascii=False, indent=2))
                logger.error(f"完整响应对象: {response}")

            # 如果到这里说明内容为空或过滤后为空
            if response.choices and response.choices[0].message.content is not None:
                logger.error(f"辅助模型API返回了空的内容或内容被过滤 (ID: {user_id})")
            logger.error(f"辅助模型错误请求消息体: {ASSISTANT_MODEL}")
            logger.error(json.dumps(messages_to_send, ensure_ascii=False, indent=2))

        except Exception as e:
            logger.error("辅助模型错误请求消息体:")
            logger.error(f"{ASSISTANT_MODEL}")
            logger.error(json.dumps(messages_to_send, ensure_ascii=False, indent=2))
            error_info = str(e)
            logger.error(f"辅助模型自动重试：第 {attempt + 1} 次调用失败 (ID: {user_id}) 原因: {error_info}", exc_info=False)

            # 细化错误分类
            if "real name verification" in error_info:
                logger.error("\033[31m错误：API 服务商反馈请完成实名认证后再使用！\033[0m")
                break  # 终止循环，不再重试
            elif "rate limit" in error_info:
                logger.error("\033[31m错误：API 服务商反馈当前访问 API 服务频次达到上限，请稍后再试！\033[0m")
            elif "payment required" in error_info:
                logger.error("\033[31m错误：API 服务商反馈您正在使用付费模型，请先充值再使用或使用免费额度模型！\033[0m")
                break  # 终止循环，不再重试
            elif "user quota" in error_info or "is not enough" in error_info or "UnlimitedQuota" in error_info:
                logger.error("\033[31m错误：API 服务商反馈，你的余额不足，请先充值再使用! 如有余额，请检查令牌是否为无限额度。\033[0m")
                break  # 终止循环，不再重试
            elif "Api key is invalid" in error_info:
                logger.error("\033[31m错误：API 服务商反馈 API KEY 不可用，请检查配置选项！\033[0m")
            elif "service unavailable" in error_info:
                logger.error("\033[31m错误：API 服务商反馈服务器繁忙，请稍后再试！\033[0m")
            elif "sensitive words detected" in error_info or "sensitive" in error_info:
                logger.error("\033[31m错误：提示词中含有敏感词，无法生成回复，请联系API服务商！\033[0m")
                if ENABLE_SENSITIVE_CONTENT_CLEARING:
                    logger.warning(f"已开启敏感词自动清除上下文功能，开始清除用户 {user_id} 的聊天上下文和临时记忆")
                    clear_chat_context(user_id)
                    clear_memory_temp_files(user_id)  # 清除临时记忆文件
                break  # 终止循环，不再重试
            else:
                logger.error("\033[31m未知错误：" + error_info + "\033[0m")

        attempt += 1

    raise RuntimeError("抱歉，辅助模型现在有点忙，稍后再试吧。")

# --- 文档阅读：注入摘要器与图片识别器 ---
# 超长文档（超过 DOCUMENT_INLINE_MAX_CHARS）会调用辅助模型压缩成摘要，
# 避免把整份长文档塞进主模型上下文。注入放在辅助模型函数定义之后，
# 保证 lambda 被调用时函数已存在。
def _document_summarizer(filename, content):
    """把文档内容交给辅助模型生成摘要；失败返回 None（文档模块会自动退回骨架视图）。"""
    if not ENABLE_ASSISTANT_MODEL:
        logger.info("辅助模型未启用，跳过文档摘要生成。")
        return None
    try:
        messages = [{"role": "user", "content": doc_reader.build_summary_prompt(filename, content)}]
        result = call_assistant_api_with_retry(messages, user_id="__document__", is_summary=True)
        if result:
            logger.info(f"文档摘要生成成功: {filename} ({len(result)} 字)")
        return result
    except Exception as e:
        logger.warning(f"文档摘要生成失败（将退回骨架视图）: {e}")
        return None


doc_reader.register_summarizer(_document_summarizer)
doc_reader.register_image_recognizer(
    lambda image_path: recognize_image_with_moonshot(image_path, is_emoji=False)
)

# 窗口保活已迁至 wechatbot/keepalive.py（本行由重构脚本插入）
from wechatbot.keepalive import keep_alive

# 入站消息顺序保护：同一聊天窗口内串行处理。
# wxautox 的回调跑在 4 线程的线程池里，图片/文件还在下载处理时，后面的文字会被
# 另一个线程抢先处理并入队，导致 AI 看到的顺序与用户实际发送的顺序相反。
from wechatbot.inbound_order import chat_lane, message_needs_heavy_processing

def message_listener(msg, chat):
    """wxautox 监听回调入口。

    默认行为（ENABLE_EXPERIMENTAL_INBOUND_QUEUE=False）：恢复原版并发处理逻辑，
    每个回调直接进入 _process_inbound_message，不经过入站排队。

    实验功能（ENABLE_EXPERIMENTAL_INBOUND_QUEUE=True）：同一聊天窗口内按到达顺序
    串行处理，慢消息处理期间同聊天的后续消息等待，并使用到达时刻作为时间戳。
    """
    if not get_dynamic_config('ENABLE_EXPERIMENTAL_INBOUND_QUEUE', False):
        # 原版行为：不排队，回调线程直接处理；arrived_at 为 None 时沿用原版完成时刻时间戳
        _process_inbound_message(msg, chat)
        return

    # ---- 以下为可选的实验功能：入站消息排队 ----
    arrived_at = datetime.now()

    # 机器人自己发出的消息（attr='self'）只被记录后直接返回，不参与排队：
    # 否则在命令类消息占用通道时，它会白等一轮。
    if getattr(msg, "attr", None) == "self":
        _process_inbound_message(msg, chat, arrived_at)
        return

    chat_key = getattr(chat, "who", None)
    is_heavy = message_needs_heavy_processing(msg)
    with chat_lane(chat_key) as lane:
        if lane.elapsed_wait >= 0.5:
            logger.info(
                f"[入站顺序] 聊天 {chat_key!r} 的 {getattr(msg, 'type', '?')} 消息"
                f"等待前序消息 {lane.elapsed_wait:.1f}s 后才开始处理"
            )
        started = time.monotonic()
        _process_inbound_message(msg, chat, arrived_at)
        if is_heavy:
            logger.info(
                f"[入站顺序] {getattr(msg, 'type', '?')} 消息处理完成，"
                f"耗时 {time.monotonic() - started:.1f}s"
            )


def _process_inbound_message(msg, chat, arrived_at=None):
    """消息处理的原有实现（默认直接调用；开启实验入站排队时在排队通道内调用）。"""
    global can_send_messages
    who = chat.who 
    msgtype = msg.type
    original_content = msg.content
    sender = msg.sender
    msgattr = msg.attr
    logger.info(f'收到来自聊天窗口 "{who}" 中用户 "{sender}" 的原始消息 (类型: {msgtype}, 属性: {msgattr}): {original_content[:100]}')
    # 诊断日志：记录每条入站消息的类型。排查「文件/图片消息是否真的进来」时
    # 把 config.py 的 LOG_LEVEL 调到 DEBUG 即可看到；正常工作时不产生噪声。
    # 注意：必须放在 original_content / sender / msgattr 赋值之后，
    #       否则会 UnboundLocalError（曾因此在 L851 抛异常导致回调中断、机器人不回复）。
    logger.debug(f"[入站消息] who={who!r} sender={sender!r} type={msgtype!r} "
                 f"attr={msgattr!r} content={str(original_content)[:80]!r}")

    if msgattr == 'tickle':
        if "我拍了拍" in original_content:
            logger.info("检测到自己触发的拍一拍，已忽略。")
            return
        else:
            original_content = f"[收到拍一拍消息]：{original_content}"
    elif msgattr == 'self':
        # 保存机器人自己发送的消息，用于拍一拍自己功能
        global bot_last_sent_msg
        bot_last_sent_msg[who] = msg
        logger.debug(f"已保存机器人发送给 {who} 的最后消息对象")
        return  # 不处理机器人自己的消息
    elif msgattr != 'friend':
        logger.info(f"非好友消息，已忽略。")
        return

    if msgtype == 'voice':
        voicetext = msg.to_text()
        original_content = (f"[语音消息]: {voicetext}")
    
    if msgtype == 'link':
        cardurl = msg.get_url()
        original_content = (f"[卡片链接]: {cardurl}")

    if msgtype == 'quote':
        # 引用消息处理
        quoted_msg = msg.quote_content
        if quoted_msg:
            original_content = f"[引用<{quoted_msg}>消息]: {msg.content}"
        else:
            original_content = msg.content
    
    if msgtype == 'merge':
        logger.info(f"收到合并转发消息，开始处理")
        mergecontent = msg.get_messages()
        logger.info(f"收到合并转发消息，处理完成")
        # mergecontent 是一个列表，每个元素是 [发送者, 内容, 时间]
        # 转换为多行文本，每行格式: [时间] 发送者: 内容
        if isinstance(mergecontent, list):
            merged_text_lines = []
            for item in mergecontent:
                if isinstance(item, list) and len(item) == 3:
                    sender, content, timestamp = item
                    # 修改这里的判断逻辑，正确处理WindowsPath对象
                    # 检查是否为WindowsPath对象
                    if hasattr(content, 'suffix') and str(content.suffix).lower() in ('.png', '.jpg', '.jpeg', '.gif', '.bmp'):
                        # 是WindowsPath对象且是图片
                        if ENABLE_IMAGE_RECOGNITION:
                            try:
                                logger.info(f"开始识别图片: {str(content)}")
                                # 将WindowsPath对象转换为字符串
                                image_path = str(content)
                                # 保存当前状态
                                original_can_send_messages = can_send_messages.is_set()
                                # 处理图片
                                content = recognize_image_with_moonshot(image_path, is_emoji=False)
                                if content:
                                    logger.info(f"图片识别成功: {content}")
                                    content = f"[图片识别结果]: {content}"
                                else:
                                    content = "[图片识别结果]: 无法识别图片内容"
                                # 确保状态恢复
                                if original_can_send_messages:
                                    can_send_messages.set()
                                else:
                                    can_send_messages.clear()
                            except Exception as e:
                                content = "[图片识别失败]"
                                logger.error(f"图片识别失败: {e}")
                                # 确保状态恢复
                                can_send_messages.set()
                        else:
                            content = "[图片]"
                    # 处理字符串路径的判断 (兼容性保留)
                    elif isinstance(content, str) and content.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.bmp')):
                        if ENABLE_IMAGE_RECOGNITION:
                            try:
                                logger.info(f"开始识别图片: {content}")
                                # 保存当前状态
                                original_can_send_messages = can_send_messages.is_set()
                                # 处理图片
                                image_content = recognize_image_with_moonshot(content, is_emoji=False)
                                if image_content:
                                    logger.info(f"图片识别成功: {image_content}")
                                    content = f"[图片识别结果]: {image_content}"
                                else:
                                    content = "[图片识别结果]: 无法识别图片内容"
                                # 确保状态恢复
                                if original_can_send_messages:
                                    can_send_messages.set()
                                else:
                                    can_send_messages.clear()
                            except Exception as e:
                                content = "[图片识别失败]"
                                logger.error(f"图片识别失败: {e}")
                                # 确保状态恢复
                                can_send_messages.set()
                        else:
                            content = "[图片]"
                    merged_text_lines.append(f"[{timestamp}] {sender}: {content}")
                else:
                    merged_text_lines.append(str(item))
            merged_text = "\n".join(merged_text_lines)
            original_content = f"[合并转发消息]:\n{merged_text}"
        else:
            original_content = f"[合并转发消息]: {mergecontent}"
    
    # 在处理完所有消息类型后检查内容是否为空
    if not original_content:
        logger.info("消息内容为空，已忽略。")
        return
        
    should_process_this_message = False
    content_for_handler = original_content 

    is_group_chat = is_user_group_chat(who)

    if not is_group_chat: 
        if who in user_names:
            should_process_this_message = True
            logger.info(f"收到来自监听列表用户 {who} 的个人私聊消息，准备处理。")
        else:
            logger.info(f"收到来自用户 {sender} (聊天窗口 {who}) 的个人私聊消息，但用户 {who} 不在监听列表或发送者与聊天窗口不符，已忽略。")
    else: 
        processed_group_content = original_content 
        at_triggered = False
        keyword_triggered = False

        if not ACCEPT_ALL_GROUP_CHAT_MESSAGES and ENABLE_GROUP_AT_REPLY and ROBOT_WX_NAME:
            temp_content_after_at_check = processed_group_content
            
            unicode_at_pattern = f'@{re.escape(ROBOT_WX_NAME)}\u2005'
            space_at_pattern = f'@{re.escape(ROBOT_WX_NAME)} '
            exact_at_string = f'@{re.escape(ROBOT_WX_NAME)}'
            
            if re.search(unicode_at_pattern, processed_group_content):
                at_triggered = True
                temp_content_after_at_check = re.sub(unicode_at_pattern, '', processed_group_content, 1).strip()
            elif re.search(space_at_pattern, processed_group_content):
                at_triggered = True
                temp_content_after_at_check = re.sub(space_at_pattern, '', processed_group_content, 1).strip()
            elif processed_group_content.strip() == exact_at_string:
                at_triggered = True
                temp_content_after_at_check = ''
                
            if at_triggered:
                logger.info(f"群聊 '{who}' 中检测到 @机器人。")
                processed_group_content = temp_content_after_at_check

        if ENABLE_GROUP_KEYWORD_REPLY:
            if any(keyword in processed_group_content for keyword in GROUP_KEYWORD_LIST):
                keyword_triggered = True
                logger.info(f"群聊 '{who}' 中检测到关键词。")
        
        # 文件消息特殊处理：文件消息的 content 只是文件名，天然不含 @ 或关键词，
        # 按原逻辑必然被过滤丢弃 —— 用户明明发了文件，机器人却收不到。
        # 因此让 file 类型直接通过基本触发条件（只影响文件消息，其他消息行为不变）。
        is_file_message = (msgtype == 'file')
        if is_file_message and not (ACCEPT_ALL_GROUP_CHAT_MESSAGES or at_triggered or keyword_triggered):
            logger.info(f"群聊 '{who}' 收到文件消息（无 @/关键词），按文件优先规则直接处理。")

        basic_trigger_met = (ACCEPT_ALL_GROUP_CHAT_MESSAGES or at_triggered
                             or keyword_triggered or is_file_message)

        if basic_trigger_met:
            if not ACCEPT_ALL_GROUP_CHAT_MESSAGES:
                if at_triggered and keyword_triggered:
                    logger.info(f"群聊 '{who}' 消息因 @机器人 和关键词触发基本处理条件。")
                elif at_triggered:
                    logger.info(f"群聊 '{who}' 消息因 @机器人 触发基本处理条件。")
                elif keyword_triggered:
                    logger.info(f"群聊 '{who}' 消息因关键词触发基本处理条件。")
            else:
                logger.info(f"群聊 '{who}' 消息符合全局接收条件，触发基本处理条件。")

            if is_file_message:
                # 文件消息已明确由用户发给机器人，不应再被回复概率拦下
                should_process_this_message = True
                logger.info(f"群聊 '{who}' 的文件消息按文件优先规则处理（跳过回复概率）。")
            elif keyword_triggered and GROUP_KEYWORD_REPLY_IGNORE_PROBABILITY:
                should_process_this_message = True
                logger.info(f"群聊 '{who}' 消息因触发关键词且配置为忽略回复概率，将进行处理。")
            elif random.randint(1, 100) <= GROUP_CHAT_RESPONSE_PROBABILITY:
                should_process_this_message = True
                logger.info(f"群聊 '{who}' 消息满足基本触发条件并通过总回复概率 {GROUP_CHAT_RESPONSE_PROBABILITY}%，将进行处理。")
            else:
                should_process_this_message = False
                logger.info(f"群聊 '{who}' 消息满足基本触发条件，但未通过总回复概率 {GROUP_CHAT_RESPONSE_PROBABILITY}%，将忽略。")
        else:
            should_process_this_message = False
            logger.info(f"群聊 '{who}' 消息 (发送者: {sender}) 未满足任何基本触发条件（全局、@、关键词），将忽略。")
        
        if should_process_this_message:
            if not msgtype == 'image':
                content_for_handler = f"[群聊消息-来自群'{who}'-发送者:{sender}]:{processed_group_content}"
            else:
                content_for_handler = processed_group_content
            
            if not content_for_handler and at_triggered and not keyword_triggered: 
                logger.info(f"群聊 '{who}' 中单独 @机器人，处理后内容为空，仍将传递给后续处理器。")
    
    if should_process_this_message:
        msg.content = content_for_handler 
        logger.info(f'最终准备处理消息 from chat "{who}" by sender "{sender}": {msg.content[:100]}')
        
        # 保存用户最后发送的消息对象，用于拍一拍功能
        global user_last_msg
        if not is_user_group_chat(who):  # 只在个人聊天中保存用户消息
            user_last_msg[who] = msg
            logger.debug(f"已保存用户 {who} 的最后消息对象")
        
        if msgtype == 'emotion':
            is_animation_emoji_in_original = True
        else:
            is_animation_emoji_in_original = False
        if is_animation_emoji_in_original and ENABLE_EMOJI_RECOGNITION:
            handle_emoji_message(msg, who, arrived_at=arrived_at)
        else:
            handle_wxauto_message(msg, who, arrived_at=arrived_at)


# 图片/表情识别已迁至 wechatbot/vision.py
from wechatbot.vision import recognize_image_with_moonshot

def handle_emoji_message(msg, who, arrived_at=None):
    """
    处理动画表情消息。

    说明：wxautox 的 emotion 类型消息需要先截图再交给识图模型，这套逻辑已经完整实现于
    handle_wxauto_message 的 `elif msg.type in ('emotion')` 分支（截图重试、识别、
    失败时清理临时文件、识别结果作为 processed_content 入队）。

    因此这里不再复制一份实现，而是直接转交 handle_wxauto_message，避免两处逻辑漂移；
    仅在它意外缺失时才独立兜底记录日志。

    arrived_at: 消息到达时刻（由 message_listener 传入），用于给入队消息打时间戳。
    """
    if callable(globals().get('handle_wxauto_message')):
        logger.debug(f"动画表情消息交由 handle_wxauto_message 处理 (来自: {who})")
        return handle_wxauto_message(msg, who, arrived_at=arrived_at)

    # 兜底：理论上不可达，仅用于防止表情消息被静默丢弃
    logger.error("handle_wxauto_message 不可用，动画表情消息无法处理，已忽略。")
    return None

# 已迁至 wechatbot/memory.py

# 指令解析已迁至 wechatbot/commands.py（本行由重构脚本插入）
from wechatbot.commands import _extract_command_from_text

# 配置项就地改写已迁至 wechatbot/config_access.py（本行由重构脚本插入）
from wechatbot.config_access import update_config_boolean as _update_config_boolean

def _schedule_restart(reason: str = "指令触发"):
    """延迟1.5秒执行重启，尽量保证提示消息已发送。"""
    def _do_restart():
        try:
            # 重启前清理与保存
            with queue_lock:
                save_chat_contexts()
            if get_dynamic_config('ENABLE_AUTO_MESSAGE', ENABLE_AUTO_MESSAGE):
                save_user_timers()
            if ENABLE_REMINDERS:
                with recurring_reminder_lock:
                    save_recurring_reminders()
            _handler = get_http_handler()
            if isinstance(_handler, AsyncHTTPHandler):
                try:
                    _handler.close()
                except Exception:
                    pass
            clean_up_temp_files()
            logger.info(f"正在执行重启 (原因: {reason}) ...")
            os.execv(sys.executable, ['python'] + sys.argv)
        except Exception as e:
            logger.error(f"执行重启失败: {e}", exc_info=True)
    threading.Timer(1.5, _do_restart).start()

def _handle_text_command_if_any(original_content: str, user_id: str) -> bool:
    """
    如检测到命令则执行并回复用户，返回 True 表示已处理并阻止后续流程。
    支持的命令：
    /重启 或 /re - 重启程序
    /关闭主动消息 或 /da - 关闭主动消息功能
    /开启主动消息 或 /ea - 开启主动消息功能
    /清除临时记忆 或 /cl - 清除当前聊天的临时上下文与记忆
    /允许语音通话 或 /ev - 允许使用语音通话提醒
    /禁止语音通话 或 /dv - 禁止使用语音通话提醒
    /总结 或 /ms - 立即进行一次临时记忆总结成记忆片段
    """
    try:
        # 动态检查文本命令开关
        if not get_dynamic_config('ENABLE_TEXT_COMMANDS', ENABLE_TEXT_COMMANDS):
            return False
        cmd = _extract_command_from_text(original_content)
        if not cmd:
            return False

        normalized = cmd.strip().replace('：', ':')
        reply_text = None

        if normalized == '/重启' or normalized == '/re':
            reply_text = '重启程序中，请稍后...'
            command_label = '[命令]/重启' if normalized == '/重启' else '[命令]/re'
            send_reply(user_id, user_id, user_id, command_label, reply_text, is_system_message=True)
            _schedule_restart('用户指令重启')
            return True

        if normalized == '/关闭主动消息' or normalized == '/da':
            ok = _update_config_boolean('ENABLE_AUTO_MESSAGE', False)
            reply_text = '已关闭主动消息功能。' if ok else '关闭失败，请稍后再试。'
            command_label = '[命令]/关闭主动消息' if normalized == '/关闭主动消息' else '[命令]/da'
            send_reply(user_id, user_id, user_id, command_label, reply_text, is_system_message=True)
            return True

        if normalized == '/开启主动消息' or normalized == '/ea':
            ok = _update_config_boolean('ENABLE_AUTO_MESSAGE', True)
            reply_text = '已开启主动消息功能。' if ok else '开启失败，请稍后再试。'
            command_label = '[命令]/开启主动消息' if normalized == '/开启主动消息' else '[命令]/ea'
            send_reply(user_id, user_id, user_id, command_label, reply_text, is_system_message=True)
            return True

        if normalized == '/清除临时记忆' or normalized == '/cl':
            try:
                clear_chat_context(user_id)
                clear_memory_temp_files(user_id)
                reply_text = '已清除当前聊天的临时上下文与临时记忆日志。'
            except Exception as e:
                logger.error(f"清除临时记忆失败: {e}")
                reply_text = '清除失败，请稍后再试。'
            command_label = '[命令]/清除临时记忆' if normalized == '/清除临时记忆' else '[命令]/cl'
            send_reply(user_id, user_id, user_id, command_label, reply_text, is_system_message=True)
            return True

        if normalized == '/允许语音通话' or normalized == '/ev':
            ok = _update_config_boolean('USE_VOICE_CALL_FOR_REMINDERS', True)
            reply_text = '已允许使用语音通话提醒。' if ok else '操作失败，请稍后再试。'
            command_label = '[命令]/允许语音通话' if normalized == '/允许语音通话' else '[命令]/ev'
            send_reply(user_id, user_id, user_id, command_label, reply_text, is_system_message=True)
            return True

        if normalized == '/禁止语音通话' or normalized == '/dv':
            ok = _update_config_boolean('USE_VOICE_CALL_FOR_REMINDERS', False)
            reply_text = '已禁止使用语音通话提醒。' if ok else '操作失败，请稍后再试。'
            command_label = '[命令]/禁止语音通话' if normalized == '/禁止语音通话' else '[命令]/dv'
            send_reply(user_id, user_id, user_id, command_label, reply_text, is_system_message=True)
            return True

        if normalized == '/总结' or normalized == '/ms':
            try:
                # 立即进行一次临时记忆总结，无论ENABLE_MEMORY是否启用
                reply_text = '正在进行记忆总结，请稍后...'
                command_label = '[命令]/总结' if normalized == '/总结' else '[命令]/ms'
                send_reply(user_id, user_id, user_id, command_label, reply_text, is_system_message=True)
                
                # 调用记忆总结功能，跳过记忆条目检查
                summarize_and_save(user_id, skip_check=True)
                
                # 发送完成消息
                success_text = '记忆总结已完成，记忆片段已保存。'
                send_reply(user_id, user_id, user_id, command_label, success_text, is_system_message=True)
                
            except Exception as e:
                logger.error(f"执行记忆总结失败: {e}")
                error_text = '记忆总结失败，请稍后再试。'
                send_reply(user_id, user_id, user_id, command_label, error_text, is_system_message=True)
            return True

        # 未匹配命令
        return False
    except Exception as e:
        logger.error(f"处理文本命令失败: {e}", exc_info=True)
        return False

def handle_wxauto_message(msg, who, arrived_at=None):
    """
    处理来自Wxauto的消息，包括可能的提醒、图片/表情、链接内容获取和常规聊天。

    arrived_at: 消息到达时刻（由 message_listener 传入）。用于给入队消息打时间戳——
                图片要下载+识图，处理完可能已过去十几秒，若用"处理完成时刻"，
                合并消息里的 [时间] 会和真实先后顺序矛盾。
    """
    global can_send_messages # 引用全局变量以控制发送状态
    global last_received_message_timestamp # 引用全局变量以更新活动时间
    try:
        last_received_message_timestamp = time.time()
        username = who
        # 获取原始消息内容
        original_content = getattr(msg, 'content', None) or getattr(msg, 'text', None)

        # 如果消息内容为空，则直接返回
        if not original_content:
            logger.warning("收到的消息没有内容。")
            return

        # 文本指令优先处理（如/重启、/清除临时记忆等）
        try:
            if _handle_text_command_if_any(original_content, username):
                return
        except Exception as e:
            logger.error(f"指令解析失败: {e}")

        # 重置该用户的自动消息计时器
        on_user_message(username)

        # --- 1. 提醒检查 (基于原始消息内容) ---
        reminder_keywords = ["每日","每天","提醒","提醒我", "定时", "分钟后", "小时后", "计时", "闹钟", "通知我", "叫我", "提醒一下", "倒计时", "稍后提醒", "稍后通知", "提醒时间", "设置提醒", "喊我"]
        if ENABLE_REMINDERS and any(keyword in original_content for keyword in reminder_keywords):
            logger.info(f"检测到可能的提醒请求，用户 {username}: {original_content}")
            # 尝试解析并设置提醒
            reminder_set = try_parse_and_set_reminder(original_content, username)
            # 如果成功设置了提醒，则处理完毕，直接返回
            if reminder_set:
                logger.info(f"成功为用户 {username} 设置提醒，消息处理结束。")
                return # 停止进一步处理此消息

        # --- 2. 图片/表情处理 (基于原始消息内容) ---
        img_path = None         # 图片路径
        is_emoji = False        # 是否为表情包
        # processed_content 初始化为原始消息，后续步骤可能修改它
        processed_content = original_content

        # 检查是否为图片文件路径
        if msg.type in ('image'):
            if ENABLE_IMAGE_RECOGNITION:
                # 三次重试机制下载图片
                img_path = None
                for attempt in range(3):
                    try:
                        img_path = msg.download()
                        if img_path and os.path.exists(str(img_path)):
                            logger.info(f"图片下载成功 (第{attempt + 1}次尝试): {img_path}")
                            break
                        else:
                            logger.warning(f"图片下载返回空路径 (第{attempt + 1}次尝试)")
                    except AttributeError as attr_err:
                        logger.warning(f"控件属性错误 (第{attempt + 1}次): {attr_err}")
                    except Exception as e:
                        logger.warning(f"图片下载异常 (第{attempt + 1}次): {e}")
                    
                    if attempt < 2:
                        time.sleep(1.5)  # 增加等待时间到1.5秒
                
                if img_path:
                    is_emoji = False
                    processed_content = None # 标记为None，稍后会被识别结果替换
                    logger.info(f"检测到图片消息，准备识别: {img_path}")
                else:
                    logger.error("图片下载失败，已重试3次")
                    logger.error("\033[31m⚠️ 图片识别功能异常，请查看解决方案：https://s.apifox.cn/b2f07354-bce7-4959-a803-97ed82c508ff/7649190m0\033[0m")
            else:
                logger.info("检测到图片消息，但图片识别功能已禁用。")

        # 检查是否为动画表情
        elif msg.type in ('emotion'):
            if ENABLE_EMOJI_RECOGNITION:
                # 三次重试机制截图表情
                img_path = None
                for attempt in range(3):
                    try:
                        img_path = msg.capture() # 截图
                        if img_path:
                            logger.info(f"表情截图成功 (第{attempt + 1}次尝试): {img_path}")
                            break
                        else:
                            logger.warning(f"表情截图失败 (第{attempt + 1}次尝试)")
                    except Exception as e:
                        logger.warning(f"表情截图异常 (第{attempt + 1}次尝试): {e}")
                    
                    if attempt < 2:  # 不是最后一次尝试
                        time.sleep(0.5)  # 等待0.5秒后重试
                
                if img_path:
                    is_emoji = True
                    processed_content = None # 标记为None，稍后会被识别结果替换
                    logger.info("检测到动画表情，准备截图识别...")
                else:
                    logger.error("表情截图失败，已重试3次")
            else:
                clean_up_temp_files() # 清理可能的临时文件
                logger.info("检测到动画表情，但表情识别功能已禁用。")

        # 如果需要进行图片/表情识别
        if img_path:
            logger.info(f"开始识别图片/表情 - 用户 {username}: {img_path}")
            # 调用识别函数
            recognized_text = recognize_image_with_moonshot(img_path, is_emoji=is_emoji)
            # 使用识别结果或回退占位符更新 processed_content
            processed_content = recognized_text if recognized_text else ("[图片]" if not is_emoji else "[动画表情]")
            clean_up_temp_files() # 清理临时截图文件
            can_send_messages.set() # 确保识别后可以发送消息
            logger.info(f"图片/表情识别完成，结果: {processed_content}")

        # --- 2.5 文档处理 (仅当消息是文件类型且未走图片/表情流程时) ---
        # 实现见 wechatbot/documents.py：下载 → 类型嗅探 → 抽取文本 → 长度策略 → 缓存
        # 成功时覆盖 processed_content，后续链接抓取/记忆/入队/回复流程保持不变
        doc_result_text = None
        if getattr(msg, 'type', None) == 'file':
            if ENABLE_DOCUMENT_READING:
                try:
                    logger.info(f"检测到文件消息，准备读取文档: 用户 {username}")
                    doc_result_text = doc_reader.handle_file_message(msg, username)
                    if doc_result_text:
                        processed_content = doc_result_text
                        logger.info(f"文档处理完成，用户 {username}，内容长度 {len(doc_result_text)}")
                    else:
                        logger.warning(f"文档处理未返回内容，用户 {username}，将按原始消息处理。")
                except Exception as doc_err:
                    # 文档解析失败不能影响正常聊天：记录日志并退回原始内容
                    logger.error(f"文档处理失败，用户 {username}: {doc_err}", exc_info=True)
                    processed_content = f"[用户发送了一个文件，但处理失败：{original_content}]"
            else:
                logger.info(f"检测到文件消息，但文档阅读功能已禁用。用户 {username}")
                processed_content = f"[用户发送了一个文件：{original_content}]（文档阅读功能已关闭）"

        # --- 3. 链接内容获取 (仅当ENABLE_URL_FETCHING为True且当前非图片/表情处理流程时) ---
        fetched_web_content = None
        # 只有在启用了URL抓取，并且当前处理的不是图片/表情（即processed_content不为None）时才进行
        if ENABLE_URL_FETCHING and processed_content is not None:
            # 使用正则表达式查找 URL
            url_pattern = r'https?://[^\s<>"]+|www\.[^\s<>"]+'
            urls_found = re.findall(url_pattern, original_content) # 仍在原始消息中查找URL

            if urls_found:
                # 优先处理第一个找到的有效链接
                url_to_fetch = urls_found[0]
                logger.info(f"检测到链接，用户 {username}，准备抓取: {url_to_fetch}")
                # 调用辅助函数抓取和提取文本
                fetched_web_content = fetch_and_extract_text(url_to_fetch)

                if fetched_web_content:
                    logger.info(f"成功获取链接内容摘要 (长度 {len(fetched_web_content)})。")
                    # 构建包含链接摘要的新消息内容，用于发送给AI
                    # 注意：这里替换了 processed_content，AI将收到包含原始消息和链接摘要的组合信息
                    processed_content = f"用户发送了消息：\"{original_content}\"\n其中包含的链接的主要内容摘要如下（可能不完整）：\n---\n{fetched_web_content}\n---\n"
                else:
                    logger.warning(f"未能从链接 {url_to_fetch} 提取有效文本内容。将按原始消息处理。")
                    # 如果抓取失败，processed_content 保持不变（可能是原始文本，或图片/表情占位符）
            # else: (如果没找到URL) 不需要操作，继续使用当前的 processed_content

        # --- 4. 记录用户消息到记忆 (如果启用) ---
        log_user_message_to_memory(username, processed_content)

        # --- 5. 将最终处理后的消息加入队列 ---
        # 只有在 processed_content 有效时才加入队列
        if processed_content:
            # 获取时间戳，添加到消息内容前。
            # 用"消息到达时刻"而不是 datetime.now()：图片/文档处理可能耗时十几秒，
            # 用完成时刻会让后发的文字比先发的图片"更早"，顺序看起来仍然是反的。
            recv_time = arrived_at or datetime.now()
            current_time_str = recv_time.strftime("%Y-%m-%d %A %H:%M:%S")
            content_with_time = f"[{current_time_str}] {processed_content}" # 使用最终处理过的内容
            logger.info(f"准备将处理后的消息加入队列 - 用户 {username}: {content_with_time[:150]}...") # 日志截断防止过长

            sender_name = username # 发送者名字（对于好友聊天，who就是username）

            # 使用锁保护对共享队列的访问
            enqueue_user_message(username, content_with_time, sender_name=username)
        else:
            # 如果经过所有处理后 processed_content 变为 None 或空字符串，则记录警告
            logger.warning(f"在处理后未找到用户 {username} 的可处理内容。原始消息: '{original_content}'")

    except Exception as e:
        can_send_messages.set() # 确保发生错误时可以恢复发送消息
        logger.error(f"消息处理失败 (handle_wxauto_message): {str(e)}", exc_info=True)

def enqueue_user_message(user_id, formatted_message, sender_name=None):
    """
    将消息加入用户消息队列（线程安全）。

    统一管理队列条目的字段：
      - messages:           待处理消息列表
      - sender_name:        发送者显示名
      - username:           用户标识
      - last_message_time:  最后一条消息的入队时间（用于静默等待窗口）
      - first_message_time: 第一条消息的入队时间（用于防饿死上限）
    """
    sender_name = sender_name or user_id
    with queue_lock:
        if user_id not in user_queues:
            user_queues[user_id] = {
                'messages': [formatted_message],
                'sender_name': sender_name,
                'username': user_id,
                'last_message_time': time.time(),
                'first_message_time': time.time()
            }
            logger.info(f"已为用户 {sender_name} 初始化消息队列并加入消息。")
        else:
            user_queues[user_id]['messages'].append(formatted_message)
            user_queues[user_id]['last_message_time'] = time.time()
            logger.info(f"用户 {sender_name} 的消息已加入队列（当前 {len(user_queues[user_id]['messages'])} 条）并更新时间。")
    return user_id

def check_inactive_users():
    global can_send_messages
    while True:
        current_time = time.time()
        # 防饿死上限：即使队列里持续有新消息（用户一直在发），超过该时间后也强制合并处理一次
        max_wait_time = float(get_dynamic_config('QUEUE_MAX_WAIT_TIME', 60))
        inactive_users = []
        with queue_lock:
            for username, user_data in user_queues.items():
                last_time = user_data.get('last_message_time', 0)
                # 静默窗口：最后一条消息入队后已等待 QUEUE_WAITING_TIME 秒 → 合并处理
                quiet_elapsed = current_time - last_time > QUEUE_WAITING_TIME
                # 防饿死：第一条消息入队后已等待 max_wait_time 秒（用户持续发消息）→ 强制处理
                first_time = user_data.get('first_message_time', last_time)
                max_wait_elapsed = current_time - first_time > max_wait_time
                if (quiet_elapsed or max_wait_elapsed) and can_send_messages.is_set() and not is_sending_message:
                    inactive_users.append(username)

        for username in inactive_users:
            process_user_messages(username)

        time.sleep(1)  # 每秒检查一次

def process_user_messages(user_id):
    """处理指定用户的消息队列，包括可能的联网搜索。"""

    with queue_lock:
        if user_id not in user_queues:
            return
        # 从队列获取数据并移除该用户条目
        user_data = user_queues.pop(user_id)
        messages = user_data['messages']
        sender_name = user_data['sender_name']
        username = user_data['username'] # username 可能是群聊名或好友昵称

    # 合并消息：多条连续消息使用带序号的格式，让 AI 明确知道用户连续发了几条
    if len(messages) > 1:
        merged_message = "\n".join(f"[第{i+1}条] {m}" for i, m in enumerate(messages))
    else:
        merged_message = messages[0]
    logger.info(f"开始处理用户 '{sender_name}' (ID: {user_id}) 的合并消息 ({len(messages)} 条): {merged_message[:100]}...")

    # 检查是否为主动消息
    is_auto_message = "触发主动发消息：" in merged_message
    
    reply = None
    online_info = None

    try:
        # --- 新增：联网搜索逻辑 ---
        if ENABLE_ONLINE_API:
            # 1. 检测是否需要联网
            search_content = needs_online_search(merged_message, user_id)
            if search_content:
                # 2. 如果需要，进行真实网页检索并交给联网模型整理
                logger.info(f"尝试为用户 {user_id} 执行在线搜索...")
                online_info = get_online_model_response(online_client, search_content, user_id)

                if online_info:
                    # 3. 如果成功获取在线信息，构建新的提示给主 AI
                    logger.info(f"成功获取在线信息，为用户 {user_id} 准备最终回复...")
                    merged_message = f"用户原始信息：\n{merged_message}\n\n需要进行联网搜索的信息：\n{search_content}"
                    # 结合用户原始问题、在线信息，让主 AI 生成最终回复
                    # 注意：get_deepseek_response 会自动加载用户的 prompt 文件 (角色设定)
                    final_prompt = f"""
用户的原始问题是：
"{merged_message}"

根据以下联网搜索到的参考信息：
---
{online_info}
---

请结合你的角色设定，以自然的方式回答用户的原始问题。请直接给出回答内容，不要提及你是联网搜索的。
"""
                    # 调用主 AI 生成最终回复，存储上下文
                    reply = get_deepseek_response(final_prompt, user_id, store_context=True)
                    # 这里可以考虑如果在线信息是错误消息（如"在线搜索有点忙..."），是否要特殊处理
                    # 当前逻辑是：即使在线搜索返回错误信息，也会让主AI尝试基于这个错误信息来回复

                else:
                    # 在线搜索失败或未返回有效信息
                    logger.warning(f"在线搜索未能获取有效信息，用户: {user_id}。将按常规流程处理。")
                    # 这里可以选择发送一个错误提示，或者直接回退到无联网信息的回复
                    # 当前选择回退：下面会执行常规的 get_deepseek_response
                    pass # 继续执行下面的常规流程

        # --- 常规回复逻辑 (如果未启用联网、检测不需要联网、或联网失败) ---
        if reply is None: # 只有在尚未通过联网逻辑生成回复时才执行
            logger.info(f"为用户 {user_id} 执行常规回复（无联网信息）。")
            reply = get_deepseek_response(merged_message, user_id, store_context=True)

        # --- 主动消息：由 AI 自行判定是否真的要开口（新增）---
        # 真人消息（is_auto_message 为假）不走这里，行为与改动前完全一致。
        # 开关走 get_dynamic_config，WebUI 改完 config.py 立即生效，无需重启。
        if is_auto_message and get_dynamic_config('ENABLE_AUTO_MESSAGE_AI_JUDGE', True):
            should_send, judged_content = _split_auto_message_skip(reply)
            if not should_send:
                if not (reply or '').strip():
                    # 模型返回空内容：这是生成失败，不是“AI 判定不发”，单独记日志
                    logger.error(f"主动消息未生成任何内容（空回复），本次不发送。用户: {user_id}")
                else:
                    logger.info(f"AI 判定此刻不主动发消息，已跳过发送。用户: {user_id}")
                    if judged_content:
                        logger.debug(f"（判定附带的说明，不会发送：{judged_content[:100]}）")

                # 回滚这次注入的上下文：连同触发语和模型判定一起删掉，
                # 否则“触发主动发消息 / [不发送]”会永久留在历史里影响后续对话
                try:
                    with queue_lock:
                        ctx = chat_contexts.get(user_id)
                        if ctx:
                            if ctx[-1].get('role') == 'assistant':
                                ctx.pop()
                            if ctx and ctx[-1].get('role') == 'user' \
                                    and "触发主动发消息：" in ctx[-1].get('content', ''):
                                ctx.pop()
                            save_chat_contexts()
                except Exception as rollback_err:
                    logger.warning(f"回滚主动消息上下文失败（不影响主流程）: {rollback_err}")

                # 不要马上重试：按配置等一段时间，避免判定不发送时空转刷 API
                retry_wait = float(get_dynamic_config('AUTO_MESSAGE_SKIP_RETRY_HOURS', 0.5)) * 3600
                user_wait_times[user_id] = max(retry_wait, 60.0)
                user_timers[user_id] = time.time()
                logger.info(f"用户 {user_id} 的主动消息将在约 {user_wait_times[user_id] / 3600:.2f} 小时后重新评估。")
                return

            # 判定要发：如果模型在标记之外还写了正文，用正文替换，避免把标记发出去
            if judged_content:
                reply = judged_content

        # --- 发送最终回复 ---
        if reply:
            # 如果回复中包含思考标签（如 Deepseek R1），移除它
            if "</think>" in reply:
                reply = reply.split("</think>", 1)[1].strip()

            # 屏蔽记忆片段发送（如果包含）
            if "## 记忆片段" not in reply:
                send_reply(user_id, sender_name, username, merged_message, reply)
            else:
                logger.info(f"回复包含记忆片段标记，已屏蔽发送给用户 {user_id}。")
        else:
            logger.error(f"未能为用户 {user_id} 生成任何回复。")
            
    except Exception as e:
        if is_auto_message:
            # 如果是主动消息出错，只记录日志，不发送错误消息给用户
            logger.error(f"主动消息处理失败 (用户: {user_id}): {str(e)}")
            logger.info(f"主动消息API调用失败，已静默处理，不发送错误提示给用户 {user_id}")
        else:
            # 如果是正常用户消息出错，记录日志并重新抛出异常（保持原有的错误处理逻辑）
            logger.error(f"用户消息处理失败 (用户: {user_id}): {str(e)}")
            raise
        
def send_reply(user_id, sender_name, username, original_merged_message, reply, is_system_message=False):
    """发送回复消息，可能分段发送，并管理发送标志。
    
    Args:
        is_system_message: 如果为True，则不记录到Memory_Temp且不进行表情判断
    """
    global is_sending_message
    if not reply:
        logger.warning(f"尝试向 {user_id} 发送空回复。")
        return

    # --- 如果正在发送，等待 ---
    wait_start_time = time.time()
    MAX_WAIT_SENDING = 15.0  # 最大等待时间（秒）
    while is_sending_message:
        if time.time() - wait_start_time > MAX_WAIT_SENDING:
            logger.warning(f"等待 is_sending_message 标志超时，准备向 {user_id} 发送回复，继续执行。")
            break  # 避免无限等待
        logger.debug(f"等待向 {user_id} 发送回复，另一个发送正在进行中。")
        time.sleep(0.5)  # 短暂等待

    try:
        is_sending_message = True  # <<< 在发送前设置标志
        logger.info(f"准备向 {sender_name} (用户ID: {user_id}) 发送消息")

        # --- 表情包发送逻辑 ---
        emoji_path = None
        if ENABLE_EMOJI_SENDING and not is_system_message:
            emotion = is_emoji_request(reply)
            if emotion:
                logger.info(f"触发表情请求（概率{EMOJI_SENDING_PROBABILITY}%） 用户 {user_id}，情绪: {emotion}")
                emoji_path = send_emoji(emotion)

        # --- 文本消息处理 ---
        reply = remove_timestamps(reply)
        if REMOVE_PARENTHESES:
            reply = remove_parentheses_and_content(reply)
        parts = split_message_with_context(reply)

        if not parts:
            logger.warning(f"回复消息在分割/清理后为空，无法发送给 {user_id}。")
            is_sending_message = False
            return

        # --- 构建消息队列（文本+表情+拍一拍随机插入）---
        message_actions = []
        for part in parts:
            if part == '[tickle]':
                message_actions.append(('tickle', part))
            elif part == '[tickle_self]':
                message_actions.append(('tickle_self', part))
            elif part == '[recall]':
                message_actions.append(('recall', part))
            else:
                # 表情 token 处理：
                #   - 整段就是一个微信官方表情（含别名归一化，如 [sigh] -> [叹气]）
                #     → 作为独立表情动作发送，由微信渲染成真表情
                #   - 其余文本 → 剔除模型自创的无效 token，避免以文字形式泄漏给用户
                if ENABLE_STICKER_TOKENS:
                    sticker, cleaned = sticker_util.process_part(part)
                    if sticker:
                        message_actions.append(('sticker', sticker))
                        continue
                    if cleaned != part:
                        logger.info(f"表情 token 处理: {part!r} -> {cleaned!r}")
                    if not cleaned.strip():
                        # 整段都是无效 token，清理后为空 —— 不再发送空消息
                        logger.warning(f"分段内容在清理无效 token 后为空，已跳过: {part!r}")
                        continue
                    message_actions.append(('text', cleaned))
                else:
                    message_actions.append(('text', part))
        
        if emoji_path:
            # 随机选择插入位置（0到len(message_actions)之间，包含末尾）
            insert_pos = random.randint(0, len(message_actions))
            message_actions.insert(insert_pos, ('emoji', emoji_path))

        # --- 发送混合消息队列 ---
        for idx, (action_type, content) in enumerate(message_actions):
            if action_type == 'emoji':
                # 表情包发送三次重试
                success = False
                for attempt in range(3):
                    try:
                        if wx.SendFiles(filepath=content, who=user_id):
                            logger.info(f"已向 {user_id} 发送表情包")
                            success = True
                            break
                        else:
                            logger.warning(f"发送表情包失败，尝试第 {attempt + 1} 次")
                    except Exception as e:
                        logger.warning(f"发送表情包异常，尝试第 {attempt + 1} 次: {str(e)}")
                    
                    if attempt < 2:  # 不是最后一次尝试
                        time.sleep(0.5)  # 短暂等待后重试
                
                if not success:
                    logger.error(f"表情包发送失败，已重试3次")
                else:
                    time.sleep(random.uniform(0.5, 1.5))  # 表情包发送后随机延迟
            elif action_type == 'tickle':
                # 处理[tickle] - 拍一拍用户
                try:
                    global user_last_msg
                    if user_id in user_last_msg and user_last_msg[user_id]:
                        user_last_msg[user_id].tickle()
                        logger.info(f"已拍一拍用户 {user_id}")
                    else:
                        logger.warning(f"无法拍一拍用户 {user_id}，找不到用户最后发送的消息")
                except Exception as e:
                    logger.error(f"拍一拍用户失败: {str(e)}")
                time.sleep(random.uniform(2.0, 3.0))  # 拍一拍后延迟
            elif action_type == 'tickle_self':
                # 处理[tickle_self] - 拍一拍机器人自己的消息
                try:
                    global bot_last_sent_msg
                    if bot_last_sent_msg and user_id in bot_last_sent_msg and bot_last_sent_msg[user_id]:
                        bot_last_sent_msg[user_id].tickle()
                        logger.info(f"已拍一拍机器人发送给 {user_id} 的消息")
                    else:
                        logger.warning(f"无法拍一拍机器人发送给 {user_id} 的消息，找不到最后发送的消息")
                except Exception as e:
                    logger.error(f"拍一拍机器人消息失败: {str(e)}")
                time.sleep(random.uniform(2.0, 3.0))  # 拍一拍后延迟
            elif action_type == 'recall':
                # 处理[recall] - 撤回机器人上一条消息
                try:
                    if bot_last_sent_msg and user_id in bot_last_sent_msg and bot_last_sent_msg[user_id]:
                        # 延时确保撤回最新消息
                        time.sleep(random.uniform(3.0, 5.0))
                        bot_last_sent_msg[user_id].select_option('撤回')
                        logger.info(f"已撤回机器人发送给 {user_id} 的上一条消息")
                        # 撤回后清除记录的消息对象，避免重复撤回
                        bot_last_sent_msg[user_id] = None
                    else:
                        logger.warning(f"无法撤回机器人发送给 {user_id} 的消息，找不到最后发送的消息")
                except Exception as e:
                    logger.error(f"撤回机器人消息失败: {str(e)}")
                time.sleep(random.uniform(2.0, 3.0))  # 撤回后延迟
            elif action_type == 'sticker':
                # 发送微信表情：官方文档确认 SendMsg 无独立表情参数，
                # 直接发送官方表情 token（如 [叹气]）即由微信渲染成表情。
                success = False
                for attempt in range(3):
                    try:
                        time.sleep(random.uniform(0.5, 1.5))
                        send_result = wx.SendMsg(msg=content, who=user_id)
                        if send_result:
                            logger.info(f"已向 {user_id} 发送微信表情: {content}")
                            if ENABLE_MEMORY and not is_system_message:
                                log_ai_reply_to_memory(username, content)
                            success = True
                            break
                        else:
                            logger.warning(f"发送微信表情失败，尝试第 {attempt + 1} 次: {content}")
                    except Exception as e:
                        logger.warning(f"发送微信表情异常，尝试第 {attempt + 1} 次: {str(e)}")
                    if attempt < 2:
                        time.sleep(0.5)
                if not success:
                    logger.error(f"微信表情发送失败，已重试3次，退回文本发送: {content}")
                    try:
                        wx.SendMsg(msg=content, who=user_id)
                    except Exception as e:
                        logger.error(f"表达式退回文本发送也失败: {e}")
                time.sleep(random.uniform(0.5, 1.5))

            elif action_type == 'text':
                # 验证发送内容（只处理一次）
                content_clean = content.strip() if content else ''
                if not content_clean:
                    logger.error(f"尝试发送空内容给 {user_id}，已跳过")
                    continue
                if len(content_clean) <= 3 and content_clean.upper() in ['AV', 'A', 'V']:
                    logger.error(f"检测到异常内容 '{content_clean}'，拒绝发送给 {user_id}")
                    continue
                
                # 文本消息发送三次重试
                success = False
                for attempt in range(3):
                    try:
                        time.sleep(random.uniform(4.0, 6.0))
                        logger.info(f"[DEBUG] 准备发送内容给 {user_id}: {repr(content[:100])}")
                        time.sleep(0.15)  # 短暂延时，让微信窗口稳定
                        send_result = wx.SendMsg(msg=content, who=user_id)
                        logger.info(f"[DEBUG] SendMsg返回结果: {send_result}, 内容长度: {len(content)}")
                        if send_result:
                            logger.info(f"分段回复 {idx+1}/{len(message_actions)} 给 {sender_name}: {content[:50]}...")
                            if ENABLE_MEMORY and not is_system_message:
                                log_ai_reply_to_memory(username, content)
                            success = True
                            break
                        else:
                            logger.warning(f"发送文本消息失败，尝试第 {attempt + 1} 次")
                    except Exception as e:
                        logger.warning(f"发送文本消息异常，尝试第 {attempt + 1} 次: {str(e)}")
                    
                    if attempt < 2:  # 不是最后一次尝试
                        time.sleep(0.5)  # 短暂等待后重试
                
                if not success:
                    logger.error(f"文本消息发送失败，已重试3次: {content[:50]}...")

            # 处理分段延迟（仅当下一动作为文本时计算）
            if idx < len(message_actions) - 1:
                next_action = message_actions[idx + 1]
                if action_type == 'text' and next_action[0] == 'text':
                    next_part_len = len(next_action[1])
                    base_delay = next_part_len * AVERAGE_TYPING_SPEED
                    random_delay = random.uniform(RANDOM_TYPING_SPEED_MIN, RANDOM_TYPING_SPEED_MAX)
                    total_delay = max(1.0, base_delay + random_delay)
                    time.sleep(total_delay)
                else:
                    # 表情包前后使用固定随机延迟
                    time.sleep(random.uniform(0.5, 1.5))

    except Exception as e:
        logger.error(f"向 {user_id} 发送回复失败: {str(e)}", exc_info=True)
    finally:
        is_sending_message = False



# 发送侧文本清洗已迁至 wechatbot/sender.py（本行由重构脚本插入）
from wechatbot.sender import remove_timestamps, remove_parentheses_and_content, split_message_with_context, send_emoji


def is_emoji_request(text: str) -> Optional[str]:
    """使用AI判断消息情绪并返回对应的表情文件夹名称"""
    try:
        # 概率判断
        if ENABLE_EMOJI_SENDING and random.randint(0, 100) > EMOJI_SENDING_PROBABILITY:
            logger.info(f"未触发表情请求（概率{EMOJI_SENDING_PROBABILITY}%）")
            return None
        
        # 获取emojis目录下的所有情绪分类文件夹
        emoji_categories = [d for d in os.listdir(EMOJI_DIR) 
                            if os.path.isdir(os.path.join(EMOJI_DIR, d))]
        
        if not emoji_categories:
            logger.warning("表情包目录下未找到有效情绪分类文件夹")
            return None

        # 构造AI提示词
        prompt = f"""请判断以下消息表达的情绪，并仅回复一个词语的情绪分类：
{text}
可选的分类有：{', '.join(emoji_categories)}。请直接回复分类名称，不要包含其他内容，注意大小写。若对话未包含明显情绪，请回复None。"""

        # 根据配置选择使用辅助模型或主模型
        if ENABLE_ASSISTANT_MODEL:
            response = get_assistant_response(prompt, "emoji_detection").strip()
            logger.info(f"辅助模型情绪识别结果: {response}")
        else:
            response = get_deepseek_response(prompt, "system", store_context=False).strip()
            logger.info(f"主模型情绪识别结果: {response}")
        
        # 清洗响应内容
        response = re.sub(r"[^\w\u4e00-\u9fff]", "", response)  # 移除非文字字符

        # 验证是否为有效分类
        if response in emoji_categories:
            return response
            
        # 尝试模糊匹配
        for category in emoji_categories:
            if category in response or response in category:
                return category
                
        logger.warning(f"未匹配到有效情绪分类，AI返回: {response}")
        return None

    except Exception as e:
        logger.error(f"情绪判断失败: {str(e)}")
        return None




# 临时文件清理已迁至 wechatbot/tempfiles.py
from wechatbot.tempfiles import clean_up_temp_files
# 记忆工具函数已迁至 wechatbot/memory.py（本行由重构脚本插入）
from wechatbot.memory import (sanitize_user_id_for_filename, _mem_fields, _mem_half_life_hours,
                             memory_retention_score, _mem_is_core, cleanup_json_memories,
                             format_json_memories_for_prompt, manage_memory_capacity,
                             get_core_memory_file_path, load_core_memory_from_json,
                             save_core_memory_to_json, append_to_memory_section,
                             log_user_message_to_memory, log_ai_reply_to_memory,
                             log_original_message_to_memory, clear_memory_temp_files,
                             add_memory_to_json, manage_core_memory_capacity,
                             manage_user_memory_capacity)



def summarize_and_save(user_id, skip_check=False):
    """总结聊天记录并存储记忆
    
    Args:
        user_id: 用户ID
        skip_check: 是否跳过记忆条目数量检查，用于手动触发的总结命令
    """
    log_file = None
    temp_file = None
    backup_file = None
    try:
        # --- 前置检查 ---
        prompt_name = prompt_mapping.get(user_id, user_id)  # 获取配置的prompt名
        safe_user_id = sanitize_user_id_for_filename(user_id)
        safe_prompt_name = sanitize_user_id_for_filename(prompt_name)
        log_file = os.path.join(root_dir, MEMORY_TEMP_DIR, f'{safe_user_id}_{safe_prompt_name}_log.txt')
        if not os.path.exists(log_file):
            logger.warning(f"日志文件不存在: {log_file}")
            return
        if os.path.getsize(log_file) == 0:
            logger.info(f"空日志文件: {log_file}")
            return

        # --- 读取日志 (增强编码处理) ---
        logs = []
        try:
            with open(log_file, 'r', encoding='utf-8') as f:
                logs = [line.strip() for line in f if line.strip()]
        except UnicodeDecodeError as e:
            logger.warning(f"UTF-8解码失败，尝试其他编码格式: {log_file}, 错误: {e}")
            # 尝试常见的编码格式
            for encoding in ['gbk', 'gb2312', 'latin-1', 'cp1252']:
                try:
                    with open(log_file, 'r', encoding=encoding) as f:
                        logs = [line.strip() for line in f if line.strip()]
                    logger.info(f"成功使用 {encoding} 编码读取文件: {log_file}")
                    # 重新以UTF-8编码保存文件
                    with open(log_file, 'w', encoding='utf-8') as f:
                        for log in logs:
                            f.write(log + '\n')
                    logger.info(f"已将文件重新转换为UTF-8编码: {log_file}")
                    break
                except (UnicodeDecodeError, Exception):
                    continue
            else:
                # 所有编码都失败，创建备份并重置文件
                backup_log_file = f"{log_file}.corrupted_{int(time.time())}"
                try:
                    shutil.copy(log_file, backup_log_file)
                    logger.error(f"无法解码日志文件，已备份到: {backup_log_file}")
                except Exception as backup_err:
                    logger.error(f"备份损坏文件失败: {backup_err}")
                
                # 重置为空文件
                with open(log_file, 'w', encoding='utf-8') as f:
                    f.write("")
                logger.warning(f"已重置损坏的日志文件: {log_file}")
                return
        except Exception as e:
            logger.error(f"读取日志文件时发生未知错误: {log_file}, 错误: {e}")
            return
            
        # 修改检查条件：仅检查是否达到最小处理阈值（除非跳过检查）
        if not skip_check and len(logs) < MAX_MESSAGE_LOG_ENTRIES:
            logger.info(f"日志条目不足（{len(logs)}条），未触发记忆总结。")
            return

        # --- 生成总结 ---
        # 修改为使用全部日志内容
        full_logs = '\n'.join(logs)  # 变量名改为更明确的full_logs
        summary_prompt = f"用『我』（即[{prompt_name}]）的口吻，把与[{user_id}]的对话记成短备忘，只记事实、不写或少写心理分析，提到对方用『你』：\n{full_logs}"
        
        # 根据配置选择使用辅助模型或主模型进行记忆总结
        if USE_ASSISTANT_FOR_MEMORY_SUMMARY and ENABLE_ASSISTANT_MODEL:
            logger.info(f"使用辅助模型为用户 {user_id} 生成记忆总结")
            summary = get_assistant_response(summary_prompt, "memory_summary", is_summary=True)
        else:
            logger.info(f"使用主模型为用户 {user_id} 生成记忆总结")
            summary = get_deepseek_response(summary_prompt, "system", store_context=False, is_summary=True)

        # 添加清洗，匹配可能存在的**重要度**或**摘要**字段以及##记忆片段 [%Y-%m-%d %A %H:%M]或[%Y-%m-%d %H:%M]或[%Y-%m-%d %H:%M:%S]或[%Y-%m-%d %A %H:%M:%S]格式的时间戳
        summary = re.sub(
            r'\*{0,2}(重要度|摘要)\*{0,2}[\s:]*\d*[\.]?\d*[\s\\]*|## 记忆片段 \[\d{4}-\d{2}-\d{2}( [A-Za-z]+)? \d{2}:\d{2}(:\d{2})?\]',
            '',
            summary,
            flags=re.MULTILINE
        ).strip()

        # --- 评估重要性 ---
        importance_prompt = f"为以下记忆的重要性评分（1-5，直接回复数字）：\n{summary}"
        
        # 根据配置选择使用辅助模型或主模型进行重要性评估
        if USE_ASSISTANT_FOR_MEMORY_SUMMARY and ENABLE_ASSISTANT_MODEL:
            logger.info(f"使用辅助模型为用户 {user_id} 进行重要性评估")
            importance_response = get_assistant_response(importance_prompt, "memory_importance", is_summary=True)
        else:
            logger.info(f"使用主模型为用户 {user_id} 进行重要性评估")
            importance_response = get_deepseek_response(importance_prompt, "system", store_context=False, is_summary=True)
        
        # 强化重要性提取逻辑
        importance_match = re.search(r'[1-5]', importance_response)
        if importance_match:
            importance = min(max(int(importance_match.group()), 1), 5)  # 确保1-5范围
        else:
            importance = 3  # 默认值
            logger.warning(f"无法解析重要性评分，使用默认值3。原始响应：{importance_response}")

        # --- 存储记忆 ---
        current_time = datetime.now().strftime("%Y-%m-%d %A %H:%M")
        
        # 根据配置选择存储方式
        if get_dynamic_config('SAVE_MEMORY_TO_SEPARATE_FILE', SAVE_MEMORY_TO_SEPARATE_FILE):
            # 保存到JSON文件
            logger.info(f"将记忆保存到JSON文件，用户: {user_id}")
            add_memory_to_json(user_id, current_time, summary, importance)
        else:
            # 保存到prompt文件
            logger.info(f"将记忆保存到prompt文件，用户: {user_id}")
            # 修正1：增加末尾换行
            memory_entry = f"""## 记忆片段 [{current_time}]
**重要度**: {importance}
**摘要**: {summary}

"""  # 注意这里有两个换行

            prompt_name = prompt_mapping.get(user_id, user_id)
            prompts_dir = os.path.join(root_dir, 'prompts')
            os.makedirs(prompts_dir, exist_ok=True)

            user_prompt_file = os.path.join(prompts_dir, f'{prompt_name}.md')
            temp_file = f"{user_prompt_file}.tmp"
            backup_file = f"{user_prompt_file}.bak"

            try:
                with open(temp_file, 'w', encoding='utf-8') as f:
                    if os.path.exists(user_prompt_file):
                        with open(user_prompt_file, 'r', encoding='utf-8') as src:
                            f.write(src.read().rstrip() + '\n\n')  # 修正2：规范化原有内容结尾
                
                    # 写入预格式化的内容
                    f.write(memory_entry)  # 不再重复生成字段

                # 步骤2：备份原文件
                if os.path.exists(user_prompt_file):
                    shutil.copyfile(user_prompt_file, backup_file)

                # 步骤3：替换文件
                shutil.move(temp_file, user_prompt_file)

            except Exception as e:
                # 异常恢复流程
                if os.path.exists(backup_file):
                    shutil.move(backup_file, user_prompt_file)
                raise

        # --- 清理日志 ---
        with open(log_file, 'w', encoding='utf-8') as f:
            f.truncate()

    except Exception as e:
        logger.error(f"记忆保存失败: {str(e)}", exc_info=True)
    finally:
        # 清理临时文件
        for f in [temp_file, backup_file]:
            if f and os.path.exists(f):
                try:
                    os.remove(f)
                except Exception as e:
                    logger.error(f"清理临时文件失败: {str(e)}")

def memory_manager():
    """记忆管理定时任务"""
    while True:
        try:
            # 检查所有监听用户
            for user in user_names:
                prompt_name = prompt_mapping.get(user, user)  # 获取配置的prompt名
                # 与 log_user_message_to_memory 保持一致，使用 sanitize 后的文件名
                safe_user = sanitize_user_id_for_filename(user)
                safe_prompt_name = sanitize_user_id_for_filename(prompt_name)
                log_file = os.path.join(root_dir, MEMORY_TEMP_DIR, f'{safe_user}_{safe_prompt_name}_log.txt')
                
                try:
                    # 根据配置调用对应的记忆容量管理函数
                    manage_user_memory_capacity(user)
                except UnicodeDecodeError as ude:
                    logger.error(f"用户 {user} 的记忆文件编码异常: {str(ude)}")
                    logger.info(f"跳过用户 {user} 的内存管理，等待下一轮检查")
                    continue
                except Exception as e:
                    logger.error(f"用户 {user} 内存管理失败: {str(e)}")
                    continue

                if os.path.exists(log_file):
                    try:
                        # 增强编码处理的行数统计
                        line_count = 0
                        try:
                            with open(log_file, 'r', encoding='utf-8') as f:
                                line_count = sum(1 for _ in f)
                        except UnicodeDecodeError as ude:
                            logger.warning(f"UTF-8解码失败，尝试其他编码统计行数: {log_file}, 错误: {ude}")
                            # 尝试用其他编码统计行数
                            for encoding in ['gbk', 'gb2312', 'latin-1', 'cp1252']:
                                try:
                                    with open(log_file, 'r', encoding=encoding) as f:
                                        line_count = sum(1 for _ in f)
                                    logger.info(f"成功使用 {encoding} 编码统计行数: {log_file}")
                                    break
                                except (UnicodeDecodeError, Exception):
                                    continue
                            else:
                                # 所有编码都失败，跳过这个用户
                                logger.error(f"无法统计日志文件行数，跳过用户 {user}: {log_file}")
                                continue
                                
                        if line_count >= MAX_MESSAGE_LOG_ENTRIES:
                            summarize_and_save(user)
                    except Exception as file_err:
                        logger.error(f"处理用户 {user} 的日志文件时出错: {file_err}")
                        continue
    
        except Exception as e:
            logger.error(f"记忆管理异常: {str(e)}")
        finally:
            time.sleep(60)  # 每分钟检查一次

# 已迁至 wechatbot/memory.py

# 已迁至 wechatbot/memory.py

# 已迁至 wechatbot/memory.py

# 已迁至 wechatbot/memory.py

def clear_chat_context(user_id):
    """清除指定用户的聊天上下文"""
    logger.info(f"已开启自动清除上下文功能，尝试清除用户 {user_id} 的聊天上下文")
    try:
        with queue_lock:
            if user_id in chat_contexts:
                del chat_contexts[user_id]
                save_chat_contexts()
                logger.warning(f"已清除用户 {user_id} 的聊天上下文")
    except Exception as e:
        logger.error(f"清除聊天上下文失败: {str(e)}")

def send_error_reply(user_id, error_description_for_ai, fallback_message, error_context_log=""):
    """
    生成并发送符合人设的错误回复。
    Args:
        user_id (str): 目标用户ID。
        error_description_for_ai (str): 给AI的提示，描述错误情况，要求其生成用户回复。
        fallback_message (str): 如果AI生成失败，使用的备用消息。
        error_context_log (str): 用于日志记录的错误上下文描述。
    """
    logger.warning(f"准备为用户 {user_id} 发送错误提示: {error_context_log}")
    try:
        # 调用AI生成符合人设的错误消息
        ai_error_reply = get_deepseek_response(error_description_for_ai, user_id=user_id, store_context=True)
        logger.info(f"AI生成的错误回复: {ai_error_reply[:100]}...")
        # 使用send_reply发送AI生成的回复
        send_reply(user_id, user_id, user_id, f"[错误处理: {error_context_log}]", ai_error_reply)
    except Exception as ai_err:
        logger.error(f"调用AI生成错误回复失败 ({error_context_log}): {ai_err}. 使用备用消息。")
        try:
            # AI失败，使用备用消息通过send_reply发送
            send_reply(user_id, user_id, user_id, f"[错误处理备用: {error_context_log}]", fallback_message, is_system_message=True)
        except Exception as send_fallback_err:
            # 如果连send_reply都失败了，记录严重错误
            logger.critical(f"发送备用错误消息也失败 ({error_context_log}): {send_fallback_err}")

def try_parse_and_set_reminder(message_content, user_id):
    """
    尝试解析消息内容，区分短期一次性、长期一次性、重复提醒。
    使用 AI 进行分类和信息提取，然后设置短期定时器或保存到文件。
    如果成功设置了任一类型的提醒，返回 True，否则返回 False。
    """
    global next_timer_id # 引用全局变量，用于生成短期一次性提醒的ID
    logger.debug(f"尝试为用户 {user_id} 解析提醒请求 (需要识别类型和时长): '{message_content}'")

    try:
        # --- 1. 获取当前时间，准备给 AI 的上下文信息 ---
        now = dt.datetime.now()
        # AI 需要知道当前完整日期时间来计算目标时间
        current_datetime_str_for_ai = now.strftime("%Y-%m-%d %A %H:%M:%S")
        logger.debug(f"当前时间: {current_datetime_str_for_ai} (用于AI分析)")

        # --- 2. 构建新的 AI 提示，要求 AI 分类并提取信息 ---
        # --- 更新: 增加短期/长期一次性提醒的区分 ---
        parsing_prompt = f"""
请分析用户的提醒或定时请求。
当前时间是: {current_datetime_str_for_ai}.
用户的请求是: "{message_content}"

请判断这个请求属于以下哪种类型，并计算相关时间：
A) **重复性每日提醒**：例如 "每天早上8点叫我起床", "提醒我每天晚上10点睡觉"。
B) **一次性提醒 (延迟 > 10分钟 / 600秒)**：例如 "1小时后提醒我", "今天下午3点开会", "明天早上叫我"。
C) **一次性提醒 (延迟 <= 10分钟 / 600秒)**：例如 "5分钟后提醒我", "提醒我600秒后喝水"。
D) **非提醒请求**：例如 "今天天气怎么样?", "取消提醒"。

根据判断结果，请严格按照以下格式输出：
- 如果是 A (重复每日提醒): 返回 JSON 对象 `{{"type": "recurring", "time_str": "HH:MM", "message": "提醒的具体内容"}}`。 `time_str` 必须是 24 小时制的 HH:MM 格式。
- 如果是 B (长期一次性提醒): 返回 JSON 对象 `{{"type": "one-off-long", "target_datetime_str": "YYYY-MM-DD HH:MM", "message": "提醒的具体内容"}}`。 `target_datetime_str` 必须是计算出的未来目标时间的 YYYY-MM-DD HH:MM 格式。
- 如果是 C (短期一次性提醒): 返回 JSON 对象 `{{"type": "one-off-short", "delay_seconds": number, "message": "提醒的具体内容"}}`。 `delay_seconds` 必须是从现在开始计算的、小于等于 600 的正整数总秒数。
- 如果是 D (非提醒): 请直接返回字面单词 `null`。

请看以下例子 (假设当前时间是 2024-05-29 星期三 10:00:00):
1. "每天早上8点叫我起床" -> `{{"type": "recurring", "time_str": "08:00", "message": "叫我起床"}}`
2. "提醒我30分钟后喝水" -> `{{"type": "one-off-long", "target_datetime_str": "2024-05-29 10:30", "message": "喝水"}}` (超过10分钟)
3. "下午2点提醒我开会" -> `{{"type": "one-off-long", "target_datetime_str": "2024-05-29 14:00", "message": "开会"}}`
4. "明天早上7点叫我起床" -> `{{"type": "one-off-long", "target_datetime_str": "2024-05-30 07:00", "message": "叫我起床"}}`
5. "提醒我5分钟后站起来活动" -> `{{"type": "one-off-short", "delay_seconds": 300, "message": "站起来活动"}}` (小于等于10分钟)
6. "10分钟后叫我" -> `{{"type": "one-off-short", "delay_seconds": 600, "message": "叫我"}}` (等于10分钟)
7. "今天怎么样?" -> `null`

请务必严格遵守输出格式，只返回指定的 JSON 对象或 `null`，不要添加任何解释性文字。
"""
        # --- 3. 调用 AI 进行解析和分类 ---
        # 根据配置选择使用辅助模型或主模型
        if ENABLE_ASSISTANT_MODEL:
            logger.info(f"向辅助模型发送提醒解析请求（区分时长），用户: {user_id}，内容: '{message_content}'")
            ai_raw_response = get_assistant_response(parsing_prompt, "reminder_parser_classifier_v2_" + user_id)
            logger.debug(f"辅助模型提醒解析原始响应 (分类器 v2): {ai_raw_response}")
        else:
            logger.info(f"向主模型发送提醒解析请求（区分时长），用户: {user_id}，内容: '{message_content}'")
            ai_raw_response = get_deepseek_response(parsing_prompt, user_id="reminder_parser_classifier_v2_" + user_id, store_context=False)
            logger.debug(f"主模型提醒解析原始响应 (分类器 v2): {ai_raw_response}")

        # 使用新的清理函数处理AI的原始响应
        cleaned_ai_output_str = extract_last_json_or_null(ai_raw_response)
        logger.debug(f"AI响应清理并提取后内容: '{cleaned_ai_output_str}'")
        response = cleaned_ai_output_str

        # --- 4. 解析 AI 的响应 ---
        # 修改判断条件，使用清理后的结果
        if cleaned_ai_output_str is None or cleaned_ai_output_str == "null": # "null" 是AI明确表示非提醒的方式
            logger.info(f"AI 未在用户 '{user_id}' 的消息中检测到有效的提醒请求 (清理后结果为 None 或 'null')。原始AI响应: '{ai_raw_response}'")
            return False
        
        try:
            response_cleaned = re.sub(r"```json\n?|\n?```", "", response).strip()
            reminder_data = json.loads(response_cleaned)
            logger.debug(f"解析后的JSON数据 (分类器 v2): {reminder_data}")

            reminder_type = reminder_data.get("type")
            reminder_msg = str(reminder_data.get("message", "")).strip()

            # --- 5. 验证共享数据（提醒内容不能为空）---
            if not reminder_msg:
                logger.warning(f"从AI解析得到的提醒消息为空。用户: {user_id}, 数据: {reminder_data}")
                error_prompt = f"用户尝试设置提醒，但似乎没有说明要提醒的具体内容（用户的原始请求可能是 '{message_content}'）。请用你的语气向用户解释需要提供提醒内容，并鼓励他们再说一次。"
                fallback = "嗯... 光设置时间还不行哦，得告诉我你要我提醒你做什么事呀？"
                send_error_reply(user_id, error_prompt, fallback, "提醒内容为空")
                return False

            # --- 6. 根据 AI 判断的类型分别处理 ---

            # --- 6a. 短期一次性提醒 (<= 10分钟) ---
            if reminder_type == "one-off-short":
                try:
                    delay_seconds = int(reminder_data['delay_seconds'])
                    if not (0 < delay_seconds <= 600): # 验证延迟在 (0, 600] 秒之间
                         logger.warning(f"AI 返回的 'one-off-short' 延迟时间无效: {delay_seconds} 秒 (应 > 0 且 <= 600)。用户: {user_id}, 数据: {reminder_data}")
                         error_prompt = f"用户想设置一个短期提醒（原始请求 '{message_content}'），但我计算出的时间 ({delay_seconds}秒) 不在10分钟内或已过去。请用你的语气告诉用户这个时间有点问题，建议他们检查一下或换个说法。"
                         fallback = "哎呀，这个短期提醒的时间好像有点不对劲（要么超过10分钟，要么已经过去了），能麻烦你再说一次吗？"
                         send_error_reply(user_id, error_prompt, fallback, "短期延迟时间无效")
                         return False
                except (KeyError, ValueError, TypeError) as val_e:
                     logger.error(f"解析AI返回的 'one-off-short' 提醒数据失败。用户: {user_id}, 数据: {reminder_data}, 错误: {val_e}")
                     error_prompt = f"用户想设置短期提醒（原始请求 '{message_content}'），但我没理解好时间({type(val_e).__name__})。请用你的语气抱歉地告诉用户没听懂，并请他们换种方式说，比如'5分钟后提醒我...'"
                     fallback = "抱歉呀，我好像没太明白你的时间意思，设置短期提醒失败了。能麻烦你换种方式再说一遍吗？比如 '5分钟后提醒我...'"
                     send_error_reply(user_id, error_prompt, fallback, f"One-off-short数据解析失败 ({type(val_e).__name__})")
                     return False

                # 设置 threading.Timer 定时器
                target_dt = now + dt.timedelta(seconds=delay_seconds)
                confirmation_time_str = target_dt.strftime('%Y-%m-%d %H:%M:%S')
                delay_str_approx = format_delay_approx(delay_seconds, target_dt)

                logger.info(f"准备为用户 {user_id} 设置【短期一次性】提醒 (<=10min)，计划触发时间: {confirmation_time_str} (延迟 {delay_seconds:.2f} 秒)，内容: '{reminder_msg}'")

                with timer_lock:
                    timer_id = next_timer_id
                    next_timer_id += 1
                    timer_key = (user_id, timer_id)
                    timer = Timer(float(delay_seconds), trigger_reminder, args=[user_id, timer_id, reminder_msg])
                    active_timers[timer_key] = timer
                    timer.start()
                    logger.info(f"【短期一次性】提醒定时器 (ID: {timer_id}) 已为用户 {user_id} 成功启动。")

                log_original_message_to_memory(user_id, message_content) # 记录原始请求

                confirmation_prompt = f"""用户刚才的请求是："{message_content}"。
根据这个请求，你已经成功将一个【短期一次性】提醒（10分钟内）安排在 {confirmation_time_str} (也就是 {delay_str_approx}) 触发。
提醒的核心内容是：'{reminder_msg}'。
请你用自然、友好的语气回复用户，告诉他这个【短期】提醒已经设置好了，确认时间和提醒内容。"""
                send_confirmation_reply(user_id, confirmation_prompt, f"[短期一次性提醒已设置: {reminder_msg}]", f"收到！【短期提醒】设置好啦，我会在 {delay_str_approx} ({target_dt.strftime('%H:%M')}) 提醒你：{reminder_msg}")
                return True

            # --- 6b. 长期一次性提醒 (> 10分钟) ---
            elif reminder_type == "one-off-long":
                try:
                    target_datetime_str = reminder_data['target_datetime_str']
                    # 在本地再次验证时间格式是否为 YYYY-MM-DD HH:MM
                    target_dt = datetime.strptime(target_datetime_str, '%Y-%m-%d %H:%M')
                    # 验证时间是否在未来
                    if target_dt <= now:
                        logger.warning(f"AI 返回的 'one-off-long' 目标时间无效: {target_datetime_str} (已过去或就是现在)。用户: {user_id}, 数据: {reminder_data}")
                        error_prompt = f"用户想设置一个提醒（原始请求 '{message_content}'），但我计算出的目标时间 ({target_datetime_str}) 好像是过去或就是现在了。请用你的语气告诉用户这个时间点无法设置，建议他们指定一个未来的时间。"
                        fallback = "哎呀，这个时间点 ({target_dt.strftime('%m月%d日 %H:%M')}) 好像已经过去了或就是现在啦，没办法设置过去的提醒哦。要不试试说一个未来的时间？"
                        send_error_reply(user_id, error_prompt, fallback, "长期目标时间无效")
                        return False
                except (KeyError, ValueError, TypeError) as val_e:
                    logger.error(f"解析AI返回的 'one-off-long' 提醒数据失败。用户: {user_id}, 数据: {reminder_data}, 错误: {val_e}")
                    error_prompt = f"用户想设置一个较远时间的提醒（原始请求 '{message_content}'），但我没理解好目标时间 ({type(val_e).__name__})。请用你的语气抱歉地告诉用户没听懂，并请他们用明确的日期和时间再说，比如'明天下午3点'或'2024-06-15 10:00'。"
                    fallback = "抱歉呀，我好像没太明白你说的那个未来的时间点，设置提醒失败了。能麻烦你说得更清楚一点吗？比如 '明天下午3点' 或者 '6月15号上午10点' 这样。"
                    send_error_reply(user_id, error_prompt, fallback, f"One-off-long数据解析失败 ({type(val_e).__name__})")
                    return False

                logger.info(f"准备为用户 {user_id} 添加【长期一次性】提醒 (>10min)，目标时间: {target_datetime_str}，内容: '{reminder_msg}'")

                # 创建要存储的提醒信息字典 (包含类型)
                new_reminder = {
                    "reminder_type": "one-off", # 在存储时统一用 'one-off'
                    "user_id": user_id,
                    "target_datetime_str": target_datetime_str, # 存储目标时间
                    "content": reminder_msg
                }

                # 添加到内存列表并保存到文件
                with recurring_reminder_lock:
                    recurring_reminders.append(new_reminder)
                    save_recurring_reminders() # 保存更新后的列表

                logger.info(f"【长期一次性】提醒已添加并保存到文件。用户: {user_id}, 时间: {target_datetime_str}, 内容: '{reminder_msg}'")

                log_original_message_to_memory(user_id, message_content)

                # 发送确认消息
                confirmation_prompt = f"""用户刚才的请求是："{message_content}"。
根据这个请求，你已经成功为他设置了一个【一次性】提醒。
这个提醒将在【指定时间】 {target_datetime_str} 触发。
提醒的核心内容是：'{reminder_msg}'。
请你用自然、友好的语气回复用户，告诉他这个【一次性】提醒已经设置好了，确认好具体的日期时间和提醒内容。"""
                # 使用格式化后的时间发送给用户
                friendly_time = target_dt.strftime('%Y年%m月%d日 %H:%M')
                send_confirmation_reply(user_id, confirmation_prompt, f"[长期一次性提醒已设置: {reminder_msg}]", f"好嘞！【一次性提醒】设置好啦，我会在 {friendly_time} 提醒你：{reminder_msg}")
                return True

            # --- 6c. 重复性每日提醒 ---
            elif reminder_type == "recurring":
                try:
                    time_str = reminder_data['time_str']
                    datetime.strptime(time_str, '%H:%M') # 验证 HH:MM 格式
                except (KeyError, ValueError, TypeError) as val_e:
                    logger.error(f"解析AI返回的 'recurring' 提醒数据失败。用户: {user_id}, 数据: {reminder_data}, 错误: {val_e}")
                    error_prompt = f"用户想设置每日提醒（原始请求 '{message_content}'），但我没理解好时间 ({type(val_e).__name__})。请用你的语气抱歉地告诉用户没听懂，并请他们用明确的'每天几点几分'格式再说，比如'每天早上8点'或'每天22:30'。"
                    fallback = "抱歉呀，我好像没太明白你说的每日提醒时间，设置失败了。能麻烦你说清楚是'每天几点几分'吗？比如 '每天早上8点' 或者 '每天22:30' 这样。"
                    send_error_reply(user_id, error_prompt, fallback, f"Recurring数据解析失败 ({type(val_e).__name__})")
                    return False

                logger.info(f"准备为用户 {user_id} 添加【每日重复】提醒，时间: {time_str}，内容: '{reminder_msg}'")

                # 创建要存储的提醒信息字典 (包含类型)
                new_reminder = {
                    "reminder_type": "recurring", # 明确类型
                    "user_id": user_id,
                    "time_str": time_str, # 存储 HH:MM
                    "content": reminder_msg
                }

                # 添加到内存列表并保存到文件
                with recurring_reminder_lock:
                    # 检查是否已存在完全相同的重复提醒
                    exists = any(
                        r.get('reminder_type') == 'recurring' and
                        r.get('user_id') == user_id and
                        r.get('time_str') == time_str and
                        r.get('content') == reminder_msg
                        for r in recurring_reminders
                    )
                    if not exists:
                        recurring_reminders.append(new_reminder)
                        save_recurring_reminders()
                        logger.info(f"【每日重复】提醒已添加并保存。用户: {user_id}, 时间: {time_str}, 内容: '{reminder_msg}'")
                    else:
                        logger.info(f"相同的【每日重复】提醒已存在，未重复添加。用户: {user_id}, 时间: {time_str}")
                        # 可以选择告知用户提醒已存在
                        # send_reply(user_id, user_id, user_id, "[重复提醒已存在]", f"嗯嗯，这个 '{reminder_msg}' 的每日 {time_str} 提醒我已经记下啦，不用重复设置哦。")
                        # return True # 即使未添加，也认为设置意图已满足

                log_original_message_to_memory(user_id, message_content)

                # 向用户发送确认消息
                confirmation_prompt = f"""用户刚才的请求是："{message_content}"。
根据这个请求，你已经成功为他设置了一个【每日重复】提醒。
这个提醒将在【每天】的 {time_str} 触发。
提醒的核心内容是：'{reminder_msg}'。
请你用自然、友好的语气回复用户，告诉他【每日】提醒已经设置好了，确认时间和提醒内容。强调这是每天都会提醒的。"""
                send_confirmation_reply(user_id, confirmation_prompt, f"[每日提醒已设置: {reminder_msg}]", f"好嘞！【每日提醒】设置好啦，以后我【每天】 {time_str} 都会提醒你：{reminder_msg}")
                return True

            # --- 6d. 未知类型 ---
            else:
                 logger.error(f"AI 返回了未知的提醒类型: '{reminder_type}'。用户: {user_id}, 数据: {reminder_data}")
                 error_prompt = f"用户想设置提醒（原始请求 '{message_content}'），但我有点糊涂了，没搞清楚时间或者类型。请用你的语气抱歉地告诉用户，请他们说得更清楚一点，比如是几分钟后、明天几点、还是每天提醒。"
                 fallback = "哎呀，我有点没搞懂你的提醒要求，是几分钟后提醒，还是指定某个时间点，或者是每天都提醒呀？麻烦说清楚点我才能帮你设置哦。"
                 send_error_reply(user_id, error_prompt, fallback, f"未知提醒类型 '{reminder_type}'")
                 return False

        except (json.JSONDecodeError, KeyError, ValueError, TypeError) as json_e:
            # 处理 JSON 解析本身或后续访问键值对的错误
            response_cleaned_str = response_cleaned if 'response_cleaned' in locals() else 'N/A'
            logger.error(f"解析AI返回的提醒JSON失败 (分类器 v2)。用户: {user_id}, 原始响应: '{response}', 清理后: '{response_cleaned_str}', 错误: {json_e}")
            error_prompt = f"用户想设置提醒（原始请求可能是 '{message_content}'），但我好像没完全理解时间或者内容，解析的时候出错了 ({type(json_e).__name__})。请用你的语气抱歉地告诉用户没听懂，并请他们换种方式说，比如'30分钟后提醒我...'或'每天下午3点叫我...'。"
            fallback = "抱歉呀，我好像没太明白你的意思，设置提醒失败了。能麻烦你换种方式再说一遍吗？比如 '30分钟后提醒我...' 或者 '每天下午3点叫我...' 这种。"
            send_error_reply(user_id, error_prompt, fallback, f"JSON解析失败 ({type(json_e).__name__})")
            return False

    except Exception as e:
        # 捕获此函数中其他所有未预料的错误
        logger.error(f"处理用户 {user_id} 的提醒请求 '{message_content}' 时发生未预料的错误 (分类器 v2): {str(e)}", exc_info=True)
        error_prompt = f"在处理用户设置提醒的请求（可能是 '{message_content}'）时，发生了一个我没预料到的内部错误（{type(e).__name__}）。请用你的语气向用户表达歉意，说明暂时无法完成设置，并建议他们稍后再试。"
        fallback = "哎呀，好像内部出了点小问题，暂时没法帮你设置提醒了，非常抱歉！要不稍等一下再试试看？"
        send_error_reply(user_id, error_prompt, fallback, f"通用处理错误 ({type(e).__name__})")
        return False

# 提醒解析工具已迁至 wechatbot/reminders.py（本行由重构脚本插入）
from wechatbot.reminders import extract_last_json_or_null, format_delay_approx, get_random_wait_time


# 已迁至 wechatbot/memory.py

def send_confirmation_reply(user_id, confirmation_prompt, log_context, fallback_message):
    """使用 AI 生成并发送提醒设置成功的确认消息，包含备用消息逻辑。"""
    logger.debug(f"准备发送给 AI 用于生成确认消息的提示词（部分）: {confirmation_prompt[:250]}...")
    try:
        # 调用 AI 生成确认回复，存储上下文
        confirmation_msg = get_deepseek_response(confirmation_prompt, user_id=user_id, store_context=True)
        logger.info(f"已为用户 {user_id} 生成提醒确认消息: {confirmation_msg[:100]}...")
        # 使用 send_reply 发送 AI 生成的确认消息
        send_reply(user_id, user_id, user_id, log_context, confirmation_msg)
        logger.info(f"已通过 send_reply 向用户 {user_id} 发送提醒确认消息。")
    except Exception as api_err:
        # 如果 AI 调用失败
        logger.error(f"调用API为用户 {user_id} 生成提醒确认消息失败: {api_err}. 将使用备用消息。")
        try:
             # 尝试使用 send_reply 发送预设的备用确认消息
             send_reply(user_id, user_id, user_id, f"{log_context} [备用确认]", fallback_message, is_system_message=True)
        except Exception as send_fallback_err:
             # 如果连发送备用消息都失败了，记录严重错误
             logger.critical(f"发送备用确认消息也失败 ({log_context}): {send_fallback_err}")
    
def trigger_reminder(user_id, timer_id, reminder_message):
    """当短期提醒到期时由 threading.Timer 调用的函数。"""
    global is_sending_message

    timer_key = (user_id, timer_id)
    logger.info(f"触发【短期】提醒 (ID: {timer_id})，用户 {user_id}，内容: {reminder_message}")

    # 从活动计时器列表中移除 (短期提醒)
    with timer_lock:
        if timer_key in active_timers:
            del active_timers[timer_key]
        else:
             logger.warning(f"触发时未在 active_timers 中找到短期计时器键 {timer_key}。")

    if is_quiet_time() and not ALLOW_REMINDERS_IN_QUIET_TIME:
        logger.info(f"当前为安静时间：抑制【短期】提醒 (ID: {timer_id})，用户 {user_id}。")
        return

    try:
        # 创建提醒前缀，让AI知道这是一个提醒触发
        reminder_prefix = f"提醒触发：{reminder_message}"
        
        # 将提醒消息添加到用户的消息队列，而不是直接调用API
        current_time_str = datetime.now().strftime("%Y-%m-%d %A %H:%M:%S")
        formatted_message = f"[{current_time_str}] {reminder_prefix}"

        enqueue_user_message(user_id, formatted_message, sender_name=user_id)

        logger.info(f"已将提醒消息 '{reminder_message}' 添加到用户 {user_id} 的消息队列，用以执行联网检查流程")

        # 可选：如果仍需语音通话功能，保留这部分
        if get_dynamic_config('USE_VOICE_CALL_FOR_REMINDERS', USE_VOICE_CALL_FOR_REMINDERS):
            try:
                wx.VoiceCall(user_id)
                logger.info(f"通过语音通话提醒用户 {user_id} (短期提醒)。")
            except Exception as voice_err:
                logger.error(f"语音通话提醒失败 (短期提醒)，用户 {user_id}: {voice_err}")

    except Exception as e:
        logger.error(f"处理【短期】提醒失败 (ID: {timer_id})，用户 {user_id}: {str(e)}", exc_info=True)
        # 即使出错，也不再使用原来的直接发送备用消息方法
        # 而是尽可能添加到队列
        try:
            fallback_msg = f"[{datetime.now().strftime('%Y-%m-%d %A %H:%M:%S')}] 提醒时间到：{reminder_message}"
            enqueue_user_message(user_id, fallback_msg, sender_name=user_id)
            logger.info(f"已将备用提醒消息添加到用户 {user_id} 的消息队列")
        except Exception as fallback_e:
            logger.error(f"添加提醒备用消息到队列失败，用户 {user_id}: {fallback_e}")


# 已迁至 wechatbot/memory.py

def load_recurring_reminders():
    """从 JSON 文件加载重复和长期一次性提醒到内存中。"""
    global recurring_reminders
    reminders_loaded = []
    try:
        if os.path.exists(RECURRING_REMINDERS_FILE):
            with open(RECURRING_REMINDERS_FILE, 'r', encoding='utf-8') as f:
                loaded_data = json.load(f)
                if isinstance(loaded_data, list):
                    valid_reminders_count = 0
                    now = datetime.now() # 获取当前时间用于检查一次性提醒是否已过期
                    for item in loaded_data:
                        # 基本结构验证
                        if not (isinstance(item, dict) and
                                'reminder_type' in item and
                                'user_id' in item and
                                'content' in item):
                            logger.warning(f"跳过无效格式的提醒项: {item}")
                            continue

                        user_id = item.get('user_id')
                        reminder_type = item.get('reminder_type')
                        content = item.get('content')

                        # 用户有效性检查
                        if user_id not in user_names:
                             logger.warning(f"跳过未在监听列表中的用户提醒: {user_id}")
                             continue

                        # 类型特定验证
                        is_valid = False
                        if reminder_type == 'recurring':
                            time_str = item.get('time_str')
                            if time_str:
                                try:
                                    datetime.strptime(time_str, '%H:%M')
                                    is_valid = True
                                except ValueError:
                                    logger.warning(f"跳过无效时间格式的重复提醒: {item}")
                            else:
                                logger.warning(f"跳过缺少 time_str 的重复提醒: {item}")
                        elif reminder_type == 'one-off':
                            target_datetime_str = item.get('target_datetime_str')
                            if target_datetime_str:
                                try:
                                    target_dt = datetime.strptime(target_datetime_str, '%Y-%m-%d %H:%M')
                                    # 只加载未过期的一次性提醒
                                    if target_dt > now:
                                        is_valid = True
                                    else:
                                        logger.info(f"跳过已过期的一次性提醒: {item}")
                                except ValueError:
                                    logger.warning(f"跳过无效日期时间格式的一次性提醒: {item}")
                            else:
                                logger.warning(f"跳过缺少 target_datetime_str 的一次性提醒: {item}")
                        else:
                            logger.warning(f"跳过未知 reminder_type 的提醒: {item}")

                        if is_valid:
                            reminders_loaded.append(item)
                            valid_reminders_count += 1

                    # 使用锁安全地更新全局列表
                    with recurring_reminder_lock:
                        recurring_reminders = reminders_loaded
                    logger.info(f"成功从 {RECURRING_REMINDERS_FILE} 加载 {valid_reminders_count} 条有效提醒。")
                else:
                    logger.error(f"{RECURRING_REMINDERS_FILE} 文件内容不是有效的列表格式。将初始化为空列表。")
                    with recurring_reminder_lock:
                        recurring_reminders = []
        else:
            logger.info(f"{RECURRING_REMINDERS_FILE} 文件未找到。将以无提醒状态启动。")
            with recurring_reminder_lock:
                recurring_reminders = []
    except json.JSONDecodeError:
        logger.error(f"解析 {RECURRING_REMINDERS_FILE} 文件 JSON 失败。将初始化为空列表。")
        with recurring_reminder_lock:
            recurring_reminders = []
    except Exception as e:
        logger.error(f"加载提醒失败: {str(e)}", exc_info=True)
        with recurring_reminder_lock:
            recurring_reminders = [] # 确保出错时列表也被初始化

def save_recurring_reminders():
    """将内存中的当前提醒列表（重复和长期一次性）保存到 JSON 文件。"""
    global recurring_reminders
    with recurring_reminder_lock: # 获取锁保证线程安全
        temp_file_path = RECURRING_REMINDERS_FILE + ".tmp"
        # 创建要保存的列表副本，以防在写入时列表被其他线程修改
        reminders_to_save = list(recurring_reminders)
        try:
            with open(temp_file_path, 'w', encoding='utf-8') as f:
                json.dump(reminders_to_save, f, ensure_ascii=False, indent=4)
            shutil.move(temp_file_path, RECURRING_REMINDERS_FILE)
            logger.info(f"成功将 {len(reminders_to_save)} 条提醒保存到 {RECURRING_REMINDERS_FILE}")
        except Exception as e:
            logger.error(f"保存提醒失败: {str(e)}", exc_info=True)
            if os.path.exists(temp_file_path):
                try:
                    os.remove(temp_file_path)
                except OSError:
                    pass

def recurring_reminder_checker():
    """后台线程函数，每分钟检查是否有到期的重复或长期一次性提醒。"""
    last_checked_minute_str = None # 记录上次检查的 YYYY-MM-DD HH:MM
    while True:
        try:
            now = datetime.now()
            # 需要精确到分钟进行匹配
            current_datetime_minute_str = now.strftime("%Y-%m-%d %H:%M")
            current_time_minute_str = now.strftime("%H:%M") # 仅用于匹配每日重复

            # 仅当分钟数变化时才执行检查
            if current_datetime_minute_str != last_checked_minute_str:
                reminders_to_trigger_now = []
                reminders_to_remove_indices = [] # 记录需要删除的一次性提醒的索引

                # 在锁保护下读取当前的提醒列表副本
                with recurring_reminder_lock:
                    current_reminders_copy = list(recurring_reminders) # 创建副本

                for index, reminder in enumerate(current_reminders_copy):
                    reminder_type = reminder.get('reminder_type')
                    user_id = reminder.get('user_id')
                    content = reminder.get('content')
                    should_trigger = False

                    if reminder_type == 'recurring':
                        # 检查每日重复提醒 (HH:MM)
                        if reminder.get('time_str') == current_time_minute_str:
                            should_trigger = True
                            logger.info(f"匹配到每日重复提醒: 用户 {user_id}, 时间 {current_time_minute_str}, 内容: {content}")
                    elif reminder_type == 'one-off':
                        # 检查长期一次性提醒 (YYYY-MM-DD HH:MM)
                        if reminder.get('target_datetime_str') == current_datetime_minute_str:
                            should_trigger = True
                            # 标记此一次性提醒以便稍后删除
                            reminders_to_remove_indices.append(index)
                            logger.info(f"匹配到长期一次性提醒: 用户 {user_id}, 时间 {current_datetime_minute_str}, 内容: {content}")

                    if should_trigger:
                        reminders_to_trigger_now.append(reminder.copy()) # 添加副本到触发列表

                # --- 触发提醒 ---
                if reminders_to_trigger_now:
                    logger.info(f"当前时间 {current_datetime_minute_str}，发现 {len(reminders_to_trigger_now)} 条到期的提醒。")
                    if is_quiet_time() and not ALLOW_REMINDERS_IN_QUIET_TIME:
                        logger.info(f"处于安静时间，将抑制 {len(reminders_to_trigger_now)} 条提醒。")
                    else:
                        for reminder in reminders_to_trigger_now:
                            user_id = reminder['user_id']
                            content = reminder['content']
                            reminder_type = reminder['reminder_type'] # 获取类型用于日志和提示
                            logger.info(f"正在为用户 {user_id} 触发【{reminder_type}】提醒：{content}")

                            # 修改：不再直接调用API，而是将提醒添加到消息队列
                            try:
                                # 构造提醒消息前缀
                                if reminder_type == 'recurring':
                                    prefix = f"每日提醒：{content}"
                                else: # one-off
                                    prefix = f"一次性提醒：{content}"

                                # 将提醒添加到用户的消息队列
                                formatted_message = f"[{now.strftime('%Y-%m-%d %A %H:%M:%S')}] {prefix}"

                                enqueue_user_message(user_id, formatted_message, sender_name=user_id)

                                logger.info(f"已将{reminder_type}提醒 '{content}' 添加到用户 {user_id} 的消息队列，用以执行联网检查流程")

                                # 保留语音通话功能（如果启用）
                                if get_dynamic_config('USE_VOICE_CALL_FOR_REMINDERS', USE_VOICE_CALL_FOR_REMINDERS):
                                    try:
                                        wx.VoiceCall(user_id)
                                        logger.info(f"通过语音通话提醒用户 {user_id} ({reminder_type}提醒)。")
                                    except Exception as voice_err:
                                        logger.error(f"语音通话提醒失败 ({reminder_type}提醒)，用户 {user_id}: {voice_err}")

                            except Exception as trigger_err:
                                logger.error(f"将提醒添加到消息队列失败，用户 {user_id}，提醒：{content}：{trigger_err}")

                # --- 删除已触发的一次性提醒 ---
                if reminders_to_remove_indices:
                    logger.info(f"准备从列表中删除 {len(reminders_to_remove_indices)} 条已触发的一次性提醒。")
                    something_removed = False
                    with recurring_reminder_lock:
                        # 从后往前删除，避免索引错乱
                        indices_to_delete_sorted = sorted(reminders_to_remove_indices, reverse=True)
                        original_length = len(recurring_reminders)
                        for index in indices_to_delete_sorted:
                            # 再次检查索引是否有效（理论上应该总是有效）
                            if 0 <= index < len(recurring_reminders):
                                removed_item = recurring_reminders.pop(index)
                                logger.debug(f"已从内存列表中删除索引 {index} 的一次性提醒: {removed_item.get('content')}")
                                something_removed = True
                            else:
                                logger.warning(f"尝试删除索引 {index} 时发现其无效（当前列表长度 {len(recurring_reminders)}）。")

                        if something_removed:
                            # 只有实际删除了内容才保存文件
                            logger.info(f"已从内存中删除 {original_length - len(recurring_reminders)} 条一次性提醒，正在保存更新后的列表...")
                            save_recurring_reminders() # 保存更新后的列表
                        else:
                            logger.info("没有实际删除任何一次性提醒（可能索引无效或列表已空）。")

                # 更新上次检查的分钟数
                last_checked_minute_str = current_datetime_minute_str

            # 休眠，接近一分钟检查一次
            time.sleep(58)

        except Exception as e:
            logger.error(f"提醒检查器循环出错: {str(e)}", exc_info=True)
            time.sleep(60) # 出错后等待时间稍长

# --- 检测是否需要联网搜索的函数 ---
def needs_online_search(message: str, user_id: str) -> Optional[str]:
    """
    使用主 AI 判断用户消息是否需要联网搜索，并返回需要搜索的内容。

    参数:
        message (str): 用户的消息。
        user_id (str): 用户标识符 (用于日志)。

    返回:
        Optional[str]: 如果需要联网搜索，返回需要搜索的内容；否则返回 None。
    """
    if not ENABLE_ONLINE_API:  # 如果全局禁用，直接返回 None
        return None

    # 构建用于检测的提示词：把固定背景（如所在地）一并告诉检测模型，
    # 并要求它给出可直接搜索的具体关键词，避免输出“用户所在地”这类占位词。
    fixed_context = (ONLINE_FIXED_PROMPT or "").strip()
    fixed_context_line = f"固定背景信息：{fixed_context}\n" if fixed_context else ""
    current_time_line = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    detection_prompt = f"""
请判断以下用户消息是否明确需要查询当前、实时或非常具体的外部信息（例如：{SEARCH_DETECTION_PROMPT}）。
当前时间：{current_time_line}
{fixed_context_line}用户消息："{message}"

如果需要联网搜索，请回答 "需要联网"，并在下一行提供可以直接提交给搜索引擎的具体检索词：
- 必须写出具体的地点、对象或事件等关键词；
- 涉及“今天/现在/当地/这里”等相对信息时，结合上面的固定背景信息和当前时间补全；
- 不要使用“用户所在地”“所在地”“当地”“用户那里”等占位词，也不要只给日期。
如果不需要联网搜索（例如：常规聊天、询问一般知识、历史信息、角色扮演对话等），请只回答 "不需要联网"。
请不要添加任何其他解释。
"""
    try:
        # 根据配置选择使用辅助模型或主模型
        if ENABLE_ASSISTANT_MODEL:
            logger.info(f"向辅助模型发送联网检测请求，用户: {user_id}，消息: '{message[:50]}...'")
            response = get_assistant_response(detection_prompt, f"online_detection_{user_id}")
        else:
            logger.info(f"向主 AI 发送联网检测请求，用户: {user_id}，消息: '{message[:50]}...'")
            response = get_deepseek_response(detection_prompt, user_id=f"online_detection_{user_id}", store_context=False)

        cleaned_response = (response or "").strip()

        if ENABLE_ASSISTANT_MODEL:
            logger.info(f"辅助模型联网检测响应: '{cleaned_response[:300]}'")
        else:
            logger.info(f"主模型联网检测响应: '{cleaned_response[:300]}'")

        # 兼容不同模型的回答格式（含 Markdown、思考标签、JSON、英文 Yes/No 等）；
        # 模型回答格式异常时，带有明显时效特征的问题也会兜底尝试检索。
        search_content = parse_search_decision(cleaned_response, message)
        if search_content is None:
            logger.info(f"用户 {user_id} 的消息不需要联网（或无法判定为非时效问题）。")
            return None
        if search_content == message.strip():
            logger.info(f"联网检测未提取独立检索词或无法解析，使用原始消息作为检索词。用户: {user_id}")
        logger.info(f"检测到用户 {user_id} 的消息需要联网，检索词: '{search_content[:100]}'")
        return search_content

    except Exception as e:
        logger.error(f"联网检测失败，用户: {user_id}，错误: {e}", exc_info=True)
        # 检测模型临时失败时，对明显的实时问题仍按原始消息兜底检索，避免静默不联网。
        if looks_like_realtime_query(message):
            logger.warning(f"联网检测调用失败，但消息具有时效特征，回退检索原始消息。用户: {user_id}")
            return message
        return None

# 联网搜索已迁至 wechatbot/online.py（本行由重构脚本插入）
from wechatbot.online import get_online_model_response, parse_search_decision, looks_like_realtime_query

# 内存监控已迁至 wechatbot/monitor.py（本行由重构脚本插入）
from wechatbot.monitor import monitor_memory_usage

def scheduled_restart_checker():
    """
    定时检查是否需要重启程序。
    重启条件：
    1. 已达到RESTART_INTERVAL_HOURS的运行时间
    2. 在RESTART_INACTIVITY_MINUTES内没有活动，或活动结束后又等待了RESTART_INACTIVITY_MINUTES
    3. 没有正在进行的短期提醒事件
    4. 没有即将到来（5分钟内）的长期提醒或每日重复提醒事件
    """
    global program_start_time, last_received_message_timestamp # 引用全局变量

    if not ENABLE_SCHEDULED_RESTART:
        logger.info("定时重启功能已禁用。")
        return

    logger.info(f"定时重启功能已启用。重启间隔: {RESTART_INTERVAL_HOURS} 小时，不活跃期: {RESTART_INACTIVITY_MINUTES} 分钟。")

    restart_interval_seconds = RESTART_INTERVAL_HOURS * 3600
    inactivity_seconds = RESTART_INACTIVITY_MINUTES * 60

    if restart_interval_seconds <= 0:
        logger.error("重启间隔时间必须大于0，定时重启功能将不会启动。")
        return
    
    # 初始化下一次检查重启的时间点
    next_restart_time = program_start_time + restart_interval_seconds
    restart_pending = False  # 标记是否处于待重启状态（已达到间隔时间但在等待不活跃期）

    while True:
        current_time = time.time()
        time_since_last_activity = current_time - last_received_message_timestamp
        
        # 准备重启的三个条件检查
        interval_reached = current_time >= next_restart_time or restart_pending
        inactive_enough = time_since_last_activity >= inactivity_seconds
        
        # 只有在准备重启时才检查提醒事件，避免不必要的检查
        if interval_reached and inactive_enough:
            # 检查是否有正在进行的短期提醒
            has_active_short_reminders = False
            with timer_lock:
                if active_timers:
                    logger.info(f"当前有 {len(active_timers)} 个短期提醒进行中，等待它们完成后再重启。")
                    has_active_short_reminders = True
            
            # 检查是否有即将到来的提醒（5分钟内）
            has_upcoming_reminders = False
            now = datetime.now()
            five_min_later = now + dt.timedelta(minutes=5)
            
            with recurring_reminder_lock:
                for reminder in recurring_reminders:
                    target_dt = None
                    
                    # 处理长期一次性提醒
                    if reminder.get('reminder_type') == 'one-off':
                        try:
                            target_dt = datetime.strptime(reminder.get('target_datetime_str'), '%Y-%m-%d %H:%M')
                        except (ValueError, TypeError):
                            continue
                    
                    # 处理每日重复提醒 - 需要结合当前日期计算今天的触发时间
                    elif reminder.get('reminder_type') == 'recurring':
                        try:
                            time_str = reminder.get('time_str')
                            if time_str:
                                # 解析时间字符串获取小时和分钟
                                reminder_time = datetime.strptime(time_str, '%H:%M').time()
                                # 结合当前日期构建完整的目标时间
                                target_dt = datetime.combine(now.date(), reminder_time)
                                
                                # 如果今天的触发时间已过，检查明天的触发时间是否在5分钟内
                                # (极少情况：如果定时检查恰好在23:55-00:00之间，且有0:00-0:05的提醒)
                                if target_dt < now:
                                    target_dt = datetime.combine(now.date() + dt.timedelta(days=1), reminder_time)
                        except (ValueError, TypeError):
                            continue
                    
                    # 检查目标时间是否在5分钟内
                    if target_dt and now <= target_dt <= five_min_later:
                        reminder_type = "长期一次性" if reminder.get('reminder_type') == 'one-off' else "每日重复"
                        display_time = target_dt.strftime('%Y-%m-%d %H:%M') if reminder.get('reminder_type') == 'one-off' else target_dt.strftime('%H:%M')
                        logger.info(f"检测到5分钟内即将执行的{reminder_type}提醒，延迟重启。提醒时间: {display_time}")
                        has_upcoming_reminders = True
                        break
            
            # 如果没有提醒阻碍，则可以重启
            if not has_active_short_reminders and not has_upcoming_reminders:
                logger.warning(f"满足重启条件：已运行约 {(current_time - program_start_time)/3600:.2f} 小时，已持续 {time_since_last_activity/60:.1f} 分钟无活动，且没有即将执行的提醒。准备重启程序...")
                try:
                    # --- 执行重启前的清理操作 ---
                    logger.info("定时重启前：保存聊天上下文...")
                    with queue_lock:
                        save_chat_contexts()
                    
                    # 保存用户计时器状态
                    if get_dynamic_config('ENABLE_AUTO_MESSAGE', ENABLE_AUTO_MESSAGE):
                        logger.info("定时重启前：保存用户计时器状态...")
                        save_user_timers()
                    
                    if ENABLE_REMINDERS:
                        logger.info("定时重启前：保存提醒列表...")
                        with recurring_reminder_lock:
                            save_recurring_reminders()
                    
                    # 关闭异步HTTP日志处理器
                    _handler = get_http_handler()
                    if isinstance(_handler, AsyncHTTPHandler):
                        logger.info("定时重启前：关闭异步HTTP日志处理器...")
                        _handler.close()
                    
                    logger.info("定时重启前：执行最终临时文件清理...")
                    clean_up_temp_files()
                    
                    logger.info("正在执行重启...")
                    # 替换当前进程为新启动的 Python 脚本实例
                    os.execv(sys.executable, ['python'] + sys.argv)
                except Exception as e:
                    logger.error(f"执行重启操作时发生错误: {e}", exc_info=True)
                    # 如果重启失败，推迟下一次检查，避免短时间内连续尝试
                    restart_pending = False
                    next_restart_time = current_time + restart_interval_seconds 
                    logger.info(f"重启失败，下一次重启检查时间推迟到: {datetime.fromtimestamp(next_restart_time).strftime('%Y-%m-%d %H:%M:%S')}")
            elif has_upcoming_reminders:
                # 有提醒即将执行，延长10分钟后再检查
                logger.info(f"由于5分钟内有提醒将执行，延长重启时间10分钟。")
                next_restart_time = current_time + 600  # 延长10分钟
                restart_pending = True  # 保持待重启状态
            else:
                # 有短期提醒正在进行，稍后再检查
                logger.info(f"由于有短期提醒正在进行，将在下一轮检查是否可以重启。")
                restart_pending = True  # 保持待重启状态
        elif interval_reached and not inactive_enough:
            # 已达到间隔时间但最近有活动，设置待重启状态
            if not restart_pending:
                logger.info(f"已达到重启间隔({RESTART_INTERVAL_HOURS}小时)，但最近 {time_since_last_activity/60:.1f} 分钟内有活动，将在 {RESTART_INACTIVITY_MINUTES} 分钟无活动后重启。")
                restart_pending = True
            # 不更新next_restart_time，因为我们现在是等待不活跃期
        elif current_time >= next_restart_time and not restart_pending:
            # 第一次达到重启时间点
            logger.info(f"已达到计划重启检查点 ({RESTART_INTERVAL_HOURS}小时)。距离上次活动: {time_since_last_activity/60:.1f}分钟 (不活跃阈值: {RESTART_INACTIVITY_MINUTES}分钟)。")
            restart_pending = True  # 进入待重启状态
        
        # 每分钟检查一次条件
        time.sleep(60)

# 心跳上报已迁至 wechatbot/heartbeat.py（本行由重构脚本插入）
from wechatbot.heartbeat import send_heartbeat, heartbeat_thread_func

# 保存用户计时器状态的函数
def save_user_timers():
    """将用户计时器状态保存到文件"""
    temp_file_path = USER_TIMERS_FILE + ".tmp"
    try:
        timer_data = {
            'user_timers': dict(user_timers),
            'user_wait_times': dict(user_wait_times)
        }
        with open(temp_file_path, 'w', encoding='utf-8') as f:
            json.dump(timer_data, f, ensure_ascii=False, indent=4)
        shutil.move(temp_file_path, USER_TIMERS_FILE)
        logger.info(f"用户计时器状态已保存到 {USER_TIMERS_FILE}")
    except Exception as e:
        logger.error(f"保存用户计时器状态失败: {e}", exc_info=True)
        if os.path.exists(temp_file_path):
            try:
                os.remove(temp_file_path)
            except OSError:
                pass

# 加载用户计时器状态的函数
def load_user_timers():
    """从文件加载用户计时器状态"""
    global user_timers, user_wait_times
    try:
        if os.path.exists(USER_TIMERS_FILE):
            with open(USER_TIMERS_FILE, 'r', encoding='utf-8') as f:
                timer_data = json.load(f)
                if isinstance(timer_data, dict):
                    loaded_user_timers = timer_data.get('user_timers', {})
                    loaded_user_wait_times = timer_data.get('user_wait_times', {})
                    
                    # 验证并恢复有效的计时器状态
                    restored_count = 0
                    for user in user_names:
                        if (user in loaded_user_timers and user in loaded_user_wait_times and
                            isinstance(loaded_user_timers[user], (int, float)) and
                            isinstance(loaded_user_wait_times[user], (int, float))):
                            user_timers[user] = loaded_user_timers[user]
                            user_wait_times[user] = loaded_user_wait_times[user]
                            restored_count += 1
                            logger.debug(f"已恢复用户 {user} 的计时器状态")
                        else:
                            # 如果没有保存的状态或状态无效，则初始化
                            reset_user_timer(user)
                            logger.debug(f"为用户 {user} 重新初始化计时器状态")
                    
                    logger.info(f"成功从 {USER_TIMERS_FILE} 恢复 {restored_count} 个用户的计时器状态")
                else:
                    logger.warning(f"{USER_TIMERS_FILE} 文件格式不正确，将重新初始化所有计时器")
                    initialize_all_user_timers()
        else:
            logger.info(f"{USER_TIMERS_FILE} 未找到，将初始化所有用户计时器")
            initialize_all_user_timers()
    except json.JSONDecodeError:
        logger.error(f"解析 {USER_TIMERS_FILE} 失败，将重新初始化所有计时器")
        initialize_all_user_timers()
    except Exception as e:
        logger.error(f"加载用户计时器状态失败: {e}", exc_info=True)
        initialize_all_user_timers()

def initialize_all_user_timers():
    """初始化所有用户的计时器"""
    for user in user_names:
        reset_user_timer(user)
    logger.info("所有用户计时器已重新初始化")


def main():
    try:
        # --- 启动前检查 ---
        logger.info("\033[32m进行启动前检查...\033[0m")

        # 基础配置校验（避免配置错误导致启动后运行期崩溃）
        if not LISTEN_LIST:
            logger.error("\033[31m错误：LISTEN_LIST 为空，请在配置中填写要监听的微信昵称！\033[0m")
            exit(1)
        if not DEEPSEEK_API_KEY or not DEEPSEEK_BASE_URL:
            logger.error("\033[31m错误：DEEPSEEK_API_KEY 或 DEEPSEEK_BASE_URL 未配置！\033[0m")
            exit(1)
        try:
            int(PORT)
        except (TypeError, ValueError):
            logger.error(f"\033[31m错误：PORT 配置无效: {PORT!r}，必须是数字！\033[0m")
            exit(1)
        # 安静时间格式校验（parse_time 已有兜底，此处仅警告）
        try:
            datetime.strptime(str(QUIET_TIME_START), "%H:%M")
            datetime.strptime(str(QUIET_TIME_END), "%H:%M")
        except ValueError:
            logger.warning(f"配置项 QUIET_TIME_START/END 格式不正确（当前: {QUIET_TIME_START} / {QUIET_TIME_END}），已回退为全天可用。")

        # 预检查所有用户prompt文件
        for user in user_names:
            prompt_file = prompt_mapping.get(user, user)
            prompt_path = os.path.join(root_dir, 'prompts', f'{prompt_file}.md')
            if not os.path.exists(prompt_path):
                raise FileNotFoundError(f"用户 {user} 的prompt文件 {prompt_file}.md 不存在")

        # 确保临时目录存在
        memory_temp_dir = os.path.join(root_dir, MEMORY_TEMP_DIR)
        os.makedirs(memory_temp_dir, exist_ok=True)
        
        # 确保核心记忆目录存在（当启用单独文件存储时使用）
        core_memory_dir = os.path.join(root_dir, CORE_MEMORY_DIR)
        os.makedirs(core_memory_dir, exist_ok=True)

        # 加载聊天上下文
        logger.info("正在加载聊天上下文...")
        load_chat_contexts() # 调用加载函数

        if ENABLE_REMINDERS:
             logger.info("提醒功能已启用。")
             # 加载已保存的提醒 (包括重复和长期一次性)
             load_recurring_reminders()
             if not isinstance(ALLOW_REMINDERS_IN_QUIET_TIME, bool):
                  logger.warning("配置项 ALLOW_REMINDERS_IN_QUIET_TIME 的值不是布尔类型 (True/False)，可能导致意外行为。")
        else:
            logger.info("提醒功能已禁用 (所有类型提醒将无法使用)。")

        # --- 初始化 ---
        logger.info("\033[32m初始化微信接口和清理临时文件...\033[0m")
        clean_up_temp_files()
        # global wx
        # try:
        #     wx = WeChat()
        #     wx.Show()
        # except:
        #     logger.error(f"\033[31m无法初始化微信接口，请确保您安装的是微信4.1.2及以上版本(实测4.1.7可用)，并且已经登录！\033[0m")
        #     exit(1)

        for user_name in user_names:
            if user_name == ROBOT_WX_NAME:
                logger.error(f"\033[31m您填写的用户列表中包含自己登录的微信昵称，请删除后再试！\033[0m")
                exit(1)
            ListenChat = wx.AddListenChat(nickname=user_name, callback=message_listener)
            if ListenChat:
                logger.info(f"成功添加监听用户{ListenChat}")
            else:
                logger.error(f"\033[31m添加监听用户{user_name}失败，请确保您在用户列表填写的微信昵称/备注与实际完全匹配，并且不要包含表情符号和特殊符号，注意填写的不是自己登录的微信昵称!\033[0m")
                exit(1)
        logger.info("监听用户添加完成")
        
        # 初始化所有用户的自动消息计时器 - 总是初始化，以便功能开启时立即可用
        logger.info("正在加载用户自动消息计时器状态...")
        load_user_timers()  # 替换原来的初始化代码
        logger.info("用户自动消息计时器状态加载完成。")
        
        # 初始化群聊类型缓存
        if IGNORE_GROUP_CHAT_FOR_AUTO_MESSAGE:
            logger.info("主动消息群聊忽略功能已启用，正在初始化群聊类型缓存...")
            update_group_chat_cache()
            logger.info("群聊类型缓存初始化完成。")
        else:
            logger.info("主动消息群聊忽略功能已禁用。")

        # --- 启动窗口保活线程 ---
        logger.info("\033[32m启动窗口保活线程...\033[0m")
        listener_thread = threading.Thread(target=keep_alive, args=(wx, user_names, message_listener), name="keep_alive")
        listener_thread.daemon = True
        listener_thread.start()
        logger.info("消息窗口保活已启动。")

        checker_thread = threading.Thread(target=check_inactive_users, name="InactiveUserChecker")
        checker_thread.daemon = True
        checker_thread.start()
        logger.info("非活跃用户检查与消息处理线程已启动。")

         # 启动定时重启检查线程 (如果启用)
        global program_start_time, last_received_message_timestamp
        program_start_time = time.time()
        last_received_message_timestamp = time.time()
        if ENABLE_SCHEDULED_RESTART:
            restart_checker_thread = threading.Thread(target=scheduled_restart_checker, name="ScheduledRestartChecker")
            restart_checker_thread.daemon = True # 设置为守护线程，主程序退出时它也会退出
            restart_checker_thread.start()
            logger.info("定时重启检查线程已启动。")
        else:
            logger.info("定时重启功能已禁用，未启动重启检查线程。")

        if ENABLE_MEMORY:
            memory_thread = threading.Thread(target=memory_manager, name="MemoryManager")
            memory_thread.daemon = True
            memory_thread.start()
            logger.info("记忆管理线程已启动。")
        else:
             logger.info("记忆功能已禁用。")

        # 检查重复和长期一次性提醒
        if ENABLE_REMINDERS:
            reminder_checker_thread = threading.Thread(target=recurring_reminder_checker, name="ReminderChecker")
            reminder_checker_thread.daemon = True
            reminder_checker_thread.start()
            logger.info("提醒检查线程（重复和长期一次性）已启动。")

        # 自动消息 - 线程总是启动，但根据动态配置决定是否工作
        auto_message_thread = threading.Thread(target=check_user_timeouts, name="AutoMessageChecker")
        auto_message_thread.daemon = True
        auto_message_thread.start()
        current_auto_msg_status = get_dynamic_config('ENABLE_AUTO_MESSAGE', ENABLE_AUTO_MESSAGE)
        logger.info(f"主动消息检查线程已启动 (当前状态: {'启用' if current_auto_msg_status else '禁用'})。")
        
        # 启动心跳线程
        heartbeat_th = threading.Thread(target=heartbeat_thread_func, args=(FLASK_SERVER_URL_BASE, HEARTBEAT_INTERVAL), name="BotHeartbeatThread", daemon=True)
        heartbeat_th.start()

        logger.info("\033[32mBOT已成功启动并运行中...\033[0m")

        # 启动内存使用监控线程
        monitor_memory_usage_thread = threading.Thread(target=monitor_memory_usage, name="MemoryUsageMonitor")
        monitor_memory_usage_thread.daemon = True
        monitor_memory_usage_thread.start()
        logger.info("内存使用监控线程已启动。")

                # 防止系统休眠
        try:
            ES_CONTINUOUS = 0x80000000
            ES_SYSTEM_REQUIRED = 0x00000001
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
            logger.info("已设置防止系统休眠。")
        except Exception as e:
            logger.warning(f"设置防止系统休眠失败: {e}")

        wx.KeepRunning()

        while True:
            time.sleep(60)

    except FileNotFoundError as e:
        logger.critical(f"初始化失败: 缺少必要的文件或目录 - {str(e)}")
        logger.error(f"\033[31m错误：{str(e)}\033[0m")
    except Exception as e:
        logger.critical(f"主程序发生严重错误: {str(e)}", exc_info=True)
    finally:
        logger.info("程序准备退出，执行清理操作...")

        # 保存用户计时器状态（如果启用了自动消息）
        if get_dynamic_config('ENABLE_AUTO_MESSAGE', ENABLE_AUTO_MESSAGE):
            logger.info("程序退出前：保存用户计时器状态...")
            save_user_timers()

        # 取消活动的短期一次性提醒定时器
        with timer_lock:
            if active_timers:
                 logger.info(f"正在取消 {len(active_timers)} 个活动的短期一次性提醒定时器...")
                 cancelled_count = 0
                 # 使用 list(active_timers.items()) 创建副本进行迭代
                 for timer_key, timer in list(active_timers.items()):
                     try:
                         timer.cancel()
                         cancelled_count += 1
                     except Exception as cancel_err:
                         logger.warning(f"取消短期定时器 {timer_key} 时出错: {cancel_err}")
                 active_timers.clear()
                 logger.info(f"已取消 {cancelled_count} 个短期一次性定时器。")
            else:
                 logger.info("没有活动的短期一次性提醒定时器需要取消。")

        _handler = get_http_handler()
        if isinstance(_handler, AsyncHTTPHandler):
            logger.info("正在关闭异步HTTP日志处理器...")
            try:
                 _handler.close()
                 logger.info("异步HTTP日志处理器已关闭。")
            except Exception as log_close_err:
                 logger.error(f"关闭异步日志处理器时出错: {log_close_err}")


        # 恢复系统休眠设置
        try:
            ES_CONTINUOUS = 0x80000000
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            logger.info("已恢复系统休眠设置。")
        except Exception as e:
            logger.warning(f"恢复系统休眠设置失败: {e}")

        logger.info("执行最终临时文件清理...")
        clean_up_temp_files()
        logger.info("程序退出。")

if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        logger.info("接收到用户中断信号 (Ctrl+C)，程序将退出。")
    except Exception as e:
        logger.error(f"程序启动或运行期间发生未捕获的顶层异常: {str(e)}", exc_info=True)
        print(f"FALLBACK LOG: {datetime.now()} - CRITICAL ERROR - {str(e)}")
