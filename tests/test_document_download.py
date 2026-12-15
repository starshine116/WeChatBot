# -*- coding: utf-8 -*-
"""
文档下载健壮性测试（离线，不依赖微信）—— 用例隔离版

为什么重写：上一版所有用例共用一个目录，导致「兜底找最近文件」在失败用例里
误命中前面用例留下的同名文件，把失败误判成成功。这暴露了兜底逻辑的真实风险，
因此本版：
    1. 每个用例一个独立目录，互不干扰
    2. 兜底必须匹配文件名，且收紧到最近 2 分钟
    3. 专门为兜底做正/反两个用例（找到同名文件 / 不应误抓无关文件）
"""

import os
import shutil
import sys
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from wechatbot import documents as D  # noqa: E402

PASS = FAIL = 0
FAILED = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        FAILED.append(name)
        print(f"  [FAIL] {name} {detail}")


BASE = os.path.join(ROOT, "_doctest_tmp", "dl_isolated")
shutil.rmtree(BASE, ignore_errors=True)
_counter = [0]


def fresh_case_dir(name):
    """每个用例一个全新目录，彻底隔离。"""
    _counter[0] += 1
    d = os.path.join(BASE, f"{_counter[0]:02d}_{name}")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    os.chdir(d)
    return d


def make_file(path, content=b"PK\x03\x04" + b"\x00" * 40):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(content)
    return path


