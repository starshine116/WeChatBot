# -*- coding: utf-8 -*-
"""记忆功能（从 bot.py 抽出）

已迁入：
    ── 艾宾浩斯遗忘曲线那一组（纯函数）──
    _mem_fields / _mem_half_life_hours / memory_retention_score / _mem_is_core
    cleanup_json_memories / format_json_memories_for_prompt
    ── 文件名与 prompt 文件 ──
    sanitize_user_id_for_filename / manage_memory_capacity / get_core_memory_file_path
    ── 核心记忆读写 ──
    load_core_memory_from_json / save_core_memory_to_json
    ── 临时记忆日志 ──
    log_user_message_to_memory / log_ai_reply_to_memory / log_original_message_to_memory
    append_to_memory_section / clear_memory_temp_files

prompt_mapping：原实现在 bot.py 里导入期赋值一次（L84）且运行期只读，
本模块按同源同式在导入期重建，等价。

尚未迁入（memory<->ai_client 双向依赖，且要注入 assistant_client / user_names）：
    add_memory_to_json / manage_core_memory_capacity / manage_user_memory_capacity /
    memory_manager / summarize_and_save / _document_summarizer"""

from .logging_setup import logger
from datetime import datetime
import difflib
import json
import math
import os
import re
import shutil
import time

from .config_access import get_dynamic_config

import config as _config

# ── config 键：导入期快照（与 bot.py 的 `from config import *` 等价）──────────
# 说明：bot.py 是在导入期把 config 的属性快照成本模块全局；WebUI 改写 config.py
#       文件并不会刷新该快照。这里保持同样的语义，迁移前后行为一致。
#       边界：若 config.py 删掉某个键，原来在调用处抛 NameError，这里会在导入期
#       抛 AttributeError（当前 config.py 具备全部键，不会触发）。
CORE_MEMORY_DIR = _config.CORE_MEMORY_DIR
ENABLE_MEMORY = _config.ENABLE_MEMORY
MAX_MEMORY_NUMBER = _config.MAX_MEMORY_NUMBER
MEMORY_CORE_IMPORTANCE = _config.MEMORY_CORE_IMPORTANCE
MEMORY_HALF_LIFE_BASE_HOURS = _config.MEMORY_HALF_LIFE_BASE_HOURS
MEMORY_IMPORTANCE_HALFLIFE_FACTOR = _config.MEMORY_IMPORTANCE_HALFLIFE_FACTOR
MEMORY_INJECT_LIMIT = _config.MEMORY_INJECT_LIMIT
MEMORY_REHEARSAL_HALFLIFE_FACTOR = _config.MEMORY_REHEARSAL_HALFLIFE_FACTOR
MEMORY_REINFORCE_SIMILARITY = _config.MEMORY_REINFORCE_SIMILARITY
MEMORY_TEMP_DIR = _config.MEMORY_TEMP_DIR
SAVE_MEMORY_TO_SEPARATE_FILE = _config.SAVE_MEMORY_TO_SEPARATE_FILE


# prompt_mapping：bot.py 只在导入期赋值一次（L84）且运行期只读（全部是 .get），
# 故按同源同式在导入期重建，取值与 bot.py 完全一致。
prompt_mapping = {entry[0]: entry[1] for entry in _config.LISTEN_LIST}

# root_dir：bot.py 的 root_dir = os.path.dirname(os.path.abspath(__file__))，
# 而 bot.py 就位于项目根目录，故等于项目根。包内其它模块（documents/tempfiles/
# runtime）统一用下面这种两级 dirname 的写法，取值相同；它是只读路径常量，
# 不参与任何运行期改写。
root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

__all__ = ["sanitize_user_id_for_filename", "_mem_fields", "_mem_half_life_hours", "manage_memory_capacity", "memory_retention_score", "_mem_is_core", "cleanup_json_memories", "format_json_memories_for_prompt", "get_core_memory_file_path", "load_core_memory_from_json", "save_core_memory_to_json", "append_to_memory_section", "log_user_message_to_memory", "log_ai_reply_to_memory", "log_original_message_to_memory", "clear_memory_temp_files", "add_memory_to_json", "manage_core_memory_capacity", "manage_user_memory_capacity"]


