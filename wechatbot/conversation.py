# -*- coding: utf-8 -*-
"""对话与 Prompt（从 bot.py 抽出）

已迁入：
    get_user_prompt —— 读取角色的 prompts/<角色>.md，并把核心记忆注入进去
    merge_context   —— 合并同角色连续消息

prompt_mapping / root_dir：与 memory.py 同样的重建方式（两处都从 config 在同一导入期
重算，取值恒等）。原实现在 bot.py 导入期赋值一次、运行期只读。

尚未迁入（它们在 bot.py 里直接读写模块级 chat_contexts，而 get_deepseek_response
也在改同一个字典 —— 属于跨模块共享可变状态，需与 runtime 归属一起单独处理）：
    load_chat_contexts / save_chat_contexts / clear_chat_context"""

from .logging_setup import logger
import os
import shutil
import time

from .config_access import get_dynamic_config
from .memory import format_json_memories_for_prompt, load_core_memory_from_json

import config as _config

# ── config 键：导入期快照（与 bot.py 的 `from config import *` 等价）──────────
# 说明：bot.py 是在导入期把 config 的属性快照成本模块全局；WebUI 改写 config.py
#       文件并不会刷新该快照。这里保持同样的语义，迁移前后行为一致。
#       边界：若 config.py 删掉某个键，原来在调用处抛 NameError，这里会在导入期
#       抛 AttributeError（当前 config.py 具备全部键，不会触发）。
UPLOAD_MEMORY_TO_AI = _config.UPLOAD_MEMORY_TO_AI


# prompt_mapping / root_dir：与 memory.py 相同的重建方式（见那里的说明）。
# 两者都是「bot.py 导入期赋值后只读」的派生值，重算结果与 bot.py 完全一致。
prompt_mapping = {entry[0]: entry[1] for entry in _config.LISTEN_LIST}
root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

__all__ = ["merge_context", "get_user_prompt"]


def merge_context(context_list):
    """
    合并连续相同 role 的消息，保证 user/assistant 交替。
    """
    if not context_list:
        return []
    merged = []
    last_role = None
    buffer = []
    for item in context_list:
        role = item.get('role')
        content = item.get('content', '')
        if role == last_role:
            buffer.append(content)
        else:
            if buffer:
                merged.append({'role': last_role, 'content': '\n'.join(buffer)})
            buffer = [content]
            last_role = role
    if buffer:
        merged.append({'role': last_role, 'content': '\n'.join(buffer)})
    return merged


def get_user_prompt(user_id):
    # 查找映射中的文件名，若不存在则使用user_id
    prompt_file = prompt_mapping.get(user_id, user_id)
    prompt_path = os.path.join(root_dir, 'prompts', f'{prompt_file}.md')
    
    if not os.path.exists(prompt_path):
        logger.error(f"Prompt文件不存在: {prompt_path}")
        raise FileNotFoundError(f"Prompt文件 {prompt_file}.md 未找到于 prompts 目录")

    # 增强编码处理的文件读取
    prompt_content = None
    try:
        with open(prompt_path, 'r', encoding='utf-8') as file:
            prompt_content = file.read()
    except UnicodeDecodeError as e:
        logger.warning(f"UTF-8解码失败，尝试其他编码格式: {prompt_path}, 错误: {e}")
        # 尝试常见的编码格式
        for encoding in ['gbk', 'gb2312', 'latin-1', 'cp1252']:
            try:
                with open(prompt_path, 'r', encoding=encoding) as file:
                    prompt_content = file.read()
                logger.info(f"成功使用 {encoding} 编码读取Prompt文件: {prompt_path}")
                # 重新以UTF-8编码保存文件
                backup_path = f"{prompt_path}.bak_{int(time.time())}"
                try:
                    shutil.copy(prompt_path, backup_path)
                    with open(prompt_path, 'w', encoding='utf-8') as file:
                        file.write(prompt_content)
                    logger.info(f"已将Prompt文件重新转换为UTF-8编码: {prompt_path} (备份: {backup_path})")
                except Exception as save_err:
                    logger.error(f"重新保存Prompt文件失败: {save_err}")
                break
            except (UnicodeDecodeError, Exception):
                continue
        else:
            # 所有编码都失败
            backup_path = f"{prompt_path}.corrupted_{int(time.time())}"
            try:
                shutil.copy(prompt_path, backup_path)
                logger.error(f"无法解码Prompt文件，已备份到: {backup_path}")
            except Exception as backup_err:
                logger.error(f"备份损坏Prompt文件失败: {backup_err}")
            raise UnicodeDecodeError(f"无法解码Prompt文件: {prompt_path}", b'', 0, 1, "所有编码格式都失败")
    
    if prompt_content is None:
        raise FileNotFoundError(f"无法读取Prompt文件内容: {prompt_path}")
    
    # 处理记忆的上传
    if not get_dynamic_config('UPLOAD_MEMORY_TO_AI', UPLOAD_MEMORY_TO_AI):
        # 如果不上传记忆到AI，则移除所有记忆片段
        memory_marker = "## 记忆片段"
        if memory_marker in prompt_content:
            prompt_content = prompt_content.split(memory_marker, 1)[0].strip()
        return prompt_content
    
    # 上传记忆到AI时，需要合并prompt文件中的记忆和JSON文件中的记忆
    json_memories = load_core_memory_from_json(user_id)
    json_memory_content = format_json_memories_for_prompt(json_memories)
    
    # 如果有JSON记忆需要添加
    if json_memory_content:
        # 找到prompt内容的结尾，添加JSON记忆
        if prompt_content.endswith('\n'):
            combined_content = prompt_content + '\n' + json_memory_content
        else:
            combined_content = prompt_content + '\n\n' + json_memory_content
        
        logger.debug(f"为用户 {user_id} 合并了 {len(json_memories)} 条JSON记忆到prompt中")
        return combined_content
    else:
        # 没有JSON记忆，直接返回原始prompt内容
        return prompt_content