class FakeFileMsg:
    type = "file"
    filename = "测试.docx"

    def __init__(self, behavior, payload=None):
        self.behavior = behavior
        self.payload = payload
        self.calls = []

    def download(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        b = self.behavior
        if b == "raise_type_error":
            raise TypeError("download() got an unexpected keyword argument")
        if b == "raise_error":
            raise RuntimeError("模拟下载异常")
        if b == "wxresponse":
            return {"status": "失败", "message": "文件下载失败", "data": None}
        if b == "none":
            return None
        if b == "empty":
            return ""
        if b == "abs_ok":
            return self.payload
        if b == "relative":
            return os.path.basename(self.payload)
        if b == "delayed":
            if len(self.calls) < 3:
                return {"status": "失败", "message": "还在下载", "data": None}
            return self.payload
        return None


print("=== 1) WxResponse（dict）不得被当成路径 ===")
d = fresh_case_dir("wxresponse")
m = FakeFileMsg("wxresponse")
got = D._download_file_message(m, "测试.docx", download_dir=d, retries=1)
check("返回 None（未把 dict 当路径）", got is None, got)
check("确实发起过调用", len(m.calls) > 0)

print("\n=== 2) 正常返回绝对路径 ===")
d = fresh_case_dir("abs_ok")
f = make_file(os.path.join(d, "真实.docx"))
m = FakeFileMsg("abs_ok", payload=f)
check("拿到真实路径", D._download_file_message(m, "真实.docx", download_dir=d, retries=1) == f)

print("\n=== 3) 相对路径需在候选目录解析 ===")
d = fresh_case_dir("relative")
f = make_file(os.path.join(d, "相对.docx"))
m = FakeFileMsg("relative", payload=f)
check("解析为绝对路径", D._download_file_message(m, "相对.docx", download_dir=d, retries=1) == f)

print("\n=== 4) 返回 None / 空串 → 应为 None ===")
for beh in ("none", "empty"):
    d = fresh_case_dir(f"ret_{beh}")
    m = FakeFileMsg(beh)
    got = D._download_file_message(m, "测试.docx", download_dir=d, retries=1)
    check(f"behavior={beh} → None", got is None, got)

print("\n=== 5) TypeError（参数名不兼容）→ 不抛异常、返回 None ===")
d = fresh_case_dir("typeerror")
m = FakeFileMsg("raise_type_error")
try:
    got = D._download_file_message(m, "测试.docx", download_dir=d, retries=1)
    check("不抛异常", True)
    check("返回 None", got is None, got)
except Exception as e:
    check("不抛异常", False, f"{type(e).__name__}: {e}")

print("\n=== 6) 普通异常 → 不抛异常、返回 None ===")
d = fresh_case_dir("exception")
m = FakeFileMsg("raise_error")
check("返回 None", D._download_file_message(m, "测试.docx", download_dir=d, retries=1) is None)

print("\n=== 7) 重试有界（不会无限循环）===")
d = fresh_case_dir("bounded")
m = FakeFileMsg("wxresponse")
t0 = time.time()
got = D._download_file_message(m, "测试.docx", download_dir=d, retries=3)
el = time.time() - t0
check("最终返回 None", got is None, got)
check("调用次数有界", len(m.calls) <= 20, f"{len(m.calls)} 次")
check("耗时可接受（<30s）", el < 30, f"{el:.1f}s")

print("\n=== 8) 迟到的成功 ===")
d = fresh_case_dir("delayed")
f = make_file(os.path.join(d, "迟到.docx"))
m = FakeFileMsg("delayed", payload=f)
check("最终成功", D._download_file_message(m, "迟到.docx", download_dir=d, retries=3) == f)

print("\n=== 9) 目录不存在时自动创建 ===")
d = fresh_case_dir("mkdir_base")
target = os.path.join(d, "全新目录")
m = FakeFileMsg("wxresponse")
D._download_file_message(m, "测试.docx", download_dir=target, retries=1)
check("自动创建目录", os.path.isdir(target), target)

print("\n=== 10) 兜底：应找到同名的刚下载文件 ===")
d = fresh_case_dir("fallback_hit")
f = make_file(os.path.join(d, "测试.docx"))
m = FakeFileMsg("wxresponse")
check("兜底命中同名文件", D._download_file_message(m, "测试.docx", download_dir=d, retries=1) == f)

print("\n=== 11) 兜底：不应误抓无关文件（回归：上版测试在此误判成功）===")
d = fresh_case_dir("fallback_miss")
make_file(os.path.join(d, "完全无关的东西.txt"))   # 名字不匹配
m = FakeFileMsg("wxresponse")
got = D._download_file_message(m, "测试.docx", download_dir=d, retries=1)
check("无关文件不被误抓（返回 None）", got is None, got)

print("\n=== 12) 端到端：下载失败 → 可读提示 ===")
d = fresh_case_dir("e2e_fail")
m = FakeFileMsg("wxresponse")
m.filename = "测试.docx"
out = D.handle_file_message(m, "测试用户", download_dir=d, download_retries=1)
check("返回可读提示", out is not None and "下载失败" in str(out), str(out)[:120])
check("未把 WxResponse 内容写进提示", "status" not in str(out), str(out)[:200])

print("\n=== 13) 端到端：下载成功 + 真实 docx 解析 ===")
d = fresh_case_dir("e2e_ok")
try:
    import docx
    f = os.path.join(d, "端到端.docx")
    doc = docx.Document()
    doc.add_paragraph("端到端测试内容 ABC123")
    doc.save(f)
    m = FakeFileMsg("abs_ok", payload=f)
    m.filename = "端到端.docx"
    out = D.handle_file_message(m, "测试用户", download_dir=d, download_retries=1)
    check("解析出内容", out is not None and "ABC123" in str(out), str(out)[:200])
except ImportError:
    check("解析出内容（跳过：无 python-docx）", True)

print("\n=== 14) 服务器场景：force_click 必须排在最前 ===")
d = fresh_case_dir("force_click_first")
f = make_file(os.path.join(d, "服务器.docx"))
m = FakeFileMsg("abs_ok", payload=f)
D._download_file_message(m, "服务器.docx", download_dir=d, retries=1)
check("确实发起了调用", len(m.calls) > 0)
first = m.calls[0][1] if m.calls else {}
check("第一次调用就带 force_click=True", first.get("force_click") is True, str(first))

print("\n=== 15) 服务器场景：首条签名超时，不得放弃后续（回归重点）===")
# 之前的实现：第一条签名（不带 force_click）在「未下载」文件上超时后
# 直接 break，导致真正的自动化开关 force_click 永远轮不到 ——
# 服务器上表现为「文件永远读不了」。这里锁死该行为。
d = fresh_case_dir("timeout_then_click")
f = make_file(os.path.join(d, "未下载.docx"))


class TimeoutThenClickMsg:
    """非 force_click 调用一律卡住（模拟未下载），只有 force_click 能拿到文件。"""
    type = "file"
    filename = "未下载.docx"

    def __init__(self):
        self.seen = []

    def download(self, *args, **kwargs):
        self.seen.append(dict(kwargs))
        if kwargs.get("force_click"):
            return f
        time.sleep(5)          # 超过下面的硬超时
        return None


_old_t = D._DOWNLOAD_TIMEOUT_SECONDS
_old_e = D._DOWNLOAD_HARD_TIMEOUT_EXTRA
_old_b = D._DOWNLOAD_TOTAL_BUDGET_SECONDS
D._DOWNLOAD_TIMEOUT_SECONDS = 0.3
D._DOWNLOAD_HARD_TIMEOUT_EXTRA = 0.2       # 硬上限 0.5s
D._DOWNLOAD_TOTAL_BUDGET_SECONDS = 10.0
try:
    m = TimeoutThenClickMsg()
    t0 = time.time()
    got = D._download_file_message(m, "未下载.docx", download_dir=d, retries=1)
    el = time.time() - t0
    check("超时后仍继续尝试并最终拿到文件", got == f, got)
    check("总耗时有界", el < 10, f"{el:.1f}s")
finally:
    D._DOWNLOAD_TIMEOUT_SECONDS = _old_t
    D._DOWNLOAD_HARD_TIMEOUT_EXTRA = _old_e
    D._DOWNLOAD_TOTAL_BUDGET_SECONDS = _old_b

print("\n=== 16) 总预算用尽就必须停（不能无限重试）===")
d = fresh_case_dir("budget_stop")
_hang = FakeFileMsg("none")


class AlwaysHangMsg:
    type = "file"
    filename = "永远卡住.docx"

    def __init__(self):
        self.calls = 0

    def download(self, *args, **kwargs):
        self.calls += 1
        time.sleep(5)
        return None


_old_t = D._DOWNLOAD_TIMEOUT_SECONDS
_old_e = D._DOWNLOAD_HARD_TIMEOUT_EXTRA
_old_b = D._DOWNLOAD_TOTAL_BUDGET_SECONDS
D._DOWNLOAD_TIMEOUT_SECONDS = 0.3
D._DOWNLOAD_HARD_TIMEOUT_EXTRA = 0.2
D._DOWNLOAD_TOTAL_BUDGET_SECONDS = 2.0
try:
    m = AlwaysHangMsg()
    t0 = time.time()
    got = D._download_file_message(m, "永远卡住.docx", download_dir=d, retries=3)
    el = time.time() - t0
    check("最终返回 None", got is None, got)
    check("总预算内停止，没有跑满 3 轮 × 6 签名", el < 12, f"{el:.1f}s / {m.calls} 次")
finally:
    D._DOWNLOAD_TIMEOUT_SECONDS = _old_t
    D._DOWNLOAD_HARD_TIMEOUT_EXTRA = _old_e
    D._DOWNLOAD_TOTAL_BUDGET_SECONDS = _old_b

os.chdir(ROOT)
shutil.rmtree(BASE, ignore_errors=True)

print("\n" + "=" * 60)
print(f"通过 {PASS} 项，失败 {FAIL} 项")
if FAILED:
    print("失败项：" + ", ".join(FAILED))
print("=" * 60)
sys.exit(1 if FAIL else 0)
