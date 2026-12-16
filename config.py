# -*- coding: utf-8 -*-

# ***********************************************************************
# Modified based on the KouriChat project
# Copyright of this modification: Copyright (C) 2025, iwyxdxl
# Licensed under GNU GPL-3.0 or higher, see the LICENSE file for details.
# 
# This file is part of WeChatBot, which includes modifications to the KouriChat project.
# The original KouriChat project's copyright and license information are preserved in the LICENSE file.
# For any further details regarding the license, please refer to the LICENSE file.
# ***********************************************************************

# 用户列表(请配置要和bot说话的账号的微信昵称！)
# 例如：LISTEN_LIST = [['微信名1', '角色1'],['微信名2', '角色2']]
LISTEN_LIST = []

# Chat 模型 API 配置（变量名沿用 DEEPSEEK_，可填任意 OpenAI 兼容官方接口）
# 常用官方地址：
#   DeepSeek  ：https://api.deepseek.com
#   Kimi      ：https://api.moonshot.cn/v1
#   通义千问  ：https://dashscope.aliyuncs.com/compatible-mode/v1
DEEPSEEK_API_KEY = ''
DEEPSEEK_BASE_URL = 'https://api.deepseek.com'
# 模型名称（默认留空，由用户自行搜索后填写）
MODEL = ''
# 用户和AI对话轮数
MAX_GROUPS = 50

# 回复最大token
MAX_TOKEN = 5000
# DeepSeek温度
TEMPERATURE = 1.1

# 图片/表情包识别模型配置（变量名沿用 MOONSHOT_，支持 Kimi、Qwen-VL 等兼容接口）
MOONSHOT_API_KEY = ''
MOONSHOT_BASE_URL = ''
MOONSHOT_MODEL = ''
MOONSHOT_TEMPERATURE = 0.8
ENABLE_IMAGE_RECOGNITION = True
ENABLE_EMOJI_RECOGNITION = True

# 消息队列等待时间
# 含义：收到用户消息后，若在这段时间内没有新的消息到来，则将这段时间内的消息合并为一次处理。
# 值越大，"连续发多条消息"越容易被合并为一次回复；但回复延迟也会相应增加。
QUEUE_WAITING_TIME = 12

# 消息队列最大等待时间（防饿死）
# 含义：即使队列中持续有新消息（用户一直在发消息，静默窗口永不满足），
# 到达该秒数后也会强制把当前队列中的消息合并处理一次，避免用户永远等不到回复。
# 注意：web 后台暂未提供该配置项的界面，如需调整请直接修改本文件。
QUEUE_MAX_WAIT_TIME = 60

# 【实验功能】入站消息排队模式（默认关闭）
# 关闭：原版回调并发处理；开启：同一聊天窗口按到达顺序串行处理（可能等待较久）
# 可在 WebUI 的「实验功能」页签中开关
ENABLE_EXPERIMENTAL_INBOUND_QUEUE = False

# 表情包存放目录
EMOJI_DIR = 'emojis'
ENABLE_EMOJI_SENDING = False
EMOJI_SENDING_PROBABILITY = 10

