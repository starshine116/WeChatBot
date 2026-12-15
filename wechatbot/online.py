# -*- coding: utf-8 -*-
"""联网搜索（从 bot.py 抽出）

已迁入：
    get_online_model_response —— 调用在线 API 做联网搜索，失败返回 None

注入说明：
    `online_client` 改为**第一个参数**（原实现读 bot.py 的模块级全局）。
    参数名与原来的全局同名，因此函数体无需任何改动；bot.py 在调用处把它自己的
    online_client 传进来（该对象只在导入期赋值一次，运行期不再改写），行为等价。
"""

from datetime import datetime
from typing import Optional

from .logging_setup import logger

import config as _config

# ── config 键：导入期快照（与 bot.py 的 `from config import *` 等价）──────────
# bot.py 是在导入期把 config 的属性快照成模块全局；WebUI 改写 config.py 文件
# 并不会刷新该快照。这里保持同样语义，迁移前后行为一致。
ONLINE_API_MAX_TOKEN = _config.ONLINE_API_MAX_TOKEN
ONLINE_API_TEMPERATURE = _config.ONLINE_API_TEMPERATURE
ONLINE_FIXED_PROMPT = _config.ONLINE_FIXED_PROMPT
ONLINE_MODEL = _config.ONLINE_MODEL

__all__ = ["get_online_model_response"]

def get_online_model_response(online_client, query: str, user_id: str) -> Optional[str]:
    """
    使用配置的在线 API 获取搜索结果。

    参数:
        query (str): 要发送给在线模型的查询（通常是用户消息）。
        user_id (str): 用户标识符 (用于日志)。

    返回:
        Optional[str]: 在线 API 的回复内容，如果失败则返回 None。
    """
    if not online_client: # 检查在线客户端是否已成功初始化
        logger.error(f"在线 API 客户端未初始化，无法为用户 {user_id} 执行在线搜索。")
        return None

    # 获取当前时间并格式化为字符串
    current_time_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # 结合固定的提示词、当前时间和用户查询
    online_query_prompt = f"请在互联网上查找相关信息，忽略过时信息，并给出简要的回答。\n{ONLINE_FIXED_PROMPT}\n当前时间：{current_time_str}\n\n{query}"

    try:
        logger.info(f"调用在线 API - 用户: {user_id}, 查询: '{query[:100]}...'")
        # 使用 online_client 调用在线模型
        response = online_client.chat.completions.create(
            model=ONLINE_MODEL,
            messages=[{"role": "user", "content": online_query_prompt}],
            temperature=ONLINE_API_TEMPERATURE,
            max_tokens=ONLINE_API_MAX_TOKEN,
            stream=False
        )

        if not response.choices:
            logger.error(f"在线 API 返回了空的选择项，用户: {user_id}")
            return None

        # 检查在线API是否返回了空的消息内容
        message_content = response.choices[0].message.content
        if message_content is None:
            logger.error(f"在线API返回了空的信息，可能是因为触发了安全检查机制，请修改Prompt并清空上下文再试 (用户: {user_id})")
            return None

        reply = message_content.strip()
        # 清理回复，去除思考过程
        if "</think>" in reply:
            reply = reply.split("</think>", 1)[1].strip()
        logger.info(f"在线 API 响应 (用户 {user_id}): {reply}")
        return reply

    except Exception as e:
        logger.error(f"调用在线 API 失败，用户: {user_id}: {e}", exc_info=True)
        # 返回 None 而非错误文案：让上层流程回退到常规回复，
        # 避免把"搜索失败"的提示误当成搜索结果交给主 AI 生成回复
        return None
