# -*- coding: utf-8 -*-
"""
WeChatBot 可复用模块包

本包用于承载从 bot.py 中逐步拆分出来的功能模块，避免单文件过大难以维护。

当前阶段（P5）只新增「文档阅读」功能：
    fileio     —— 编码安全的文件读写工具
    documents  —— 文档下载 / 类型嗅探 / 文本抽取 / 长度策略 / 缓存

设计约束：
1. 本包内模块 **不得** 在 import 期产生副作用（不连接微信、不启动线程、不建日志）。
2. 本包内模块 **不得** 直接 `from config import ...`，统一通过 documents.get_config()
   动态读取，保证 WebUI 改完配置后无需重启即可生效。
3. 本包内模块 **不得** 反向 import bot.py（避免循环依赖）；bot.py 单向 import 本包。

License: GNU GPL-3.0 or higher (与主项目一致)
"""

__all__ = ["fileio", "documents"]
__version__ = "0.1.0"