# 自动消息配置
# 说明：这段文字会以“用户消息”的身份注入主模型（前面会自动带上当前时间，形如
#       “触发主动发消息：[2026-10-09 Friday 16:16:11] ...”），由主模型带着完整角色
#       设定和最近的聊天上下文生成回复，然后原样发给对方。
#       下面的内容让模型先自行判断“此刻要不要开口”，不适合就只回复 [不发送]。
# 分工：说话的“规格”（语气、长度、用 \ 分段、不用括号动作等）由角色的 prompts/<角色>.md
#       规定，这里【不要】再写一遍，否则两处规格会互相漂移、把模型往旧格式上拽。
#       这里只写两件人格 prompt 管不到的事：① 这次要不要开口；② 不要模仿本条消息开头的
#       [时间] 格式（触发器是带时间戳的“用户消息”，模型有照抄它当正文前缀的风险）。
# 注意：必须与 bot.py 里的 AUTO_MESSAGE_SKIP_TOKEN 保持一致（默认 '[不发送]'）。
# ⚠️ 这一行必须始终是「一条完整语句」，否则程序会以 IndentationError 启动失败：
#      - 写法一（安全，整段挤在一行）：AUTO_MESSAGE = '第一行\n第二行\n第三行'
#      - 写法二（安全，用括号包住多行）：
#            AUTO_MESSAGE = (
#                '第一行\n'
#                '第二行\n'
#            )
#      - 危险写法：把赋值改成 `AUTO_MESSAGE = '第一行'` 而下面还留着缩进的 '第二行'
#        → 那些缩进行失去归属，直接报 unexpected indent。改 prompt 建议用 WebUI，
#          或在改完后立刻运行 `python config_check.py`（本次交付目录里带了这个自检脚本）。
AUTO_MESSAGE = '现在没有新消息，你自己看着微信对话框，决定要不要主动开口。\r\n\r\n前提：\r\n1. 现在几点（看本句开头的时间戳）。深夜，凌晨还是清晨。\r\n2. 上面这段对话是怎么结束的。刚聊完、话题已经结束了，或者他说了在忙，去睡觉了。\r\n3. 距离上次对话隔了多久时间，时间太长就别翻旧账，找新话题。\r\n4. 他上次有没有回你消息，如果你发了很多消息用户都没有回复你，那你就别回复他。\r\n5. 看你心情，上面只是建议，最重要的还是你自己。\r\n\r\n然后二选一，只输出其中一种：\r\n- 决定不发：只输出这五个字符 [不发送]\r\n- 决定发：那就直接写出你要发给他的微信正文。'

ENABLE_AUTO_MESSAGE = True
# 允许 AI 自行判定“此刻不主动发消息”（关闭后恢复旧行为：到点必发）
ENABLE_AUTO_MESSAGE_AI_JUDGE = True
# AI 判定不发送后，下次最早再尝试的间隔（小时），避免连续空转
AUTO_MESSAGE_SKIP_RETRY_HOURS = 0.5
# 等待时间
# 建议：判定开启时把间隔调小一些，让“什么时候开口”更多由 AI 决定，而不是由时间闸门决定
MIN_COUNTDOWN_HOURS = 0.5
MAX_COUNTDOWN_HOURS = 1.0
# 消息发送时间限制
QUIET_TIME_START = '23:59'
QUIET_TIME_END = '8:00'
# 不对群聊发送自动消息
IGNORE_GROUP_CHAT_FOR_AUTO_MESSAGE = True

# 消息回复时间间隔
# 间隔时间 = 字数 * (平均时间 + 随机时间)
AVERAGE_TYPING_SPEED = 0.2
RANDOM_TYPING_SPEED_MIN = 0.05
RANDOM_TYPING_SPEED_MAX = 0.1
SEPARATE_ROW_SYMBOLS = True

# 记忆功能 —— 采用"AI 记忆 + 艾宾浩斯遗忘曲线"（记得更久，逻辑见 bot.py）
# 每条记忆按半衰期做指数遗忘：半衰期越长忘得越慢；重要度越高、被复习(反复提起)次数越多 → 忘得越慢（模拟真人间隔复习）。
#   半衰期(小时) = MEMORY_HALF_LIFE_BASE_HOURS * (1 + MEMORY_IMPORTANCE_HALFLIFE_FACTOR*(重要度-1)) * (1 + MEMORY_REHEARSAL_HALFLIFE_FACTOR*复习次数)
# 核心记忆：重要度 >= MEMORY_CORE_IMPORTANCE 的记忆永不淘汰、始终注入。
# 注：本方案偏"记得久"，不省 token；MEMORY_INJECT_LIMIT 只是防止一次性塞太多把模型窗口撑爆。
ENABLE_MEMORY = True
MEMORY_TEMP_DIR = 'Memory_Temp'
MAX_MESSAGE_LOG_ENTRIES = 15
MAX_MEMORY_NUMBER = 50
MEMORY_INJECT_LIMIT = 12
MEMORY_HALF_LIFE_BASE_HOURS = 48.0
MEMORY_IMPORTANCE_HALFLIFE_FACTOR = 0.9
MEMORY_REHEARSAL_HALFLIFE_FACTOR = 0.6
MEMORY_CORE_IMPORTANCE = 5
MEMORY_REINFORCE_SIMILARITY = 0.45
UPLOAD_MEMORY_TO_AI = True
# 记忆存储方式：True = 保存到单独的JSON文件，False = 保存到prompt文件中
SAVE_MEMORY_TO_SEPARATE_FILE = True
CORE_MEMORY_DIR = 'CoreMemory'

