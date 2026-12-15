# -*- coding: utf-8 -*-
"""
网页正文抓取（从 bot.py 抽出）

原 `fetch_and_extract_text` 位于 bot.py，逻辑整体搬运，**未改动任何行为**：
    - www. 前缀补全 http://
    - 非 http(s) 协议直接跳过（不发请求）
    - 剔除 script/style/noscript/iframe/svg/canvas/template 噪音标签
    - 编码兜底，减少中文乱码
    - 超过 MAX_WEB_CONTENT_LENGTH 截断
    - 任何失败都返回空串 + 记日志，绝不抛给消息主循环

配置读取：
    通过 _cfg() 在**调用时**读取 config.py，因此 WebUI 改完配置无需重启即可生效
    （与 bot.py 里 get_dynamic_config 的语义一致）。
    这与原实现直接引用模块级常量在行为上等价 —— 因为模块级常量同样是运行时查值。
"""

import requests
from bs4 import BeautifulSoup
from urllib.parse import urlparse

from .logging_setup import logger

__all__ = ["fetch_and_extract_text"]

# 兜底默认值：config.py 缺失对应项时使用（与项目默认配置一致）
_DEFAULTS = {
    "REQUESTS_TIMEOUT": 10,
    "REQUESTS_USER_AGENT": (
        "Mozilla/5.0 (Linux; Android 10; SM-G975F) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/91.0.4472.124 Mobile Safari/537.36"
    ),
    "MAX_WEB_CONTENT_LENGTH": 2000,
}


def _cfg(key):
    """在调用时读取 config.py 的配置值；读不到则用兜底默认值。"""
    try:
        import config
        value = getattr(config, key, None)
        if value is None:
            return _DEFAULTS[key]
        return value
    except Exception:
        return _DEFAULTS[key]


def fetch_and_extract_text(url):
    """
    抓取网页并提取正文文本（供 handle_wxauto_message 的链接处理使用）。

    Args:
        url (str): 目标链接

    Returns:
        str: 提取到的纯文本（超过 MAX_WEB_CONTENT_LENGTH 时截断）；失败返回空字符串

    行为说明：
        - 超时与 User-Agent 使用 config.py 中的 REQUESTS_TIMEOUT / REQUESTS_USER_AGENT
        - 只取正文文本，剔除 script/style/noscript 等噪音标签
        - 任何失败都只记录日志并返回空串，调用方会按「抓取失败」继续走原消息
    """
    timeout = _cfg("REQUESTS_TIMEOUT")
    user_agent = _cfg("REQUESTS_USER_AGENT")
    max_length_cfg = _cfg("MAX_WEB_CONTENT_LENGTH")

    try:
        # 补全协议头，避免 requests 直接抛 MissingSchema
        if url.startswith('www.'):
            url = 'http://' + url

        parsed = urlparse(url)
        if parsed.scheme not in ('http', 'https'):
            logger.warning(f"链接协议不受支持，已跳过抓取: {url}")
            return ""

        headers = {
            'User-Agent': user_agent,
            'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        }

        response = requests.get(url, headers=headers, timeout=timeout)
        response.raise_for_status()

        # 让 requests 依据响应头/内容自动判断编码，减少中文乱码
        if not response.encoding or response.encoding.lower() in ('iso-8859-1', 'ascii'):
            response.encoding = response.apparent_encoding or 'utf-8'

        html = response.text
        soup = BeautifulSoup(html, 'lxml')

        # 剔除噪音标签
        for tag in soup(['script', 'style', 'noscript', 'iframe', 'svg', 'canvas', 'template']):
            tag.decompose()

        text = soup.get_text(separator='\n', strip=True)

        # 合并多余空行，避免把大量空白塞进上下文
        lines = [line.strip() for line in text.split('\n')]
        text = '\n'.join(line for line in lines if line)

        if not text:
            logger.warning(f"链接 {url} 未提取到有效正文文本（可能是纯前端渲染页面）。")
            return ""

        max_length = int(max_length_cfg)
        if max_length > 0 and len(text) > max_length:
            text = text[:max_length]
            logger.info(f"链接正文超过 {max_length} 字，已截断。")

        logger.info(f"链接抓取成功: {url} (正文 {len(text)} 字)")
        return text

    except requests.exceptions.Timeout:
        logger.warning(f"抓取链接超时（{timeout}秒）: {url}")
        return ""
    except requests.exceptions.RequestException as e:
        logger.warning(f"抓取链接失败: {url} - {e}")
        return ""
    except Exception as e:
        logger.error(f"解析链接内容时发生未知错误: {url} - {e}", exc_info=True)
        return ""