def sanitize_user_id_for_filename(user_id):
    """将user_id转换为安全的文件名，支持中文字符"""
    import re
    import string
    
    # 如果输入为空或None，返回默认值
    if not user_id:
        return "default_user"
    
    # 移除或替换危险字符，但保留中文字符
    # 危险字符：路径分隔符、控制字符、特殊符号等
    dangerous_chars = r'[<>:"/\\|?*\x00-\x1f\x7f]'
    safe_name = re.sub(dangerous_chars, '_', user_id)
    
    # 移除开头和结尾的空格和点
    safe_name = safe_name.strip(' .')
    
    # 确保不是Windows保留名称
    windows_reserved = {
        'CON', 'PRN', 'AUX', 'NUL',
        'COM1', 'COM2', 'COM3', 'COM4', 'COM5', 'COM6', 'COM7', 'COM8', 'COM9',
        'LPT1', 'LPT2', 'LPT3', 'LPT4', 'LPT5', 'LPT6', 'LPT7', 'LPT8', 'LPT9'
    }
    if safe_name.upper() in windows_reserved:
        safe_name = f"user_{safe_name}"
    
    # 如果结果为空，使用默认值
    if not safe_name:
        safe_name = "default_user"
    
    # 限制长度，避免文件名过长
    if len(safe_name) > 100:  # 保守的长度限制
        # 尝试保留中文字符的完整性
        safe_name = safe_name[:100]
        # 确保不在中文字符中间截断
        if len(safe_name.encode('utf-8')) > len(safe_name):
            # 有中文字符，更保守地截断
            safe_name = safe_name[:50]
    
    return safe_name


