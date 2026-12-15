# -*- coding: utf-8 -*-
"""入站消息顺序保护（wechatbot/inbound_order.py）的离线测试

为什么需要这个文件：
    「用户先发图片、再发文字，后台却先收到文字」是一个真实的线上缺陷。
    根因是 wxautox 的回调跑在 4 线程的线程池里（WxParam.LISTENER_EXCUTOR_WORKERS），
    图片在下载+识图时，后一条文字会被另一个线程抢先处理并入队。
    修复靠 chat_lane 把同一聊天窗口的消息串行化，因此必须把「顺序」钉死。

覆盖：
    1. message_contains_image 对 image / emotion / merge / 文本的判断
    2. 同一聊天窗口：先到的先处理，后到的必须等（这就是被修复的 bug）
    3. 不同聊天窗口互不阻塞
    4. 处理中抛异常不会把队列卡死
    5. 排队超时会强制放行，且之后队列仍然可用

运行：python tests/test_inbound_order.py
    退出码 0 = 全部通过
"""

import logging
import os
import sys
import threading
import time
import types

logging.disable(logging.CRITICAL)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from wechatbot.inbound_order import (  # noqa: E402
    chat_lane,
    message_contains_image,
    message_needs_heavy_processing,
)

PASS = FAIL = 0
FAILED = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [通过] %s" % name)
    else:
        FAIL += 1
        FAILED.append(name)
        print("  [失败] %s%s" % (name, ("  <- " + detail) if detail else ""))


def _msg(msg_type, content="", attr="friend"):
    return types.SimpleNamespace(type=msg_type, content=content, attr=attr)


def _path(suffix):
    """模拟 wxautox 合并消息里的 WindowsPath。"""
    return types.SimpleNamespace(suffix=suffix, __str__=lambda self: "C:/x/img" + suffix)


def test_detector():
    print("\n[1] message_contains_image / message_needs_heavy_processing")
    check("普通图片 image -> True", message_contains_image(_msg("image", "C:/a.png")) is True)
    check("动画表情 emotion -> True", message_contains_image(_msg("emotion", "abc")) is True)
    check("纯文本 text -> False", message_contains_image(_msg("text", "照片")) is False)
    check("语音 voice -> False", message_contains_image(_msg("voice", "x")) is False)
    check("合并转发(文本) -> False", message_contains_image(_msg("merge", "聊天记录")) is False)
    check("合并转发(图片路径 str) -> True",
          message_contains_image(_msg("merge", "C:/x/img.JPG")) is True)
    check("合并转发(Path 对象) -> True",
          message_contains_image(_msg("merge", [_path(".png")])) is True)
    check("没有 type 属性 -> False", message_contains_image(types.SimpleNamespace()) is False)

    # 文件消息：不算图片，但同样要「先下载/解析再入队」
    check("文件 file 不算图片", message_contains_image(_msg("file", "报告.pdf")) is False)
    check("文件 file -> 需要慢处理", message_needs_heavy_processing(_msg("file", "报告.pdf")) is True)
    check("图片 image -> 需要慢处理", message_needs_heavy_processing(_msg("image")) is True)
    check("表情 emotion -> 需要慢处理", message_needs_heavy_processing(_msg("emotion")) is True)
    check("合并转发(图片) -> 需要慢处理",
          message_needs_heavy_processing(_msg("merge", [_path(".jpg")])) is True)
    check("纯文本 text -> 不需要慢处理", message_needs_heavy_processing(_msg("text", "看下这个")) is False)


def test_same_chat_is_ordered():
    """核心回归：图片先到、文字后到，处理顺序必须也是图片先、文字后。"""
    print("\n[2] 同一聊天窗口先到先处理（本次修复的 bug）")
    chat = "chat-order-1"
    order = []
    image_entered = threading.Event()

    def image_worker():
        with chat_lane(chat):
            image_entered.set()
            order.append("image-start")
            time.sleep(0.4)          # 模拟下载 + 识图
            order.append("image-end")

    def text_worker():
        with chat_lane(chat) as lane:
            order.append("text-start")
            order.append("text-waited:%.0f" % (1 if lane.elapsed_wait > 0.1 else 0))

    t1 = threading.Thread(target=image_worker)
    t1.start()
    image_entered.wait(2.0)          # 确保图片先拿到票
    t2 = threading.Thread(target=text_worker)
    t2.start()
    t1.join(5)
    t2.join(5)

    check("顺序为 图片先、文字后",
          order[:2] == ["image-start", "image-end"],
          "实际顺序=%r" % (order,))
    check("文字确实等待过（而不是插到图片前面）",
          order[-1] == "text-waited:1",
          "实际顺序=%r" % (order,))


