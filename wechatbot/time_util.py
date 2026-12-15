# -*- coding: utf-8 -*-
"""
时间工具（从 bot.py 抽出）

    parse_time(time_str, default_str)  解析 HH:MM，失败回退默认值（逻辑逐字未改）
    is_quiet_time()                    判断当前是否处于安静时间

一处等价改写：
    bot.py 里 `quiet_time_start` / `quiet_time_end` 是**模块级常量**，
    在 bot.py 顶部由 `parse_time(QUIET_TIME_START/END)` 预先算好。
    搬出后这两个全局不在本模块内，因此改为「首次调用时按 config 计算并缓存」：

        - 首次行为与原版一致（都是 parse_time(QUIET_TIME_START/END) 的结果）
        - 额外好处：WebUI 改完安静时间配置，调用 reset_quiet_time_cache()
          即可重新生效（原版需要重启）

失败语义保持不变：时间格式错误只记日志并回退，绝不抛异常。
"""

from datetime import datetime

from .logging_setup import logger

__all__ = ["parse_time", "is_quiet_time", "reset_quiet_time_cache",
           "get_quiet_time_range"]

_quiet_cache = {"start": None, "end": None}


def parse_time(time_str, default_str="00:00"):
    """
    解析 HH:MM 格式的时间字符串，失败时记录错误并返回默认时间，
    避免返回 None 导致后续 is_quiet_time() 比较时报错。
    """
    try:
        return datetime.strptime(time_str, "%H:%M").time()
    except Exception as e:
        logger.error("\033[31m错误：主动消息安静时间设置有误！请填00:00-23:59 不要填24:00,并请注意中间的符号为英文冒号！\033[0m")
        try:
            return datetime.strptime(default_str, "%H:%M").time()
        except Exception:
            return datetime.strptime("00:00", "%H:%M").time()


def get_quiet_time_range():
    """返回 (quiet_time_start, quiet_time_end)，首次调用时按 config 计算。"""
    if _quiet_cache["start"] is None or _quiet_cache["end"] is None:
        try:
            import config
            start_str = getattr(config, "QUIET_TIME_START", "23:59")
            end_str = getattr(config, "QUIET_TIME_END", "8:00")
        except Exception as e:
            logger.warning(f"读取安静时间配置失败，使用默认值: {e}")
            start_str, end_str = "23:59", "8:00"
        _quiet_cache["start"] = parse_time(start_str)
        _quiet_cache["end"] = parse_time(end_str)
    return _quiet_cache["start"], _quiet_cache["end"]


def reset_quiet_time_cache():
    """清空安静时间缓存，使下次调用重新读取 config（供 WebUI 改配置后调用）。"""
    _quiet_cache["start"] = None
    _quiet_cache["end"] = None


def is_quiet_time():
    quiet_time_start, quiet_time_end = get_quiet_time_range()
    current_time = datetime.now().time()
    if quiet_time_start <= quiet_time_end:
        return quiet_time_start <= current_time <= quiet_time_end
    else:
        return current_time >= quiet_time_start or current_time <= quiet_time_end
