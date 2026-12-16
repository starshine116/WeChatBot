# -*- coding: utf-8 -*-
"""
图片 / 表情包识别（从 bot.py 抽出）

原 
ecognize_image_with_moonshot 整体搬运，**识别逻辑逐字未改**：
    5MB 以上压缩到宽 1024、base64 内联、最多 2 次重试、
    emoji 与图片两种提示词、失败清理临时文件。

两处结构性调整（等价改写，不改变行为）：
    1. global can_send_messages → 
untime.can_send_messages
       该 Event 现由 runtime 单点持有；用限定名访问可保证「无论从哪个模块
       读写，都是同一个对象」，避免拆分后出现两个 Event 的隐蔽 bug。
    2. 4 个 MOONSHOT_* 配置改为 _cfg() **调用时读取**，
       使 WebUI 改完识图配置无需重启即可生效。

注意：本模块在导入期不做任何 IO、不启动线程。
"""

import base64
import io
import os
import time

import requests
from PIL import Image

from . import runtime
from .llm_compat import temperature_retry_value
from .logging_setup import logger

__all__ = ["recognize_image_with_moonshot"]

# 兜底默认值（config.py 缺失对应项时使用）
_DEFAULTS = {
    "MOONSHOT_API_KEY": "",
    "MOONSHOT_BASE_URL": "https://api.moonshot.cn/v1",
    "MOONSHOT_MODEL": "moonshot-v1-8k-vision-preview",
    "MOONSHOT_TEMPERATURE": 0.8,
}


def _cfg(key):
    """调用时读取 config.py；读不到则用兜底默认值。"""
    try:
        import config
        value = getattr(config, key, None)
        if value is None:
            return _DEFAULTS[key]
        return value
    except Exception:
        return _DEFAULTS[key]


