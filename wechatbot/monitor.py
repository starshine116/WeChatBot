# -*- coding: utf-8 -*-
"""
内存使用监控（从 bot.py 抽出）

`monitor_memory_usage` 函数体**逐字搬运**，未做任何改动：
    每 600 秒读一次本进程 RSS，超过 328MB 就 gc.collect()。

依赖情况：
    只依赖 logging_setup 的 logger 与标准库（os/time/gc），
    以及函数内部延迟导入的 psutil —— 对 bot.py 零依赖、无共享状态，
    因此是本轮拆分里最安全的叶子模块（可独立单测）。

注意：本模块不做 import 期 IO、不启动线程；线程由 bot.py 启动。
"""

import os
import time

from .logging_setup import logger

__all__ = ["monitor_memory_usage"]


def monitor_memory_usage():
    try:
        import psutil
    except ImportError:
        logger.warning("未安装 psutil，内存使用监控线程已禁用（pip install psutil 可启用）。")
        return
    MEMORY_THRESHOLD = 328  # 内存使用阈值328MB
    while True:
        try:
            process = psutil.Process(os.getpid())
            memory_usage = process.memory_info().rss / 1024 / 1024  # MB
            logger.info(f"当前内存使用: {memory_usage:.2f} MB")
            if memory_usage > MEMORY_THRESHOLD:
                logger.warning(f"内存使用超过阈值 ({MEMORY_THRESHOLD} MB)，执行垃圾回收")
                import gc
                gc.collect()
        except Exception as e:
            logger.warning(f"内存监控失败: {e}")
        time.sleep(600)