def _mem_fields(memory, now):
    """归一化一条记忆字段，兼容旧数据(无 strength/hits/lastAccess)"""
    importance = float(memory.get('importance', 3) or 3)
    hits = int(memory.get('hits', 0) or 0)
    last_access_s = memory.get('lastAccess') or memory.get('timestamp') or ''
    last_access = None
    for fmt in ("%Y-%m-%d %A %H:%M:%S", "%Y-%m-%d %A %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            last_access = datetime.strptime(last_access_s, fmt)
            break
        except (ValueError, TypeError):
            continue
    if last_access is None:
        last_access = now
    strength = min(max(importance, 1.0), 5.0)
    return importance, hits, last_access, strength


def _mem_half_life_hours(importance, hits):
    """记忆半衰期(小时)：重要度越高、复习越多次 -> 忘得越慢"""
    base = MEMORY_HALF_LIFE_BASE_HOURS * (1 + MEMORY_IMPORTANCE_HALFLIFE_FACTOR * (importance - 1))
    return base * (1 + MEMORY_REHEARSAL_HALFLIFE_FACTOR * hits)


def manage_memory_capacity(user_file):
    """记忆淘汰机制 - 处理prompt文件中的记忆清理"""
    # 允许重要度缺失（使用可选捕获组）
    MEMORY_SEGMENT_PATTERN = r'## 记忆片段 \[(.*?)\]\n(?:\*{2}重要度\*{2}: (\d*)\n)?\*{2}摘要\*{2}:(.*?)(?=\n## 记忆片段 |\Z)'
    try:
        # 增强编码处理的文件读取
        content = None
        try:
            with open(user_file, 'r', encoding='utf-8') as f:
                content = f.read()
        except UnicodeDecodeError as e:
            logger.warning(f"UTF-8解码失败，尝试其他编码格式: {user_file}, 错误: {e}")
            # 尝试常见的编码格式
            for encoding in ['gbk', 'gb2312', 'latin-1', 'cp1252']:
                try:
                    with open(user_file, 'r', encoding=encoding) as f:
                        content = f.read()
                    logger.info(f"成功使用 {encoding} 编码读取用户文件: {user_file}")
                    # 重新以UTF-8编码保存文件
                    backup_file = f"{user_file}.bak_{int(time.time())}"
                    try:
                        shutil.copy(user_file, backup_file)
                        with open(user_file, 'w', encoding='utf-8') as f:
                            f.write(content)
                        logger.info(f"已将用户文件重新转换为UTF-8编码: {user_file} (备份: {backup_file})")
                    except Exception as save_err:
                        logger.error(f"重新保存用户文件失败: {save_err}")
                    break
                except (UnicodeDecodeError, Exception):
                    continue
            else:
                # 所有编码都失败
                backup_file = f"{user_file}.corrupted_{int(time.time())}"
                try:
                    shutil.copy(user_file, backup_file)
                    logger.error(f"无法解码用户文件，已备份到: {backup_file}")
                except Exception as backup_err:
                    logger.error(f"备份损坏用户文件失败: {backup_err}")
                logger.error(f"用户文件编码损坏，跳过记忆管理: {user_file}")
                return
        
        if content is None:
            logger.error(f"无法读取用户文件内容: {user_file}")
            return
        
        # 解析记忆片段
        segments = re.findall(MEMORY_SEGMENT_PATTERN, content, re.DOTALL)
        if len(segments) <= MAX_MEMORY_NUMBER:
            return

        # 构建评分体系
        now = datetime.now()
        memory_scores = []
        for timestamp, importance, _ in segments:
            try:
                # 尝试多种时间格式，支持新旧格式
                formats = [
                    "%Y-%m-%d %A %H:%M:%S",  # 新格式，带星期和秒
                    "%Y-%m-%d %A %H:%M",     # 新格式，带星期但没有秒
                    "%Y-%m-%d %H:%M:%S",     # 带秒但没有星期
                    "%Y-%m-%d %H:%M"         # 原始格式
                ]
                
                parsed_time = None
                for fmt in formats:
                    try:
                        parsed_time = datetime.strptime(timestamp, fmt)
                        break
                    except ValueError:
                        continue
                
                if parsed_time:
                    time_diff = (now - parsed_time).total_seconds()
                else:
                    # 如果所有格式都解析失败
                    logger.warning(f"无法解析时间戳: {timestamp}")
                    time_diff = 0
            except Exception as e:
                logger.warning(f"时间戳解析错误: {str(e)}")
                time_diff = 0
                
            # 处理重要度缺失，默认值为3
            importance_value = int(importance) if importance else 3
            score = 0.6 * importance_value - 0.4 * (time_diff / 3600)
            memory_scores.append(score)

        # 获取保留索引
        sorted_indices = sorted(range(len(memory_scores)),
                              key=lambda k: (-memory_scores[k], segments[k][0]))
        keep_indices = set(sorted_indices[:MAX_MEMORY_NUMBER])

        # 重建内容
        memory_blocks = re.split(r'(?=## 记忆片段 \[)', content)
        new_content = []
        
        # 解析时处理缺失值
        for idx, block in enumerate(memory_blocks):
            if idx == 0:
                new_content.append(block)
                continue
            try:
                # 显式关联 memory_blocks 与 segments 的索引
                segment_idx = idx - 1
                if segment_idx < len(segments) and segment_idx in keep_indices:
                    new_content.append(block)
            except Exception as e:
                logger.warning(f"跳过无效记忆块: {str(e)}")
                continue

        # 原子写入
        with open(f"{user_file}.tmp", 'w', encoding='utf-8') as f:
            f.write(''.join(new_content).strip())
        
        shutil.move(f"{user_file}.tmp", user_file)
        logger.info(f"成功清理prompt文件中的记忆")

    except Exception as e:
        logger.error(f"记忆整理失败: {str(e)}")


def memory_retention_score(memory, now=None):
    """艾宾浩斯留存度：0..强度，越大越'新鲜/牢固'，用于排序注入与淘汰"""
    if now is None:
        now = datetime.now()
    importance, hits, last_access, strength = _mem_fields(memory, now)
    half_life = _mem_half_life_hours(importance, hits)
    hours = max(0.0, (now - last_access).total_seconds() / 3600.0)
    return strength * math.exp(-hours / max(half_life, 1.0))


def _mem_is_core(memory, now=None):
    """是否为核心记忆(重要度>=阈值)：永不淘汰、始终注入"""
    importance, _, _, _ = _mem_fields(memory, now if now else datetime.now())
    return importance >= MEMORY_CORE_IMPORTANCE


def cleanup_json_memories(memories):
    """对JSON记忆进行淘汰：按艾宾浩斯留存度打分，保留分数最高者；核心记忆(重要度>=阈值)永不淘汰。"""
    if len(memories) <= MAX_MEMORY_NUMBER:
        return memories

    now = datetime.now()
    core = [m for m in memories if _mem_is_core(m, now)]
    rest = [m for m in memories if not _mem_is_core(m, now)]

    # 非核心记忆按留存度降序保留，直到填满上限(核心记忆优先占坑)
    scored = sorted(rest, key=lambda m: memory_retention_score(m, now), reverse=True)
    room = max(0, MAX_MEMORY_NUMBER - len(core))
    kept_rest = scored[:room]

    cleaned = core + kept_rest
    logger.info(f"JSON记忆淘汰：从 {len(memories)} 条清理为 {len(cleaned)} 条(核心 {len(core)} 条豁免)")
    return cleaned


def format_json_memories_for_prompt(memories):
    """将JSON记忆格式化进prompt：
    按艾宾浩斯留存度排序(越鲜活越靠前)，只注入最鲜活的 MEMORY_INJECT_LIMIT 条，
    但核心记忆(重要度>=阈值)始终注入。保持原格式以兼容解析。"""
    if not memories:
        return ""

    now = datetime.now()
    core = [m for m in memories if _mem_is_core(m, now)]
    rest = [m for m in memories if not _mem_is_core(m, now)]
    rest_sorted = sorted(rest, key=lambda m: memory_retention_score(m, now), reverse=True)

    room = max(0, MEMORY_INJECT_LIMIT - len(core))
    selected = core + rest_sorted[:room]
    selected.sort(key=lambda m: memory_retention_score(m, now), reverse=True)

    formatted_lines = []
    for memory in selected:
        timestamp = memory.get('timestamp', '')
        summary = memory.get('summary', '')
        importance = memory.get('importance', 3)
        formatted_lines.append(f"""## 记忆片段 [{timestamp}]
**重要度**: {importance}
**摘要**: {summary}

""")

    return ''.join(formatted_lines)


def get_core_memory_file_path(user_id):
    """获取核心记忆JSON文件的路径"""
    safe_user_id = sanitize_user_id_for_filename(user_id)
    prompt_name = prompt_mapping.get(user_id, user_id)
    safe_prompt_name = sanitize_user_id_for_filename(prompt_name)
    core_memory_dir = os.path.join(root_dir, CORE_MEMORY_DIR)
    os.makedirs(core_memory_dir, exist_ok=True)
    return os.path.join(core_memory_dir, f'{safe_user_id}_{safe_prompt_name}_core_memory.json')


def load_core_memory_from_json(user_id):
    """从JSON文件加载核心记忆"""
    memory_file = get_core_memory_file_path(user_id)
    memories = []
    try:
        if os.path.exists(memory_file):
            with open(memory_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, list):
                    memories = data
                    logger.debug(f"从JSON文件加载了 {len(memories)} 条核心记忆，用户: {user_id}")
                else:
                    logger.warning(f"核心记忆文件格式不正确，用户: {user_id}")
        else:
            logger.debug(f"核心记忆文件不存在，用户: {user_id}")
    except Exception as e:
        logger.error(f"加载核心记忆JSON文件失败，用户: {user_id}: {e}")
    return memories


def save_core_memory_to_json(user_id, memories):
    """将核心记忆保存到JSON文件"""
    memory_file = get_core_memory_file_path(user_id)
    temp_file = memory_file + '.tmp'
    try:
        with open(temp_file, 'w', encoding='utf-8') as f:
            json.dump(memories, f, ensure_ascii=False, indent=2)
        shutil.move(temp_file, memory_file)
        logger.info(f"成功保存 {len(memories)} 条核心记忆到JSON文件，用户: {user_id}")
    except Exception as e:
        logger.error(f"保存核心记忆JSON文件失败，用户: {user_id}: {e}")
        if os.path.exists(temp_file):
            try:
                os.remove(temp_file)
            except OSError:
                pass


def append_to_memory_section(user_id, content):
    """将内容追加到用户prompt文件的记忆部分"""
    try:
        prompts_dir = os.path.join(root_dir, 'prompts')
        # 注意：这里应该使用prompt_name而不是user_id作为文件名
        prompt_name = prompt_mapping.get(user_id, user_id)
        safe_prompt_name = sanitize_user_id_for_filename(prompt_name)
        user_file = os.path.join(prompts_dir, f'{safe_prompt_name}.md')
        
        # 确保用户文件存在
        if not os.path.exists(user_file):
            raise FileNotFoundError(f"用户文件 {safe_prompt_name}.md 不存在")

        # 读取并处理文件内容
        with open(user_file, 'r+', encoding='utf-8') as file:
            lines = file.readlines()
            
            # 查找记忆插入点
            memory_marker = "开始更新："
            insert_index = next((i for i, line in enumerate(lines) if memory_marker in line), -1)

            # 如果没有找到标记，追加到文件末尾
            if insert_index == -1:
                insert_index = len(lines)
                lines.append(f"\n{memory_marker}\n")
                logger.info(f"在用户文件 {user_id}.md 中添加记忆标记")

            # 插入记忆内容
            current_date = datetime.now().strftime("%Y-%m-%d")
            new_content = f"\n### {current_date}\n{content}\n"

            # 写入更新内容
            lines.insert(insert_index + 1, new_content)
            file.seek(0)
            file.writelines(lines)
            file.truncate()

    except FileNotFoundError as e:
        # 注意：必须放在 Exception 之前，否则会被前面的通用异常捕获（FileNotFoundError 是 OSError 的子类）
        logger.error(f"文件未找到: {str(e)}")
        raise
    except PermissionError as pe:
        logger.error(f"文件权限拒绝: {pe} (尝试访问 {user_file})")
    except IOError as ioe:
        logger.error(f"文件读写错误: {ioe} (路径: {os.path.abspath(user_file)})")
    except Exception as e:
        logger.error(f"记忆存储失败: {str(e)}", exc_info=True)
        raise  # 重新抛出异常供上层处理


def log_user_message_to_memory(username, original_content):
    """将用户的原始消息记录到记忆日志文件。"""
    if ENABLE_MEMORY:
        try:
            prompt_name = prompt_mapping.get(username, username)
            safe_username = sanitize_user_id_for_filename(username)
            safe_prompt_name = sanitize_user_id_for_filename(prompt_name)
            log_file = os.path.join(root_dir, MEMORY_TEMP_DIR, f'{safe_username}_{safe_prompt_name}_log.txt')
            log_entry = f"{datetime.now().strftime('%Y-%m-%d %A %H:%M:%S')} | [{username}] {original_content}\n"
            os.makedirs(os.path.dirname(log_file), exist_ok=True)
            
            # 增强编码处理的写入
            try:
                with open(log_file, 'a', encoding='utf-8') as f:
                    f.write(log_entry)
            except UnicodeEncodeError as e:
                logger.warning(f"UTF-8编码失败，尝试清理特殊字符: {log_file}, 错误: {e}")
                # 清理无法编码的字符
                clean_content = original_content.encode('utf-8', errors='ignore').decode('utf-8')
                clean_log_entry = f"{datetime.now().strftime('%Y-%m-%d %A %H:%M:%S')} | [{username}] {clean_content}\n"
                with open(log_file, 'a', encoding='utf-8') as f:
                    f.write(clean_log_entry)
                logger.info(f"已清理特殊字符并写入记忆日志: {log_file}")
        except Exception as write_err:
             logger.error(f"写入用户 {username} 的记忆日志失败: {write_err}")


def log_ai_reply_to_memory(username, reply_part):
    """将 AI 的回复部分记录到用户的记忆日志文件中。"""
    if not ENABLE_MEMORY:  # 双重检查是否意外调用
         return
    try:
        prompt_name = prompt_mapping.get(username, username)  # 使用配置的提示名作为 AI 身份
        # 与 log_user_message_to_memory 保持一致，使用 sanitize 后的文件名，
        # 避免昵称含特殊字符（如 ':' '.'）时用户消息与 AI 回复写入不同文件导致记忆不完整
        safe_username = sanitize_user_id_for_filename(username)
        safe_prompt_name = sanitize_user_id_for_filename(prompt_name)
        log_file = os.path.join(root_dir, MEMORY_TEMP_DIR, f'{safe_username}_{safe_prompt_name}_log.txt')
        log_entry = f"{datetime.now().strftime('%Y-%m-%d %A %H:%M:%S')} | [{prompt_name}] {reply_part}\n"

        # 确保日志目录存在
        os.makedirs(os.path.dirname(log_file), exist_ok=True)

        # 增强编码处理的写入
        try:
            with open(log_file, 'a', encoding='utf-8') as f:
                f.write(log_entry)
        except UnicodeEncodeError as e:
            logger.warning(f"UTF-8编码失败，尝试清理特殊字符: {log_file}, 错误: {e}")
            # 清理无法编码的字符
            clean_reply = reply_part.encode('utf-8', errors='ignore').decode('utf-8')
            clean_log_entry = f"{datetime.now().strftime('%Y-%m-%d %A %H:%M:%S')} | [{prompt_name}] {clean_reply}\n"
            with open(log_file, 'a', encoding='utf-8') as f:
                f.write(clean_log_entry)
            logger.info(f"已清理特殊字符并写入AI回复记忆日志: {log_file}")
    except Exception as log_err:
        logger.error(f"记录 AI 回复到记忆日志失败，用户 {username}: {log_err}")


def log_original_message_to_memory(user_id, message_content):
    """将设置提醒的原始用户消息记录到记忆日志文件（如果启用了记忆功能）。"""
    if ENABLE_MEMORY: # 检查是否启用了记忆功能
        try:
            # 获取用户对应的 prompt 文件名（或用户昵称）
            prompt_name = prompt_mapping.get(user_id, user_id)
            safe_user_id = sanitize_user_id_for_filename(user_id)
            safe_prompt_name = sanitize_user_id_for_filename(prompt_name)
            # 构建日志文件路径
            log_file = os.path.join(root_dir, MEMORY_TEMP_DIR, f'{safe_user_id}_{safe_prompt_name}_log.txt')
            # 准备日志条目，记录原始用户消息
            log_entry = f"{datetime.now().strftime('%Y-%m-%d %A %H:%M:%S')} | [{user_id}] {message_content}\n"
            # 确保目录存在
            os.makedirs(os.path.dirname(log_file), exist_ok=True)

            # 增强编码处理的写入
            try:
                with open(log_file, 'a', encoding='utf-8') as f:
                    f.write(log_entry)
            except UnicodeEncodeError as e:
                logger.warning(f"UTF-8编码失败，尝试清理特殊字符: {log_file}, 错误: {e}")
                # 清理无法编码的字符
                clean_content = message_content.encode('utf-8', errors='ignore').decode('utf-8')
                clean_log_entry = f"{datetime.now().strftime('%Y-%m-%d %A %H:%M:%S')} | [{user_id}] {clean_content}\n"
                with open(log_file, 'a', encoding='utf-8') as f:
                    f.write(clean_log_entry)
                logger.info(f"已清理特殊字符并写入提醒记忆日志: {log_file}")
        except Exception as write_err:
            logger.error(f"写入用户 {user_id} 的提醒设置记忆日志失败: {write_err}")


def clear_memory_temp_files(user_id):
    """清除指定用户的Memory_Temp文件"""
    try:
        logger.warning(f"已开启自动清除Memory_Temp文件功能，尝试清除用户 {user_id} 的Memory_Temp文件")
        prompt_name = prompt_mapping.get(user_id, user_id)
        safe_user_id = sanitize_user_id_for_filename(user_id)
        safe_prompt_name = sanitize_user_id_for_filename(prompt_name)
        log_file = os.path.join(root_dir, MEMORY_TEMP_DIR, f'{safe_user_id}_{safe_prompt_name}_log.txt')
        if os.path.exists(log_file):
            os.remove(log_file)
            logger.warning(f"已清除用户 {user_id} 的Memory_Temp文件: {log_file}")
    except Exception as e:
        logger.error(f"清除Memory_Temp文件失败: {str(e)}")


def add_memory_to_json(user_id, timestamp, summary, importance):
    """向JSON文件添加一条新记忆；若与已有记忆高度相似，则视为'复习强化'而非新增。"""
    now = datetime.now()
    memories = load_core_memory_from_json(user_id)

    # 复习强化：与现有记忆比相似度，重复出现则强化那条(间隔重复 -> 忘得更慢)
    best = None
    best_ratio = 0.0
    for m in memories:
        try:
            ratio = difflib.SequenceMatcher(None, str(summary), str(m.get('summary', ''))).ratio()
        except Exception:
            ratio = 0.0
        if ratio > best_ratio:
            best_ratio = ratio
            best = m
    if best is not None and best_ratio >= MEMORY_REINFORCE_SIMILARITY:
        best['hits'] = int(best.get('hits', 0) or 0) + 1
        best['lastAccess'] = now.strftime("%Y-%m-%d %H:%M:%S")
        logger.info(f"记忆复习强化(相似度 {best_ratio:.2f})：{str(summary)[:40]}… (hits={best['hits']})")
        save_core_memory_to_json(user_id, memories)
        return

    new_memory = {
        "timestamp": timestamp,
        "summary": summary,
        "importance": importance,
        "strength": float(importance),
        "hits": 0,
        "lastAccess": now.strftime("%Y-%m-%d %H:%M:%S"),
    }
    memories.append(new_memory)

    # 如果超出最大数量，进行淘汰(核心记忆豁免)
    if len(memories) > MAX_MEMORY_NUMBER:
        memories = cleanup_json_memories(memories)

    save_core_memory_to_json(user_id, memories)


def manage_core_memory_capacity(user_id):
    """管理JSON文件中的核心记忆容量"""
    try:
        memories = load_core_memory_from_json(user_id)
        if len(memories) > MAX_MEMORY_NUMBER:
            logger.info(f"用户 {user_id} 的JSON记忆超过容量限制，开始清理")
            cleaned_memories = cleanup_json_memories(memories)
            save_core_memory_to_json(user_id, cleaned_memories)
            logger.info(f"用户 {user_id} 的JSON记忆清理完成")
    except Exception as e:
        logger.error(f"管理用户 {user_id} 的JSON记忆容量失败: {e}")


def manage_user_memory_capacity(user):
    """根据配置管理用户的记忆容量（prompt文件或JSON文件）"""
    try:
        if get_dynamic_config('SAVE_MEMORY_TO_SEPARATE_FILE', SAVE_MEMORY_TO_SEPARATE_FILE):
            # 清理JSON文件中的记忆
            manage_core_memory_capacity(user)
        else:
            # 清理prompt文件中的记忆
            prompt_name = prompt_mapping.get(user, user)
            user_prompt_file = os.path.join(root_dir, 'prompts', f'{prompt_name}.md')
            manage_memory_capacity(user_prompt_file)
    except Exception as e:
        logger.error(f"管理用户 {user} 记忆容量失败: {e}")
