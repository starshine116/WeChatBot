# -*- coding: utf-8 -*-
"""提醒功能（从 bot.py 抽出）

已迁入：
    extract_last_json_or_null —— 取模型回复里最后一个 JSON
    format_delay_approx       —— 把秒数格式化成人类可读延迟
    get_random_wait_time      —— 主动消息的随机等待时长

尚未迁入（依赖 ai_client/memory/pipeline，且 pipeline<->reminders 双向依赖）：
    try_parse_and_set_reminder / trigger_reminder / load_recurring_reminders /
    save_recurring_reminders / recurring_reminder_checker"""

from typing import Optional
import json
import random
import re

import config as _config

# ── config 键：导入期快照（与 bot.py 的 `from config import *` 等价）──────────
# 说明：bot.py 是在导入期把 config 的属性快照成本模块全局；WebUI 改写 config.py
#       文件并不会刷新该快照。这里保持同样的语义，迁移前后行为一致。
#       边界：若 config.py 删掉某个键，原来在调用处抛 NameError，这里会在导入期
#       抛 AttributeError（当前 config.py 具备全部键，不会触发）。
MAX_COUNTDOWN_HOURS = _config.MAX_COUNTDOWN_HOURS
MIN_COUNTDOWN_HOURS = _config.MIN_COUNTDOWN_HOURS

__all__ = ["extract_last_json_or_null", "format_delay_approx", "get_random_wait_time"]


def extract_last_json_or_null(ai_response_text: str) -> Optional[str]:
    """
    从AI的原始响应文本中清理并提取最后一个有效的JSON对象字符串或字面量 "null"。

    Args:
        ai_response_text: AI返回的原始文本。

    Returns:
        如果找到有效的JSON对象，则返回其字符串形式。
        如果AI明确返回 "null" (清理后)，则返回字符串 "null"。
        如果没有找到有效的JSON或 "null"，则返回 None。
    """
    if ai_response_text is None:
        return None

    # 步骤 1: 移除常见的Markdown代码块标记，并去除首尾空格
    # 这个正则表达式会移除 ```json\n, ```json, \n```, ```
    processed_text = re.sub(r"```json\n?|\n?```", "", ai_response_text).strip()

    # 步骤 2: 检查清理后的文本是否完全是 "null" (不区分大小写)
    # 这是AI指示非提醒请求的明确信号
    if processed_text.lower() == 'null':
        return "null" # 返回字面量字符串 "null"

    # 步骤 3: 查找所有看起来像JSON对象的子字符串
    # re.DOTALL 使得 '.' 可以匹配换行符
    # 这个正则表达式会找到所有以 '{' 开头并以 '}' 结尾的非重叠子串
    json_candidates = re.findall(r'\{.*?\}', processed_text, re.DOTALL)

    if not json_candidates:
        # 没有找到任何类似JSON的结构，并且它也不是 "null"
        return None

    # 步骤 4: 从后往前尝试解析每个候选JSON字符串
    for candidate_str in reversed(json_candidates):
        try:
            # 尝试解析以验证它是否是有效的JSON
            json.loads(candidate_str)
            # 如果成功解析，说明这是最后一个有效的JSON对象字符串
            return candidate_str
        except json.JSONDecodeError:
            # 解析失败，继续尝试前一个候选者
            continue

    # 如果所有候选者都解析失败
    return None


def format_delay_approx(delay_seconds, target_dt):
    """将延迟秒数格式化为用户友好的大致时间描述。"""
    if delay_seconds < 60:
        # 少于1分钟，显示秒
        return f"大约 {int(delay_seconds)} 秒后"
    elif delay_seconds < 3600:
        # 少于1小时，显示分钟
        return f"大约 {int(delay_seconds / 60)} 分钟后"
    elif delay_seconds < 86400:
        # 少于1天，显示小时和分钟
        hours = int(delay_seconds / 3600)
        minutes = int((delay_seconds % 3600) / 60)
        # 如果分钟数为0，则只显示小时
        return f"大约 {hours} 小时" + (f" {minutes} 分钟后" if minutes > 0 else "后")
    else:
        # 超过1天，显示天数和目标日期时间
        days = int(delay_seconds / 86400)
        # 使用中文日期时间格式
        return f"大约 {days} 天后 ({target_dt.strftime('%Y年%m月%d日 %H:%M')}左右)"


def get_random_wait_time():
    return random.uniform(MIN_COUNTDOWN_HOURS, MAX_COUNTDOWN_HOURS) * 3600  # 转换为秒
