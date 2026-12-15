# -*- coding: utf-8 -*-
"""文本指令（从 bot.py 抽出）

按「纯函数优先」分批搬迁，当前只有无状态解析：
    _extract_command_from_text —— 提取以 / 开头的首行命令

尚未迁入（依赖 sender/memory/config/automsg_timer/reminders）：
    _schedule_restart / _handle_text_command_if_any
（_update_config_boolean 已随 wechatbot/config_access.py 迁走）"""

from typing import Optional

__all__ = ["_extract_command_from_text"]


def _extract_command_from_text(raw_text: str) -> Optional[str]:
    try:
        if not isinstance(raw_text, str):
            return None
        text = raw_text.strip()
        # 群聊前缀形如: [群聊消息-来自群'XXX'-发送者:YYY]:实际内容
        if text.startswith("[群聊消息-"):
            sep = "]:"
            idx = text.find(sep)
            if idx != -1:
                text = text[idx + len(sep):].strip()
        # 仅识别以'/'开头的首行
        first_line = text.splitlines()[0].strip()
        if first_line.startswith('/'):
            return first_line
        return None
    except Exception:
        return None
