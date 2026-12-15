# -*- coding: utf-8 -*-
"""大模型调用（从 bot.py 抽出）

按「纯函数优先」分批搬迁，当前只有无状态文本后处理：
    strip_before_thought_tags —— 去掉思考标签之前的冗余输出

尚未迁入（ai_client<->memory 双向依赖，需先定注入方向）：
    get_deepseek_response / call_chat_api_with_retry /
    get_assistant_response / call_assistant_api_with_retry"""

import re

__all__ = ["strip_before_thought_tags"]


def strip_before_thought_tags(text):
    # 匹配并截取 </thought> 或 </think> 后面的内容
    if text is None:
        return None
    match = re.search(r'(?:</thought>|</think>)([\s\S]*)', text)
    if match:
        return match.group(1)
    else:
        return text