def test_document_is_ordered():
    """文档消息同理：文件要先下载 + 解析才能入队，后面的文字不能抢到前面。"""
    print("\n[2b] 文件消息（文档阅读）同样先到先处理")
    chat = "chat-order-doc"
    order = []
    doc_entered = threading.Event()

    def doc_worker():
        with chat_lane(chat):
            doc_entered.set()
            order.append("file-start")
            time.sleep(0.5)          # 模拟下载 + 解析（真实场景可能更久）
            order.append("file-end")

    def text_worker():
        with chat_lane(chat) as lane:
            order.append("text-start")
            order.append("text-waited:%d" % (1 if lane.elapsed_wait > 0.1 else 0))

    t1 = threading.Thread(target=doc_worker)
    t1.start()
    doc_entered.wait(2.0)
    t2 = threading.Thread(target=text_worker)
    t2.start()
    t1.join(5)
    t2.join(5)

    check("顺序为 文件先、文字后", order[:2] == ["file-start", "file-end"],
          "实际顺序=%r" % (order,))
    check("文字等待过文件", order[-1] == "text-waited:1", "实际顺序=%r" % (order,))


def test_different_chats_do_not_block():
    print("\n[3] 不同聊天窗口互不阻塞")
    entered = threading.Event()

    def holder():
        with chat_lane("chat-slow"):
            entered.set()
            time.sleep(0.6)

    t = threading.Thread(target=holder)
    t.start()
    entered.wait(2.0)
    started = time.monotonic()
    with chat_lane("chat-other"):
        pass
    elapsed = time.monotonic() - started
    t.join(5)
    check("另一个聊天没有被拖住", elapsed < 0.3, "耗时 %.2fs" % elapsed)


def test_exception_does_not_wedge():
    print("\n[4] 处理中抛异常不会卡死队列")
    chat = "chat-exc"

    def boom():
        with chat_lane(chat):
            raise RuntimeError("模拟处理失败")

    try:
        boom()
    except RuntimeError:
        pass

    started = time.monotonic()
    with chat_lane(chat) as lane:
        pass
    elapsed = time.monotonic() - started
    check("异常之后下一条仍能立刻进入", elapsed < 0.5, "耗时 %.2fs" % elapsed)


def test_timeout_releases():
    print("\n[5] 排队超时强制放行（宁乱序不死锁）")
    chat = "chat-timeout"
    entered = threading.Event()

    def holder():
        with chat_lane(chat):
            entered.set()
            time.sleep(1.2)

    t = threading.Thread(target=holder)
    t.start()
    entered.wait(2.0)

    started = time.monotonic()
    with chat_lane(chat, max_wait=0.2):
        pass
    elapsed = time.monotonic() - started
    check("超时后放行（约 0.2s，而不是等满 1.2s）", 0.15 <= elapsed < 0.8, "耗时 %.2fs" % elapsed)

    started = time.monotonic()
    with chat_lane(chat, max_wait=0.5):
        pass
    elapsed = time.monotonic() - started
    t.join(5)
    check("超时之后队列仍然可用", elapsed < 0.5, "耗时 %.2fs" % elapsed)


def main():
    print("=" * 64)
    print("入站消息顺序保护测试")
    print("=" * 64)
    test_detector()
    test_same_chat_is_ordered()
    test_document_is_ordered()
    test_different_chats_do_not_block()
    test_exception_does_not_wedge()
    test_timeout_releases()

    print("\n" + "=" * 64)
    print("通过 %d 项，失败 %d 项" % (PASS, FAIL))
    if FAILED:
        print("失败项：")
        for name in FAILED:
            print("  - " + name)
    print("=" * 64)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
