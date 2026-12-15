# -*- coding: utf-8 -*-
"""入站消息顺序保护（按聊天窗口串行）

问题
----
wxautox 的监听回调跑在线程池里（``WxParam.LISTENER_EXCUTOR_WORKERS``，默认 4），
**同一条聊天的多条消息会并发进入** ``message_listener``：

    用户先发「图片」，紧接着发「文字」
      ├─ 图片回调：msg.download() + 识图 → 阻塞数秒到数十秒（识图超时 30s，最多重试 2 次）
      └─ 文字回调：另一个线程里瞬间跑完 → 抢先 enqueue

结果 ``user_queues`` 里的顺序变成「文字 → 图片」，AI 看到的顺序与用户实际
发送的顺序相反；``Memory_Temp`` 日志、合并消息里的 ``[第N条]`` 编号也会跟着错。

同样的问题也存在于**文件消息**（文档阅读）：``documents.handle_file_message`` 要先
下载、再解析、超长文档还要调一次模型做摘要，最长可能跑到两三分钟。

修复
----
按聊天窗口（``chat.who``）发号排队：先进入回调的先处理完，后进入的才放行。
「慢消息」（图片/表情/文件）处理期间，同聊天的后续消息会等待，于是日志与队列
都回到真实顺序。

边界
----
- 仍然在原回调线程里处理消息，**不把 msg 对象挪到别的线程**（UIA/COM 对象跨线程不安全）。
- 只影响顺序，不对消息做任何增删改。
- 排队超过 ``max_wait`` 秒仍轮不到 → 记 warning 并强制放行：顺序让位于可用性，
  绝不把机器人卡死。
- 处理中抛异常不会卡住队列（``__exit__`` 一定会推进票号）。
- 不同聊天窗口互不影响，各排各的队。

本模块在导入期不做 IO、不启动线程，只提供纯逻辑。
"""

import logging
import threading
import time

logger = logging.getLogger(__name__)

__all__ = [
    "message_contains_image",
    "message_needs_heavy_processing",
    "chat_lane",
    "MAX_WAIT_SECONDS",
]

# 单条消息最多等前序消息多久（秒）。超过就放行，宁可乱序也不阻塞。
#
# 这个上限要盖住「最慢一条消息」的正常耗时，否则等待者会提前放行、顺序又乱掉：
#   图片/表情：识图 timeout=30s，最多重试 2 次 → 约 90s
#   文件：下载 3 次 × (原生 30s + 线程级余量 10s) = 120s，再叠加解析 30s
#         （config: DOCUMENT_DOWNLOAD_TOTAL_BUDGET / DOCUMENT_PARSE_TIMEOUT）
# 取 180s 覆盖文档的最坏路径。如果觉得「文件下载失败时把后面的消息拖太久」，
# 可以调小——代价是慢文件后面紧跟的消息可能重新出现乱序。
MAX_WAIT_SECONDS = 180.0

# 只走识图的类型
_IMAGE_MSG_TYPES = ("image", "emotion")

# 需要「先下载/截图，再本地处理」的慢类型：图片、动画表情、文件（文档阅读）
_HEAVY_MSG_TYPES = ("image", "emotion", "file")

_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")


def _looks_like_image_path(value):
    """判断某个值是不是图片路径（兼容 str / WindowsPath / 列表）。"""
    if isinstance(value, str):
        return value.lower().endswith(_IMAGE_SUFFIXES)
    if isinstance(value, (list, tuple)):
        return any(_looks_like_image_path(item) for item in value)
    suffix = getattr(value, "suffix", None)   # pathlib.Path / WindowsPath
    if suffix:
        return str(suffix).lower() in _IMAGE_SUFFIXES
    return False


def _merge_has_image(msg):
    """合并转发里是否夹了图片。

    只看 ``msg.content``，**不会**调用 ``msg.get_messages()``——那个调用本身很贵，
    而且 message_listener 后面还会再调一次，不能在这里重复。
    """
    return _looks_like_image_path(getattr(msg, "content", None))


