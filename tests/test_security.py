"""
wechatbot/security.py 行为测试（离线，mock requests）

重点验证迁移中真正有风险的「懒加载 + 失败不缓存」语义：

  1. 首次调用会拉取黑名单；成功后**缓存**（第二次不再发请求）
  2. 拉取失败时**不缓存**（下次会重试），且一律**放行**（返回 False）
  3. 域名提取的两种形式：'https://host:port/path' 与 'host:port'
  4. 空 base_url 直接放行
  5. 与原 bot.py 的公开名/私有名都可用
"""

import os
import sys
import types

# 动态推导项目根（不要写死绝对路径，否则目录改名/搬移后测试会失效）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wechatbot import security as S  # noqa: E402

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


def reset_cache():
    S._BLACKLIST_FETCHED = False
    S._BLACKLIST_STRINGS = None


class FakeResp:
    def __init__(self, payload, fail=False):
        self._payload = payload
        self._fail = fail

    def raise_for_status(self):
        if self._fail:
            raise RuntimeError("模拟 HTTP 错误")

    def json(self):
        return self._payload


calls = []


def install_fake_get(payload, fail=False):
    def fake_get(url, timeout=None):
        calls.append((url, timeout))
        return FakeResp(payload, fail=fail)
    S.requests.get = fake_get


real_get = S.requests.get

print("=== 1) 对外接口 ===")
check("is_base_url_untrusted 存在", callable(getattr(S, "is_base_url_untrusted", None)))
check("保留原私有名 _is_base_url_untrusted", callable(getattr(S, "_is_base_url_untrusted", None)))
check("保留原私有名 _fetch_untrusted_providers", callable(getattr(S, "_fetch_untrusted_providers", None)))
check("两个名字指向同一实现",
      S._is_base_url_untrusted is S.is_base_url_untrusted)

print("\n=== 2) 成功拉取后缓存（关键语义）===")
reset_cache()
calls.clear()
install_fake_get({"data": ["evil.example.com", "Bad.Provider.Top"]})
r1 = S.is_base_url_untrusted("https://evil.example.com/v1")
r2 = S.is_base_url_untrusted("https://evil.example.com/v1")
check("命中黑名单返回 True", r1 is True, r1)
check("第二次调用命中缓存（只请求一次）", len(calls) == 1, f"请求 {len(calls)} 次")
check("查询 URL 正确", calls and calls[0][0].endswith("/black"), calls[:1])
check("超时为 3 秒（与原版一致）", calls and calls[0][1] == 3, calls[:1])
check("黑名单已转为小写", S._BLACKLIST_STRINGS == ["evil.example.com", "bad.provider.top"],
      S._BLACKLIST_STRINGS)

print("\n=== 3) 大小写不敏感比对 ===")
check("大写域名也能命中", S.is_base_url_untrusted("https://EVIL.EXAMPLE.COM/x") is True)

print("\n=== 4) 不在黑名单 → False ===")
check("正常服务商放行", S.is_base_url_untrusted("https://api.deepseek.com") is False)

print("\n=== 5) 拉取失败：不缓存 + 放行（关键语义）===")
reset_cache()
calls.clear()
install_fake_get({}, fail=True)
r = S.is_base_url_untrusted("https://evil.example.com")
check("失败时放行（返回 False）", r is False, r)
check("失败时未置缓存标志", S._BLACKLIST_FETCHED is False, S._BLACKLIST_FETCHED)
check("失败时黑名单为 None", S._BLACKLIST_STRINGS is None, S._BLACKLIST_STRINGS)
first_calls = len(calls)
S.is_base_url_untrusted("https://evil.example.com")
check("失败后会重试（请求次数增加）", len(calls) > first_calls, f"{first_calls} -> {len(calls)}")

print("\n=== 6) 数据格式异常时按空黑名单处理 ===")
reset_cache()
calls.clear()
install_fake_get({"data": "not-a-list"})
r = S.is_base_url_untrusted("https://evil.example.com")
check("data 非列表 → 空黑名单 → 放行", r is False, r)
check("已缓存为空列表", S._BLACKLIST_FETCHED is True and S._BLACKLIST_STRINGS == [],
      S._BLACKLIST_STRINGS)

print("\n=== 7) 域名提取的两种形式 ===")
reset_cache()
install_fake_get({"data": ["host.example.com", "withport.example.com:8443"]})
check("完整 URL 命中", S.is_base_url_untrusted("https://host.example.com/v1/chat") is True)
check("带端口 URL 命中（host:port 形式）",
      S.is_base_url_untrusted("https://withport.example.com:8443/v1") is True)
check("无协议形式命中", S.is_base_url_untrusted("host.example.com") is True)

print("\n=== 8) 边界 ===")
check("空字符串直接放行", S.is_base_url_untrusted("") is False)
check("None 直接放行", S.is_base_url_untrusted(None) is False)
reset_cache()
calls.clear()
install_fake_get({"data": []})
calls_before = len(calls)
S.is_base_url_untrusted("")
check("空输入不触发请求", len(calls) == calls_before, len(calls))

# 还原
S.requests.get = real_get
reset_cache()

print("\n" + "=" * 60)
print(f"通过 {PASS} 项，失败 {FAIL} 项")
if FAILED:
    print("失败项：" + ", ".join(FAILED))
print("=" * 60)
sys.exit(1 if FAIL else 0)