# 是否接收全部群聊消息
ACCEPT_ALL_GROUP_CHAT_MESSAGES = False
ENABLE_GROUP_AT_REPLY = True
ENABLE_GROUP_KEYWORD_REPLY = True
GROUP_KEYWORD_LIST = ['你好', '机器人', '在吗']
GROUP_CHAT_RESPONSE_PROBABILITY = 100
GROUP_KEYWORD_REPLY_IGNORE_PROBABILITY = True

# 登录配置编辑器设置
ENABLE_LOGIN_PASSWORD = False
LOGIN_PASSWORD = ''
PORT = 5000

# 文字指令识别开关
# 开启后，私聊/群聊（满足触发条件）中以“/”开头的指令将被解析并执行
ENABLE_TEXT_COMMANDS = True

# 定时器/提醒设置
# 启用提醒功能
ENABLE_REMINDERS = True
# 是否允许在安静时间内发送提醒 (True/False)
# 如果设置为 False，则在安静时间内安排的提醒将被跳过。
ALLOW_REMINDERS_IN_QUIET_TIME = True
# 是否使用语音通话进行提醒
# 群聊无法使用语音通话进行提醒
USE_VOICE_CALL_FOR_REMINDERS = False

# 联网API配置
ENABLE_ONLINE_API = False
ONLINE_BASE_URL = ''
ONLINE_MODEL = ''
ONLINE_API_KEY = ''
ONLINE_API_TEMPERATURE = 0.7
ONLINE_API_MAX_TOKEN = 3500
SEARCH_DETECTION_PROMPT = '是否需要查询今天的天气、最新的新闻事件、特定网站的内容、股票价格、特定人物的最新动态等'
ONLINE_FIXED_PROMPT = ''

# 是否启用自动抓取消息中URL链接内容的功能
ENABLE_URL_FETCHING = True
# 网络请求超时时间 (秒)
REQUESTS_TIMEOUT = 10
# 抓取网页时使用的 User-Agent，模拟浏览器防止被屏蔽
# REQUESTS_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
# REQUESTS_USER_AGENT = 'Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.0 Mobile/15E148 Safari/604.1'
REQUESTS_USER_AGENT = 'Mozilla/5.0 (Linux; Android 10; SM-G975F) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Mobile Safari/537.36'
# 从网页提取内容的最大字符数，防止上下文过长，影响AI处理效率和成本
MAX_WEB_CONTENT_LENGTH = 2000

# 定时重启配置
ENABLE_SCHEDULED_RESTART = True
RESTART_INTERVAL_HOURS = 2.0
RESTART_INACTIVITY_MINUTES = 15

# 强制移除括号当中的内容
REMOVE_PARENTHESES = False

# 是否使用辅助模型
ENABLE_ASSISTANT_MODEL = True
ASSISTANT_BASE_URL = 'https://api.deepseek.com'
ASSISTANT_MODEL = ''
ASSISTANT_API_KEY = ''
ASSISTANT_TEMPERATURE = 0.3
ASSISTANT_MAX_TOKEN = 1000
USE_ASSISTANT_FOR_MEMORY_SUMMARY = False

