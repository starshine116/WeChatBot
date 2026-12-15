# -*- coding: utf-8 -*-
"""
心跳上报（从 bot.py 抽出）

`send_heartbeat` / `heartbeat_thread_func` 函数体**逐字搬运**，只做了一处
等价改写：原先直接读 bot.py 的模块级常量
    FLASK_SERVER_URL_BASE = f'http://localhost:{PORT}'
    HEARTBEAT_INTERVAL = 5
改为**参数注入**（由 bot.py 在启动线程时传入同样的值）。

为什么用注入而不是在本模块 import config：
    1. 包内约束要求不直接 `from config import ...`（避免配置项在导入期被固化）；
    2. 注入后本模块对 bot.py 与 config 均为零依赖，可独立单测；
    3. 传入的是 bot.py 启动时算好的同一个值，行为与原实现完全一致。

注意：本模块不做 import 期 IO、不启动线程；线程由 bot.py 启动。
"""

import os
import time

import requests

from .logging_setup import logger

__all__ = ["send_heartbeat", "heartbeat_thread_func"]


def send_heartbeat(flask_server_url_base):
    """向Flask后端发送心跳信号，返回是否成功"""
    heartbeat_url = f"{flask_server_url_base}/bot_heartbeat"
    payload = {
        'status': 'alive',
        'pid': os.getpid() # 发送当前进程PID，方便调试
    }
    try:
        response = requests.post(heartbeat_url, json=payload, timeout=5)
        if response.status_code == 200:
            logger.debug(f"心跳发送成功至 {heartbeat_url} (PID: {os.getpid()})")
            return True
        else:
            logger.warning(f"发送心跳失败，状态码: {response.status_code} (PID: {os.getpid()})")
            return False
    except requests.exceptions.RequestException as e:
        logger.error(f"发送心跳时发生网络错误: {e} (PID: {os.getpid()})")
        return False
    except Exception as e:
        logger.error(f"发送心跳时发生未知错误: {e} (PID: {os.getpid()})")
        return False


# 心跳线程函数
def heartbeat_thread_func(flask_server_url_base, heartbeat_interval):
    """心跳线程，定期发送心跳；连续失败时拉长间隔，避免刷屏，恢复后回到正常频率"""
    logger.info(f"机器人心跳线程启动 (PID: {os.getpid()})，每 {heartbeat_interval} 秒发送一次心跳。")
    consecutive_failures = 0
    FAILURE_BACKOFF_INTERVAL = 30  # 连续失败时的间隔（秒）
    FAILURE_BACKOFF_THRESHOLD = 3  # 连续失败多少次后开始拉长间隔
    while True:
        success = send_heartbeat(flask_server_url_base)
        if success:
            consecutive_failures = 0
            time.sleep(heartbeat_interval)
        else:
            consecutive_failures += 1
            if consecutive_failures >= FAILURE_BACKOFF_THRESHOLD:
                # 后端可能未启动，降低心跳频率，减少无意义请求与日志刷屏
                time.sleep(FAILURE_BACKOFF_INTERVAL)
            else:
                time.sleep(heartbeat_interval)
