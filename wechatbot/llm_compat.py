# -*- coding: utf-8 -*-
"""LLM 参数兼容小工具。

不同官方模型对采样参数的约束不同。例如部分 Kimi 模型会对
``temperature`` 返回 HTTP 400: ``invalid temperature: only 1 is allowed``。
这里只针对这类明确的“必须为 1”提示做一次等价请求重试，不吞掉其他错误。
"""
import re


def temperature_retry_value(error, current_temperature):
    """若错误明确要求 temperature=1，返回应重试的 1；否则返回 None。"""
    text = str(error or "").lower()
    if "temperature" not in text:
        return None
    constrained_to_one = (
        re.search(r"only\s+(?:1(?:\.0)?|one)\s+(?:is\s+)?allowed", text)
        or re.search(r"only\s+supports?\s+(?:temperature\s*[=:]?\s*)?(?:1(?:\.0)?|one)\b", text)
        or re.search(r"temperature[^.\n]{0,40}(?:must|should|has to|can only)[^.\n]{0,20}\b(?:1(?:\.0)?|one)\b", text)
    )
    if not constrained_to_one:
        return None
    try:
        already_one = float(current_temperature) == 1.0
    except (TypeError, ValueError):
        already_one = False
    return None if already_one else 1


def create_completion_compat(create_completion, logger=None, **kwargs):
    """调用 chat.completions.create；遇到只允许 temperature=1 的模型时自动重试一次。"""
    try:
        return create_completion(**kwargs)
    except Exception as err:
        alternate = temperature_retry_value(err, kwargs.get("temperature"))
        if alternate is None:
            raise
        if logger:
            logger.warning("当前模型要求 temperature=1，已仅对本次请求自动调整后重试。")
        retry_kwargs = dict(kwargs)
        retry_kwargs["temperature"] = alternate
        return create_completion(**retry_kwargs)
