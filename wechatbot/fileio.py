# -*- coding: utf-8 -*-
"""
编码安全的文件读写工具（从 bot.py 抽出的独立模块）

本模块内容与 bot.py 中的 safe_read_file_with_encoding / safe_write_file_with_encoding
行为保持一致，区别只有一点：
    - bot.py 里直接使用全局 logger；这里使用模块自己的 logger，
      既不依赖 bot.py 的日志初始化顺序，也避免循环 import。

注意：本模块不在 import 期做任何 IO 或日志初始化。
"""

import logging
import os
import shutil
import time

__all__ = [
    "safe_read_file_with_encoding",
    "safe_write_file_with_encoding",
    "read_text_auto_encoding",
    "write_text_utf8",
]

logger = logging.getLogger(__name__)

# 与 bot.py 保持一致的探测顺序
ENCODINGS_TO_TRY = ("utf-8", "gbk", "gb2312", "latin-1", "cp1252")


def safe_read_file_with_encoding(file_path, fallback_content=""):
    """
    安全地读取文件，自动处理编码问题。

    行为与原 bot.py 版本一致：
      - 依次尝试 utf-8 / gbk / gb2312 / latin-1 / cp1252
      - 若命中非 UTF-8 编码，备份原文件并原地转换为 UTF-8
      - 全部失败则备份为 .corrupted_<ts> 并返回 fallback_content

    Args:
        file_path (str): 文件路径
        fallback_content (str): 如果所有编码都失败时返回的内容

    Returns:
        str: 文件内容
    """
    for encoding in ENCODINGS_TO_TRY:
        try:
            with open(file_path, 'r', encoding=encoding) as f:
                content = f.read()

            # 如果不是 UTF-8 编码读取成功，自动转换为 UTF-8
            if encoding != 'utf-8':
                logger.info(f"文件 {file_path} 使用 {encoding} 编码读取成功，正在转换为UTF-8")
                backup_path = f"{file_path}.bak_{int(time.time())}"
                try:
                    shutil.copy(file_path, backup_path)
                    with open(file_path, 'w', encoding='utf-8') as f:
                        f.write(content)
                    logger.info(f"已将文件转换为UTF-8编码: {file_path} (备份: {backup_path})")
                except Exception as save_err:
                    logger.error(f"转换文件编码失败: {save_err}")

            return content

        except UnicodeDecodeError:
            continue
        except Exception as e:
            logger.error(f"读取文件时发生错误: {file_path}, 编码: {encoding}, 错误: {e}")
            continue

    # 所有编码都失败，创建备份并返回备用内容
    logger.error(f"所有编码格式都无法读取文件: {file_path}")
    backup_path = f"{file_path}.corrupted_{int(time.time())}"
    try:
        shutil.copy(file_path, backup_path)
        logger.error(f"已备份损坏文件到: {backup_path}")
    except Exception as backup_err:
        logger.error(f"备份损坏文件失败: {backup_err}")

    return fallback_content


def safe_write_file_with_encoding(file_path, content, mode='w'):
    """
    安全地写入文件，自动处理编码问题。

    Args:
        file_path (str): 文件路径
        content (str): 要写入的内容
        mode (str): 写入模式，'w' 或 'a'
    """
    try:
        with open(file_path, mode, encoding='utf-8') as f:
            f.write(content)
    except UnicodeEncodeError as e:
        logger.warning(f"UTF-8编码失败，清理特殊字符: {file_path}, 错误: {e}")
        # 清理无法编码的字符
        clean_content = content.encode('utf-8', errors='ignore').decode('utf-8')
        with open(file_path, mode, encoding='utf-8') as f:
            f.write(clean_content)
        logger.info(f"已清理特殊字符并写入文件: {file_path}")


def read_text_auto_encoding(file_path, max_chars=None):
    """
    只读文本抽取：多编码探测，但 **不做原地转码、不做备份**。

    文档阅读场景不适合复用 safe_read_file_with_encoding 的副作用
    （它会改写微信下载目录里的原文件），因此这里提供无副作用的读法。

    Args:
        file_path (str): 文件路径
        max_chars (int|None): 最多读取的字符数，None 表示不限

    Returns:
        tuple[str, str]: (文本内容, 命中的编码名)；全部失败时返回 ("", "unknown")
    """
    for encoding in ENCODINGS_TO_TRY:
        try:
            with open(file_path, 'r', encoding=encoding) as f:
                content = f.read() if max_chars is None else f.read(max_chars)
            return content, encoding
        except UnicodeDecodeError:
            continue
        except Exception as e:
            logger.warning(f"读取文件失败: {file_path} (编码 {encoding}): {e}")
            continue
    return "", "unknown"


def write_text_utf8(file_path, content, mode='w'):
    """无副作用的 UTF-8 写入（不吞异常，由调用方决定如何处理）。"""
    parent = os.path.dirname(os.path.abspath(file_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(file_path, mode, encoding='utf-8') as f:
        f.write(content)
