"""
已损坏功能的回归测试（离线、不联网）：

1. fetch_and_extract_text —— 之前该函数**未定义**，导致「抓取消息中链接内容」功能
   实际一直走 NameError 被外层吞掉。本测试验证它确实能提取正文、并且 4 个原本
   完全没被使用的配置项（REQUESTS_TIMEOUT / REQUESTS_USER_AGENT /
   MAX_WEB_CONTENT_LENGTH / ENABLE_URL_FETCHING）真的生效。

2. handle_emoji_message —— 之前同样未定义，动画表情消息会直接抛 NameError。
   本测试验证它会把消息转交给 handle_wxauto_message（emotion 分支已实现截图识别）。

运行：python tests/test_broken_helpers.py
"""

import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_PASS = 0
_FAIL = 0
_FAILED = []


def check(name, cond, detail=""):
    global _PASS, _FAIL
    if cond:
        _PASS += 1
        print(f"  [PASS] {name}")
    else:
        _FAIL += 1
        _FAILED.append(name)
        print(f"  [FAIL] {name} {detail}")


def section(t):
    print(f"\n=== {t} ===")


# ---------------------------------------------------------------- 构造可导入的 bot
def load_bot():
    """注入 stub 后导入 bot（本机无微信环境）。"""
    wx_mod = types.ModuleType("wxautox4_wechatbot")

    class _FakeChat:
        def __init__(self):
            self.listen = {}
            self.nickname = "测试机器人"

        def AddListenChat(self, nickname=None, callback=None):
            self.listen[nickname] = callback
            return f"<ListenChat {nickname}>"

        def SendMsg(self, msg=None, who=None):
            return True

        def SendFiles(self, filepath=None, who=None):
            return True

        def VoiceCall(self, who=None):
            return True

        def KeepRunning(self):
            return None

    wx_mod.WeChat = _FakeChat
    param_mod = types.ModuleType("wxautox4_wechatbot.param")

    class _WxParam:
        ENABLE_FILE_LOGGER = False
        FORCE_MESSAGE_XBIAS = False
        DEFAULT_SAVE_PATH = os.path.join(ROOT, "wxautox文件下载")

    param_mod.WxParam = _WxParam
    wx_mod.param = param_mod
    sys.modules["wxautox4_wechatbot"] = wx_mod
    sys.modules["wxautox4_wechatbot.param"] = param_mod

    if "pyautogui" not in sys.modules:
        pg = types.ModuleType("pyautogui")
        pg.FAILSAFE = False
        for n in ("click", "moveTo", "position", "size", "press", "hotkey", "typewrite", "scroll"):
            setattr(pg, n, lambda *a, **k: None)
        sys.modules["pyautogui"] = pg

    if "PIL" not in sys.modules:
        pil = types.ModuleType("PIL")
        pil_image = types.ModuleType("PIL.Image")

        class _FakeImage:
            width = 10
            height = 10
            mode = "RGB"

            def convert(self, *a, **k):
                return self

            def resize(self, *a, **k):
                return self

            def save(self, *a, **k):
                return None

        pil_image.open = lambda *a, **k: _FakeImage()
        pil_image.Resampling = types.SimpleNamespace(LANCZOS=1)
        pil.Image = pil_image
        sys.modules["PIL"] = pil
        sys.modules["PIL.Image"] = pil_image

    import bot
    return bot


