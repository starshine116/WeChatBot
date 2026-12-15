"""
端到端验证：表情 token 处理是否真的接进了 send_reply。

做法：stub 掉微信，真实调用 bot.send_reply()，检查实际发出去的「动作序列」：
    - [sigh]        -> 应发出 sticker 动作，内容为 [叹气]
    - [叹气]        -> 应发出 sticker 动作
    - 怎么没影了[sigh] -> 应发出 text，内容含 [叹气]，不含字面 [sigh]
    - [极度崩溃]     -> 应被剔除，不出现该 token
    - [附录]        -> 应原样保留（正文不误伤）
    - ENABLE_STICKER_TOKENS=False -> 退回旧行为（全部当文字）
"""

import os
import sys
import types

# 动态推导项目根（不要写死绝对路径，否则目录改名/搬移后测试会失效）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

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


# ---------- stub 微信 ----------
sent = []          # 记录所有 SendMsg 调用
tickles = []

wx_mod = types.ModuleType("wxautox4_wechatbot")


class _FakeChat:
    def __init__(self):
        self.listen = {}
        self.nickname = "测试机器人"

    def AddListenChat(self, nickname=None, callback=None):
        return "ok"

    def SendMsg(self, msg=None, who=None):
        sent.append(msg)
        return True

    def SendFiles(self, filepath=None, who=None):
        sent.append(("FILE", filepath))
        return True

    def VoiceCall(self, who=None):
        return True

    def KeepRunning(self):
        pass


wx_mod.WeChat = _FakeChat
param_mod = types.ModuleType("wxautox4_wechatbot.param")


class _WxParam:
    ENABLE_FILE_LOGGER = False
    FORCE_MESSAGE_XBIAS = False
    DEFAULT_SAVE_PATH = "."


param_mod.WxParam = _WxParam
wx_mod.param = param_mod
sys.modules["wxautox4_wechatbot"] = wx_mod
sys.modules["wxautox4_wechatbot.param"] = param_mod

pg = types.ModuleType("pyautogui")
pg.FAILSAFE = False
for f in ("click", "moveTo", "position", "size", "press", "hotkey", "typewrite", "scroll"):
    setattr(pg, f, lambda *a, **k: None)
sys.modules["pyautogui"] = pg

pil = types.ModuleType("PIL")
pim = types.ModuleType("PIL.Image")


class _I:
    width = 10
    height = 10
    mode = "RGB"

    def convert(self, *a, **k):
        return self

    def resize(self, *a, **k):
        return self

    def save(self, *a, **k):
        pass


pim.open = lambda *a, **k: _I()
pim.Resampling = types.SimpleNamespace(LANCZOS=1)
pil.Image = pim
sys.modules["PIL"] = pil
sys.modules["PIL.Image"] = pim

import logging  # noqa: E402
logging.disable(logging.CRITICAL)

import bot  # noqa: E402

print("=== 前置检查 ===")
check("bot 已导入 stickers", hasattr(bot, "sticker_util"))
check("ENABLE_STICKER_TOKENS 默认开启", getattr(bot, "ENABLE_STICKER_TOKENS", None) is True)

# 关掉随机延迟与表情包，聚焦 token 行为
bot.AVERAGE_TYPING_SPEED = 0
bot.RANDOM_TYPING_SPEED_MIN = 0
bot.RANDOM_TYPING_SPEED_MAX = 0
bot.ENABLE_EMOJI_SENDING = False


def real_sleep(*a, **k):
    pass


import time as _t  # noqa: E402
_orig_sleep = _t.sleep
_t.sleep = real_sleep
try:
    import bot as _b
    _b.time.sleep = real_sleep
except Exception:
    pass


def run(reply_text):
    """调用 send_reply，返回本次实际发送的序列。"""
    sent.clear()
    tickles.clear()
    try:
        bot.send_reply("测试用户", "测试用户", "测试用户", "原始消息", reply_text)
    except Exception as e:
        print(f"    (send_reply 抛异常: {type(e).__name__}: {e})")
    return list(sent)


print("\n=== 1) 整段表情 token ===")
out = run("[sigh]")
print(f"    实际发送: {out}")
check("[sigh] 发出 [叹气]（归一化）", any(x == "[叹气]" for x in out), out)
check("[sigh] 不再以字面形式发出", "[sigh]" not in out, out)

out = run("[叹气]")
check("[叹气] 原样作为表情发出", any(x == "[叹气]" for x in out), out)

print("\n=== 2) 句中的自创 token（v1.04 的真实场景）===")
out = run("游戏打完了没\\说好的出来透气呢\\怎么没影了[sigh]")
print(f"    实际发送: {out}")
joined = " | ".join(str(x) for x in out)
check("细分段仍发出", len(out) >= 3, out)
check("不再含字面 [sigh]", "[sigh]" not in joined, joined)
check("已归一为 [叹气]", "[叹气]" in joined, joined)
check("前两段内容完好", any("游戏打完了没" in str(x) for x in out) and
      any("说好的出来透气呢" in str(x) for x in out), out)

print("\n=== 3) 无效 token 剔除 ===")
out = run("你在说什么[极度崩溃]呢")
joined = " | ".join(str(x) for x in out)
print(f"    实际发送: {out}")
check("[极度崩溃] 被剔除", "[极度崩溃]" not in joined, joined)
check("其余文字保留", "你在说什么" in joined and "呢" in joined, joined)

print("\n=== 4) 不误伤正文 ===")
for text in ["见 [附录] 说明", "价格是 [100] 元吗", "数组 [1,2,3] 对吗"]:
    out = run(text)
    joined = " | ".join(str(x) for x in out)
    check(f"正文原样保留: {text!r}", text in joined, joined)

print("\n=== 5) 开关关闭时退回旧行为 ===")
bot.ENABLE_STICKER_TOKENS = False
try:
    out = run("[sigh]")
    joined = " | ".join(str(x) for x in out)
    print(f"    实际发送: {out}")
    check("关闭后 [sigh] 按文字发送（旧行为）", "[sigh]" in joined, joined)
finally:
    bot.ENABLE_STICKER_TOKENS = True

print("\n=== 6) 纯无效 token 不应发出空消息 ===")
out = run("[极度崩溃]")
check("清理后为空则不发空消息", all(str(x).strip() for x in out), out)

# 还原
_t.sleep = _orig_sleep

print("\n" + "=" * 60)
print(f"通过 {PASS} 项，失败 {FAIL} 项")
if FAILED:
    print("失败项：" + ", ".join(FAILED))
print("=" * 60)
sys.exit(1 if FAIL else 0)