def message_contains_image(msg):
    """这条消息是否需要「先下载/截图、再识图」。

    覆盖：
      - ``image``   普通图片：msg.download() 后识图
      - ``emotion`` 动画表情：msg.capture() 后识图
      - ``merge``   合并转发：内容里夹带图片路径时，同样会逐张识图

    返回 True 不代表一定成功识图（可能下载失败退回 "[图片]"），
    只代表"这条消息的处理链路会阻塞"。

    注意：文件消息（``file``）不算「图片」，但同样慢 —— 判断"会不会阻塞"
    请用 :func:`message_needs_heavy_processing`。
    """
    msg_type = getattr(msg, "type", None)
    if msg_type in _IMAGE_MSG_TYPES:
        return True
    if msg_type == "merge":
        return _merge_has_image(msg)
    return False


def message_needs_heavy_processing(msg):
    """这条消息是否要走「下载 / 截图 / 解析后再入队」的慢链路。

    比 :func:`message_contains_image` 多覆盖 ``file``（文档阅读：下载 → 解析 →
    超长文档再调模型摘要，最坏可达数分钟）。用于计时日志和"为什么后面的消息在等"。

    保守判定：即使 ``ENABLE_DOCUMENT_READING`` 关闭（file 会立刻返回占位文本），
    这里仍返回 True —— 多等一会儿没有副作用，漏判才会导致乱序。
    """
    msg_type = getattr(msg, "type", None)
    if msg_type in _HEAVY_MSG_TYPES:
        return True
    if msg_type == "merge":
        return _merge_has_image(msg)
    return False


class _Lane:
    """单个聊天窗口的排队状态：发号器 + 轮到的票号。"""

    __slots__ = ("cond", "next_ticket", "serving")

    def __init__(self):
        self.cond = threading.Condition()
        self.next_ticket = 0   # 下一个要发出的票号
        self.serving = 0       # 当前轮到谁（正在处理的那张票）


_lanes = {}
_lanes_lock = threading.Lock()


def _get_lane(chat):
    with _lanes_lock:
        lane = _lanes.get(chat)
        if lane is None:
            lane = _Lane()
            _lanes[chat] = lane
        return lane


class chat_lane:
    """按聊天窗口串行化消息处理（上下文管理器）。

    用法::

        with chat_lane(who) as lane:
            if lane.elapsed_wait > 0.5:
                ...   # 说明前面那条消息还在处理（多半是图片/文件）
            handle_message(msg)

    保证：同一个 ``chat`` 内，``with`` 块严格按进入顺序执行，不会重叠。
    """

    def __init__(self, chat, max_wait=None):
        self.chat = chat
        self.max_wait = MAX_WAIT_SECONDS if max_wait is None else float(max_wait)
        self.elapsed_wait = 0.0
        self._lane = None
        self._ticket = None

    def __enter__(self):
        lane = _get_lane(self.chat)
        self._lane = lane
        start = time.monotonic()
        with lane.cond:
            ticket = lane.next_ticket
            lane.next_ticket += 1
            self._ticket = ticket

            deadline = start + self.max_wait
            while lane.serving != ticket:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    # 超时：前面那条卡住了。把自己置为"轮到我了"，强制放行。
                    # 如果已经有别的等待者把自己越过去了（serving > ticket），
                    # 就只放行、不改票号，避免把 serving 往回拨。
                    if lane.serving < ticket:
                        lane.serving = ticket
                        lane.cond.notify_all()
                    logger.warning(
                        "入站消息排队超时(%.0fs)，已强制放行：chat=%r, ticket=%d, serving=%d",
                        self.max_wait, self.chat, ticket, lane.serving,
                    )
                    break
                lane.cond.wait(remaining)

        self.elapsed_wait = time.monotonic() - start
        return self

    def __exit__(self, exc_type, exc, tb):
        lane = self._lane
        if lane is None:
            return False
        with lane.cond:
            # 只有"当前轮到的那张票"才有资格推进；
            # 若自己已被超时机制越过，这里就不动（否则会把后来者卡死）。
            if lane.serving == self._ticket:
                lane.serving = self._ticket + 1
                lane.cond.notify_all()
        return False