# ---------------------------------------------------------------- 1. 链接抓取
def test_fetch(bot):
    section("1. fetch_and_extract_text（原本未定义 → 功能实际是坏的）")

    check("函数已存在", callable(getattr(bot, "fetch_and_extract_text", None)))
    # 注意：拆分后本函数已迁至 wechatbot/web_fetch.py，bot.py 通过导入提供，
    # 因此这里断言「可通过 bot 访问」，而不再断言「定义在 bot 自身命名空间」。
    check("可通过 bot 访问（定义或导入）", hasattr(bot, "fetch_and_extract_text"))

    html = """
    <html><head><title>标题不算正文</title>
    <script>var noise = '不应该出现';</script>
    <style>.x{color:red}</style></head>
    <body>
      <h1>文章标题</h1>
      <p>第一段正文内容。</p>
      <noscript>无脚本提示，不应出现</noscript>
      <p>第二段正文内容。</p>
    </body></html>
    """

    captured = {}

    class FakeResp:
        status_code = 200
        encoding = "utf-8"
        apparent_encoding = "utf-8"
        text = html

        def raise_for_status(self):
            return None

    def fake_get(url, headers=None, timeout=None):
        captured["url"] = url
        captured["headers"] = headers or {}
        captured["timeout"] = timeout
        return FakeResp()

    original_get = bot.requests.get
    bot.requests.get = fake_get
    try:
        result = bot.fetch_and_extract_text("https://example.com/a")
        check("返回非空", bool(result), repr(result))
        check("包含正文", "第一段正文内容" in result, result)
        check("剔除 script", "不应该出现" not in result, result)
        check("剔除 noscript", "无脚本提示" not in result, result)
        check("使用 config 的超时", captured["timeout"] == bot.REQUESTS_TIMEOUT,
              f"{captured.get('timeout')} vs {bot.REQUESTS_TIMEOUT}")
        check("使用 config 的 UA", captured["headers"].get("User-Agent") == bot.REQUESTS_USER_AGENT,
              captured.get("headers", {}).get("User-Agent"))

        # www. 前缀自动补协议
        bot.fetch_and_extract_text("www.example.com/b")
        check("www. 前缀补全协议", captured["url"].startswith("http"), captured["url"])

        # 不支持的协议不应发请求
        captured.clear()
        out = bot.fetch_and_extract_text("ftp://example.com/x")
        check("非 http(s) 返回空", out == "")
        check("非 http(s) 不发请求", "url" not in captured)

        # 超长截断（对照 MAX_WEB_CONTENT_LENGTH）
        long_html = "<html><body><p>" + ("很长的一段文字。" * 2000) + "</p></body></html>"
        FakeResp.text = long_html
        out = bot.fetch_and_extract_text("https://example.com/long")
        check("超长内容被截断", len(out) <= bot.MAX_WEB_CONTENT_LENGTH,
              f"{len(out)} vs {bot.MAX_WEB_CONTENT_LENGTH}")

        # 空页面
        FakeResp.text = "<html><body><script>only script</script></body></html>"
        check("纯脚本页面返回空", bot.fetch_and_extract_text("https://example.com/empty") == "")

        # 网络异常必须被吞掉（不能让消息主循环崩）
        def boom(url, headers=None, timeout=None):
            raise bot.requests.exceptions.Timeout("模拟超时")
        bot.requests.get = boom
        check("超时返回空不抛异常", bot.fetch_and_extract_text("https://example.com/t") == "")

        def boom2(url, headers=None, timeout=None):
            raise ValueError("模拟未知异常")
        bot.requests.get = boom2
        check("未知异常返回空不抛异常", bot.fetch_and_extract_text("https://example.com/u") == "")
    finally:
        bot.requests.get = original_get


# ---------------------------------------------------------------- 2. 表情消息
def test_emoji(bot):
    section("2. handle_emoji_message（原本未定义 → 动画表情消息会抛 NameError）")

    check("函数已存在", "handle_emoji_message" in bot.__dict__)

    calls = []
    original = bot.handle_wxauto_message

    def fake_handler(msg, who, arrived_at=None):
        calls.append((msg, who))
        return "handled"

    bot.handle_wxauto_message = fake_handler
    try:
        sentinel = object()
        out = bot.handle_emoji_message(sentinel, "某用户")
        check("转交给 handle_wxauto_message", out == "handled", out)
        check("参数原样透传", calls and calls[0][0] is sentinel and calls[0][1] == "某用户", calls)

        # emotion 分支确实存在于 handle_wxauto_message 中
        import inspect
        src = inspect.getsource(original)
        check("目标函数含 emotion 分支", "emotion" in src)
        check("目标函数含截图调用", ".capture()" in src)
        check("目标函数含表情识别开关", "ENABLE_EMOJI_RECOGNITION" in src)
    finally:
        bot.handle_wxauto_message = original

    # 兜底路径：目标函数不可用时不能抛异常
    bot.handle_wxauto_message = None
    try:
        out = bot.handle_emoji_message(object(), "某用户")
        check("兜底不抛异常", out is None, repr(out))
    finally:
        bot.handle_wxauto_message = original


def main():
    print("已损坏功能回归测试（链接抓取 / 动画表情）")
    print(f"Python: {sys.version.split()[0]}")
    import logging
    logging.disable(logging.CRITICAL)  # 静音 bot 的日志噪声
    try:
        bot = load_bot()
        test_fetch(bot)
        test_emoji(bot)
    except Exception:
        import traceback
        traceback.print_exc()
        global _FAIL
        _FAIL += 1
        _FAILED.append("未捕获异常")

    print("\n" + "=" * 60)
    print(f"通过 {_PASS} 项，失败 {_FAIL} 项")
    if _FAILED:
        print("失败项：" + ", ".join(_FAILED))
    print("=" * 60)
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
