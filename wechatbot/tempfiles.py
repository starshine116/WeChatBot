# -*- coding: utf-8 -*-
"""
临时文件清理（从 bot.py 抽出）

`clean_up_temp_files()` 删除项目根目录下的 "wxautox文件下载" 目录
（微信下载的图片/文件落在这里）。

行为注意：
    - 目录锚定到**项目根目录**（本文件的上上级），不再依赖当前工作目录。
      原实现用相对路径，从计划任务/服务启动时 cwd 可能不是项目目录，
      会表现为「清理不到临时目录」（服务器上尤其明显）。
      bot.py 启动时会把 cwd 锚定到项目根，因此两者指向同一目录，行为一致。
    - 目录不存在时只记一条 info 日志。
"""

import os
import shutil

from .logging_setup import logger

__all__ = ["clean_up_temp_files", "TEMP_DOWNLOAD_DIR_NAME"]

TEMP_DOWNLOAD_DIR_NAME = "wxautox文件下载"

# 项目根：wechatbot/ 的上一级
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def temp_download_dir() -> str:
    """返回微信下载目录的绝对路径（项目根/wxautox文件下载）。"""
    return os.path.join(_PROJECT_ROOT, TEMP_DOWNLOAD_DIR_NAME)


def clean_up_temp_files():
    target = temp_download_dir()
    if os.path.isdir(target):
        try:
            shutil.rmtree(target)
        except Exception as e:
            logger.error(f"删除目录 {target} 失败: {str(e)}")
            return
        logger.info(f"目录 {target} 已成功删除")
    else:
        logger.info(f"目录 {target} 不存在，无需删除")
