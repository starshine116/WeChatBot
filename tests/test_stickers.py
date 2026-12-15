# -*- coding: utf-8 -*-
"""
wechatbot/stickers.py 测试（离线）

重点覆盖 v1.04 实际发生的问题：模型自创的 `[sigh]` 被当文字发给用户。
同时确保**不误伤正常文本**（这是本功能最大的风险）。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wechatbot import stickers as S  # noqa: E402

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


print("=== 1) 官方表情表 ===")
check("表情表非空", len(S.OFFICIAL_STICKERS) > 100, len(S.OFFICIAL_STICKERS))
check("含 [叹气]（sigh 的官方写法）", "[叹气]" in S.OFFICIAL_STICKERS)
check("含 [微笑]/[流泪]/[睡]", all(x in S.OFFICIAL_STICKERS for x in ("[微笑]", "[流泪]", "[睡]")))

print("\n=== 2) 官方 token 识别（大小写不敏感）===")
check("is_official_sticker('[叹气]')", S.is_official_sticker("[叹气]"))
check("is_official_sticker('[微笑]')", S.is_official_sticker("[微笑]"))
check("is_official_sticker('[ok]') 大小写", S.is_official_sticker("[ok]"))
check("非表情 [图片] 不算", not S.is_official_sticker("[图片]"))
check("空串不算", not S.is_official_sticker(""))
check("非方括号不算", not S.is_official_sticker("叹气"))

print("\n=== 3) 别名归一化（核心修复）===")
check("[sigh] -> [叹气]", S.normalize_token("[sigh]") == "[叹气]")
check("[SIGH] 大小写 -> [叹气]", S.normalize_token("[SIGH]") == "[叹气]")
check("[cry] -> [流泪]", S.normalize_token("[cry]") == "[流泪]")
check("[thumbsup] -> [强]", S.normalize_token("[thumbsup]") == "[强]")
check("官方 token 原样返回", S.normalize_token("[叹气]") == "[叹气]")
check("[ 叹气 ] 去空格", S.normalize_token("[ 叹气 ]") == "[叹气]")
check("自创且无别名 -> None", S.normalize_token("[量子纠缠]") is None)
check("[tickle] 不是表情（控制 token）", S.normalize_token("[tickle]") is None)

print("\n=== 4) 整段判定（extract_sticker_token）===")
check("纯 [sigh] -> [叹气]", S.extract_sticker_token("[sigh]") == "[叹气]")
check("带尾标点 [sigh]。 -> [叹气]", S.extract_sticker_token("[sigh]。") == "[叹气]")
check("带空格 [sigh] -> [叹气]", S.extract_sticker_token("  [sigh]  ") == "[叹气]")
check("句中的 [sigh] 不算整段", S.extract_sticker_token("怎么没影了[sigh]") is None)
check("纯文本不算", S.extract_sticker_token("你好呀") is None)
check("[图片] 不算表情", S.extract_sticker_token("[图片]") is None)

print("\n=== 5) 无效 token 清理（防泄漏）===")
cleaned, removed = S.strip_invalid_tokens("怎么没影了[sigh]")
check("孤立自创 token 被归一", "[sigh]" not in cleaned and "[叹气]" in cleaned, repr(cleaned))
cleaned, removed = S.strip_invalid_tokens("真的吗[极度崩溃]哈哈")
check("情绪类无效 token 被删除", "[极度崩溃]" not in cleaned, repr(cleaned))
check("删除后其余文字保留", "真的吗" in cleaned and "哈哈" in cleaned, repr(cleaned))
check("记录了被删 token", "[极度崩溃]" in removed, removed)

print("\n=== 5b) 有意的保守边界（宁可漏网，不毁正文）===")
# 中文名词短语即使带方括号也**不**当表情清理 —— 因为无法与正文区分
for neutral in ["[量子纠缠]", "[胡说八道]", "[附录]", "[附录说明]"]:
    cleaned, removed = S.strip_invalid_tokens(f"这是{neutral}吧")
    check(f"名词短语保留不删: {neutral}", neutral in cleaned, f"-> {cleaned!r}")
# ASCII 自创词走归一，一般不会漏网；未收录的英文词才会被删
cleaned, removed = S.strip_invalid_tokens("真是[whatever]啊")
check("未收录的英文自创 token 被删", "[whatever]" not in cleaned, repr(cleaned))

print("\n=== 6) 不误伤：合法表情 / 正常文本 / 系统内容 ===")
cleaned, removed = S.strip_invalid_tokens("今天好累[叹气]")
check("官方表情保留", "[叹气]" in cleaned, repr(cleaned))
check("官方表情不算被删", removed == [], removed)

for text in ["你好呀", "价格是 [100] 元吗", "见 [附录] 说明", "数组 [1,2,3] 对吗"]:
    cleaned, removed = S.strip_invalid_tokens(text)
    check(f"普通文本不被改动: {text!r}", cleaned == text, f"-> {cleaned!r} removed={removed}")

# 系统注入内容绝不能动（这些是发给模型的内容，不是模型输出）
for sys_text in ["[图片识别结果]: 一只猫", "[群聊消息-来自群'测试群'-发送者:张三]:你好",
                 "[语音消息]: 今天天气不错", "[合并转发消息]:\n[2026-01-01] 李四: 收到"]:
    cleaned, removed = S.strip_invalid_tokens(sys_text)
    check(f"系统内容保持原样: {sys_text[:16]!r}", removed == [], f"removed={removed}")

print("\n=== 7) process_part（发送端接口）===")
sticker, text = S.process_part("[sigh]")
check("整段表情 -> sticker=[叹气]", sticker == "[叹气]", sticker)
check("整段表情 -> 文本为空", text == "", repr(text))

sticker, text = S.process_part("今天好累[叹气]")
check("句中官方表情 -> 不是整段表情", sticker is None, sticker)
check("句中官方表情 -> 文本保留 token", "[叹气]" in text, repr(text))

sticker, text = S.process_part("怎么没影了[sigh]")
check("句中自创 token -> 归一为官方写法（微信可渲染）", "[叹气]" in text, repr(text))

sticker, text = S.process_part("你在说什么[非常困惑]呢")
check("句中情绪类无效 token -> 被剔除", "[非常困惑]" not in text, repr(text))
check("剔除后句子仍通顺", "你在说什么" in text and "呢" in text, repr(text))

sticker, text = S.process_part("")
check("空串安全", sticker is None and text == "")

print("\n=== 8) v1.04 真实回归用例 ===")
real = "游戏打完了没\\说好的出来透气呢\\怎么没影了[sigh]"
parts = real.split("\\")
results = [S.process_part(p) for p in parts]
check("三段都被处理", len(results) == 3)
check("第3段不再含字面 [sigh]", "[sigh]" not in results[2][1], repr(results[2]))
check("第3段归一为 [叹气]", "[叹气]" in results[2][1], repr(results[2]))
check("前两段不受影响", results[0][1] == "游戏打完了没" and results[1][1] == "说好的出来透气呢")

print("\n" + "=" * 60)
print(f"通过 {PASS} 项，失败 {FAIL} 项")
if FAILED:
    print("失败项：" + ", ".join(FAILED))
print("=" * 60)
sys.exit(1 if FAIL else 0)