# 敏感词处理配置
# 开启后遇到敏感词时自动清除Memory_Temp文件和聊天上下文
ENABLE_SENSITIVE_CONTENT_CLEARING = True

# 日志级别：'INFO'（默认）或 'DEBUG'
# 排查问题时（例如确认「文件消息有没有进来」）可临时改为 'DEBUG'，能看到 [入站消息] 等日志。
# ⚠️ 警告：'DEBUG' 会同时打开 wxautox 库内部的监听/轮询调试日志，心跳和消息轮询会
#         大量刷屏（实测淹没有用信息）。因此仅在排查特定问题时短时开启，查完改回 'INFO'。
LOG_LEVEL = 'INFO'

# 表情 token 处理开关
# 开启后：
#   - 微信官方表情写法（如 [叹气]）会作为真表情发送；
#   - 模型自创且无法识别的 token（如 [sigh]）会被归一化或剔除，不再以文字形式发给用户。
# 关闭后：表情 token 一律按普通文字发送（回到修复前的行为）。
ENABLE_STICKER_TOKENS = True

# （角色论坛功能已移除，原 ENABLE_FORUM_CUSTOM_MODEL / FORUM_* 配置项一并删除）

# ============================================================
# 文档阅读功能（读懂用户发来的 .md / .txt / 代码 / PDF / Word / Excel / PPT）
# 实现见 wechatbot/documents.py
# ============================================================
# 总开关：关闭后文件消息会被忽略（仅记录日志，不回复）
ENABLE_DOCUMENT_READING = True
# 单个文件体积上限（MB）。超过则拒绝解析并提示用户；取不到文件大小时按拒绝处理（安全优先）
DOCUMENT_MAX_FILE_MB = 20
# 全文注入的最大字符数。超过则改为「骨架视图 + 可选摘要」，避免撑爆模型上下文
DOCUMENT_INLINE_MAX_CHARS = 12000
# 超长文档是否调用辅助模型生成摘要（需要 ENABLE_ASSISTANT_MODEL = True）
DOCUMENT_USE_ASSISTANT_SUMMARY = True
# 允许读取的扩展名白名单。留空 [] 表示使用内置白名单（文本/代码/PDF/Office）
DOCUMENT_ALLOWED_EXTS = []
# 解析完成后是否删除微信下载目录里的原文件（False = 保留，便于后续追问与排查）
DOCUMENT_CLEANUP_AFTER_PARSE = False
# 单个文件解析超时（秒），防止畸形文件卡死消息主循环
DOCUMENT_PARSE_TIMEOUT = 30
# 骨架视图：结构大纲最多条目数 / 开头原文最大字符数 / 抽样片段条数
DOCUMENT_OUTLINE_MAX_LINES = 60
DOCUMENT_HEAD_CHARS = 4000
DOCUMENT_SAMPLE_LINES = 40
# 文档缓存最多保留份数（按用户+文件内容哈希缓存，追问时无需重发文件）
DOCUMENT_CACHE_MAX_FILES = 200

# ── 文件下载超时（服务器部署时可调；用环境变量覆盖，无需改本文件）──────────
# 微信里「未下载」的文件需要先被"点一下"才会开始下载。wxautox 的
# FileMessage.download(dir_path=..., force_click=..., timeout=...) 会自己完成
# 这个点击动作，因此服务器上可以全自动，不需要人工远程操作。
# 想调整等待时长，在启动前设环境变量（Run.bat 里 set 或系统环境变量）：
#   DOCUMENT_DOWNLOAD_TIMEOUT       单次 download 等待秒数（默认 30）
#   DOCUMENT_DOWNLOAD_HARD_EXTRA    线程级硬上限的余量（默认 10）
#   DOCUMENT_DOWNLOAD_TOTAL_BUDGET  单条文件消息总预算秒数（默认 90）
# 说明：总预算越小，"卡住的文件"占用消息处理线程的时间越短，但大文件更容易失败。
