# -*- coding: utf-8 -*-
"""
动态配置访问（从 bot.py 抽出）

原实现放在 bot.py 里，靠运行时正则解析 config.py 拿最新值 ——
这是 WebUI「改完配置无需重启」的机制，必须原样保留语义。

两个函数：
    get_dynamic_config(key, default)   —— 从 config.py 文本里读最新值
    update_config_boolean(key, value)  —— 就地改写 config.py 里的布尔项

与 bot.py 原版的唯一差别：
    原来 update_config_boolean 用 `globals()[key] = bool(value)` 更新**本模块**的全局。
    抽出后，被更新的全局现在归属 runtime 模块，所以改为更新 runtime 的命名空间。
    同时仍会尝试更新 bot 模块（若已导入），以保持向后兼容。

注意：本模块不做 import 期 IO，所有文件读写都发生在函数调用时。
"""

import os
import re
import shutil
from typing import Any, Optional

from .logging_setup import logger
from .runtime import root_dir

__all__ = ["get_dynamic_config", "update_config_boolean", "config_path"]


def config_path() -> str:
    """config.py 的绝对路径（与 bot.py 原实现一致：项目根目录下）。"""
    return os.path.join(root_dir, "config.py")


def get_dynamic_config(key: str, default_value: Any = None) -> Any:
    """
    动态从 config.py 文件获取最新配置值。

    保留原实现的行为：
      - 用正则匹配 `^KEY\\s*=\\s*(.+)$`，只取第一处匹配
      - 依次尝试 bool / int / float / eval / 去引号字符串
      - 任何异常都返回 default_value（绝不抛出，调用方依赖这个兜底）

    Args:
        key: 配置项名，如 'ENABLE_AUTO_MESSAGE'
        default_value: 读取失败或无该键时的返回值

    Returns:
        解析后的配置值
    """
    try:
        path = config_path()
        if not os.path.exists(path):
            return default_value

        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()

        pattern = rf"^{re.escape(key)}\s*=\s*(.+)$"
        match = re.search(pattern, content, re.M)
        if match:
            value_str = match.group(1).strip()
            # 处理常见的 Python 字面量
            if value_str.lower() in ('true', 'false'):
                return value_str.lower() == 'true'
            elif value_str.isdigit():
                return int(value_str)
            elif value_str.replace('.', '').isdigit():
                return float(value_str)
            else:
                # 尝试 eval（注意：与原实现一致，保持行为不变）
                try:
                    return eval(value_str)
                except Exception:
                    return value_str.strip("'\"")
        return default_value
    except Exception as e:
        logger.warning(f"获取动态配置 {key} 失败: {e}")
        return default_value


def update_config_boolean(key: str, value: bool) -> bool:
    """
    在 config.py 中更新布尔配置，同时更新内存变量。失败返回 False。

    本函数按 bot.py 原实现逐条保留行为（不做"优化"）：
      1. 正则 `^(KEY)\\s*=\\s*(True|False|.+)$`，全部匹配项都替换（re.subn 不带 count）
      2. **若一个都没匹配到，会追加该配置项**（而不是返回失败）
      3. 用 `<config>.tmp` + shutil.move 原子替换，避免写坏配置文件
      4. 内存同步用**转换后的** bool(value)

    与 bot.py 版本的唯一差别：
      原版 `globals()[key] = bool(value)` 更新的是 bot 模块自己的全局；
      拆分后这些全局归属 runtime 模块，因此这里优先更新 runtime，并兼容更新 bot 模块。
    """
    try:
        path = config_path()
        if not os.path.exists(path):
            logger.error(f"配置文件不存在: {path}")
            return False

        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()

        # 与原版一致：不带 count，替换所有匹配项
        pattern = rf"^({re.escape(key)}\s*=\s*)(True|False|.+)$"
        replacement = f"{key} = {str(bool(value))}"
        new_content, count = re.subn(pattern, replacement, content, flags=re.M)

        # 与原版一致：没匹配到就追加，而不是失败
        if count == 0:
            new_content = content.rstrip('\n') + f'\n\n{replacement}\n'

        # 与原版一致：临时文件 + 原子替换
        tmp_path = path + '.tmp'
        with open(tmp_path, 'w', encoding='utf-8') as f:
            f.write(new_content)
        shutil.move(tmp_path, path)

        # 内存同步（原版是 globals()[key]，此处改为 runtime 优先 + bot 兼容）
        bool_value = bool(value)
        synced = []
        try:
            from . import runtime
            if hasattr(runtime, key):
                setattr(runtime, key, bool_value)
                synced.append("runtime")
        except Exception as e:
            logger.warning(f"更新 runtime 内存配置失败 {key}: {e}")

        import sys
        bot_mod = sys.modules.get("bot")
        if bot_mod is not None and hasattr(bot_mod, key):
            try:
                setattr(bot_mod, key, bool_value)
                synced.append("bot")
            except Exception as e:
                logger.warning(f"更新 bot 内存配置失败 {key}: {e}")

        logger.info(f"已更新配置 {key} = {bool_value}（内存同步: {', '.join(synced) or '无'}）")
        return True
    except Exception as e:
        logger.error(f"更新配置 {key} 失败: {e}")
        return False
