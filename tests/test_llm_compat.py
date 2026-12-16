# -*- coding: utf-8 -*-
"""离线测试：部分 Kimi 模型只允许 temperature=1 的兼容重试。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from wechatbot.llm_compat import temperature_retry_value, create_completion_compat  # noqa: E402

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


kimi_error = "Error code: 400 - {'error': {'message': 'invalid temperature: only 1 is allowed for this model', 'type': 'invalid_request_error'}}"
check("Kimi 提示只允许 1 时返回重试温度 1", temperature_retry_value(kimi_error, 0.2) == 1)
check("已经是 1 时不再重复重试", temperature_retry_value(kimi_error, 1) is None and temperature_retry_value(kimi_error, 1.0) is None)
check("无关 400 不误判为温度问题", temperature_retry_value("invalid image format", 0.2) is None)
check("上下文长度错误不重试", temperature_retry_value("maximum context length exceeded", 0.8) is None)


class FakeLogger:
    def __init__(self):
        self.warnings = []

    def warning(self, msg, *a, **k):
        self.warnings.append(msg)


calls = []
logger = FakeLogger()


def create_then_succeed(**kwargs):
    calls.append(dict(kwargs))
    if kwargs.get("temperature") != 1:
        raise RuntimeError(kimi_error)
    return "ok"

result = create_completion_compat(create_then_succeed, logger=logger, model="kimi-k3.1-pro", messages=[{"role": "user", "content": "hi"}], temperature=0.2, max_tokens=100)
check("兼容包装器自动重试后返回成功", result == "ok")
check("只重试一次且第二次 temperature=1", len(calls) == 2 and calls[0]["temperature"] == 0.2 and calls[1]["temperature"] == 1)
check("其余调用参数保持不变", calls[1]["model"] == "kimi-k3.1-pro" and calls[1]["max_tokens"] == 100 and calls[1]["messages"] == calls[0]["messages"])
check("记录兼容调整日志", len(logger.warnings) == 1)

non_temp_calls = []


def create_other_error(**kwargs):
    non_temp_calls.append(1)
    raise RuntimeError("server unavailable")


thrown = False
try:
    create_completion_compat(create_other_error, temperature=0.2, max_tokens=1)
except RuntimeError as e:
    thrown = "server unavailable" in str(e)
check("非温度错误原样抛出且不偷偷重试", thrown and len(non_temp_calls) == 1)

print("\n" + "=" * 60)
print(f"通过 {PASS} 项，失败 {FAIL} 项")
if FAILED:
    print("失败项：" + ", ".join(FAILED))
print("=" * 60)
sys.exit(1 if FAIL else 0)