def recognize_image_with_moonshot(image_path, is_emoji=False):
    """
    使用AI识别图片内容，包含图片压缩、重试、超时等健壮性处理。
    返回识别的文字，失败返回空字符串。
    """
    # 先暂停发送消息队列（can_send_messages 归 runtime 单点持有，
    # 这里用限定名访问，绝不在本模块重新绑定它）
    runtime.can_send_messages.clear()

    max_retries = 2
    # 本次识图调用内保持自适应后的温度，避免下一轮循环又恢复旧配置。
    request_temperature = _cfg("MOONSHOT_TEMPERATURE")
    for attempt in range(max_retries + 1):
        try:
            # ---------- 读取并处理图片（压缩） ----------
            # 检查文件大小，超过5MB则压缩
            file_size = os.path.getsize(image_path)  # 单位：字节
            if file_size > 5 * 1024 * 1024:  # 大于5MB
                logger.info(f"图片大小 {file_size/1024/1024:.2f}MB，超过5MB，开始压缩...")
                img = Image.open(image_path)
                # 转换为RGB（避免PNG等格式问题）
                if img.mode in ('RGBA', 'LA', 'P'):
                    img = img.convert('RGB')
                # 等比缩放至最大宽度1024
                max_width = 1024
                if img.width > max_width:
                    ratio = max_width / img.width
                    new_size = (max_width, int(img.height * ratio))
                    img = img.resize(new_size, Image.Resampling.LANCZOS)
                # 保存到字节流，JPEG格式，质量85%
                buffer = io.BytesIO()
                img.save(buffer, format='JPEG', quality=85)
                image_content = base64.b64encode(buffer.getvalue()).decode('utf-8')
                logger.info("图片压缩完成。")
            else:
                # 未超过5MB，直接读取并编码
                with open(image_path, 'rb') as img_file:
                    image_content = base64.b64encode(img_file.read()).decode('utf-8')

            # ---------- 构造请求 ----------
            headers = {
                'Authorization': f'Bearer {_cfg("MOONSHOT_API_KEY")}',
                'Content-Type': 'application/json'
            }
            text_prompt = (
                "请用中文描述这张图片的主要内容或主题。不要使用'这是'、'这张'等开头，直接描述。如果有文字，请包含在描述中。"
                if not is_emoji else
                "请用中文简洁地描述这个聊天窗口最后一张表情包所表达的情绪、含义或内容。如果表情包含文字，请一并描述。注意：1. 只描述表情包本身，不要添加其他内容 2. 不要出现'这是'、'这个'等词语"
            )
            data = {
                "model": _cfg("MOONSHOT_MODEL"),
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_content}"}},
                            {"type": "text", "text": text_prompt}
                        ]
                    }
                ],
                "temperature": request_temperature
            }

            # ---------- 发送请求（带超时） ----------
            response = requests.post(
                f"{_cfg("MOONSHOT_BASE_URL")}/chat/completions",
                headers=headers,
                json=data,
                timeout=60  # 多模态/推理模型可能较慢，预留 60 秒
            )

            # ---------- 检查响应状态 ----------
            if response.status_code != 200:
                # 部分模型（如 Kimi K 系列）只接受 temperature=1；按服务端明确提示
                # 调整本次请求的采样参数后重试，不把失败直接归咎于网络。
                retry_temperature = temperature_retry_value(response.text, data.get("temperature"))
                if retry_temperature is not None and attempt < max_retries:
                    logger.warning(
                        f"识图模型要求 temperature={retry_temperature}，本次请求已自动调整后重试。"
                    )
                    request_temperature = retry_temperature
                    continue
                logger.warning(f"识图请求返回非200状态码: {response.status_code}，尝试 {attempt+1}/{max_retries+1}")
                if attempt < max_retries:
                    time.sleep(1)  # 等待1秒重试
                    continue
                else:
                    logger.error(f"识图请求最终失败，状态码 {response.status_code}，内容: {response.text[:200]}")
                    runtime.can_send_messages.set()
                    return ""

            # ---------- 解析JSON ----------
            try:
                result = response.json()
            except ValueError as json_err:
                logger.warning(f"识图返回非JSON内容，尝试 {attempt+1}/{max_retries+1}，内容: {response.text[:300]}")
                if attempt < max_retries:
                    time.sleep(1)
                    continue
                else:
                    logger.error(f"识图最终失败（非JSON），内容: {response.text[:300]}")
                    runtime.can_send_messages.set()
                    return ""

            # ---------- 提取识别文本 ----------
            recognized_text = result['choices'][0]['message']['content'].strip()
            if not recognized_text:
                logger.warning(f"识图返回空内容，尝试 {attempt+1}/{max_retries+1}")
                if attempt < max_retries:
                    time.sleep(1)
                    continue
                else:
                    logger.error("识图最终返回空内容")
                    runtime.can_send_messages.set()
                    return ""

            # ---------- 成功，格式化 ----------
            if is_emoji:
                if "最后一张表情包" in recognized_text:
                    recognized_text = recognized_text.split("最后一张表情包", 1)[1].strip()
                recognized_text = "发送了表情包：" + recognized_text
            else:
                recognized_text = "发送了图片：" + recognized_text

            logger.info(f"AI图片识别结果: {recognized_text}")

            # 清理临时文件（如果是表情截图）
            if is_emoji and os.path.exists(image_path):
                try:
                    os.remove(image_path)
                except Exception as clean_err:
                    logger.warning(f"清理临时表情图片失败: {clean_err}")

            runtime.can_send_messages.set()
            return recognized_text

        except Exception as e:
            logger.warning(f"识图请求异常（尝试 {attempt+1}/{max_retries+1}）: {str(e)}")
            if attempt < max_retries:
                time.sleep(1)
                continue
            else:
                logger.error(f"识图最终失败: {str(e)}", exc_info=True)
                runtime.can_send_messages.set()
                return ""

    # 理论上不会到这里，但以防万一
    runtime.can_send_messages.set()
    return ""
# 网页正文抓取已迁至 wechatbot/web_fetch.py
from wechatbot.web_fetch import fetch_and_extract_text
