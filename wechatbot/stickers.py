# -*- coding: utf-8 -*-
"""
微信表情 token 处理（新增功能，用于修复「模型自创 token 被当文字发出去」）

背景（v1.04 实际发生的问题）：
    模型回复 `游戏打完了没\\说好的出来透气呢\\怎么没影了[sigh]`，
    发送端只识别 [tickle] / [tickle_self] / [recall] 三个控制 token，
    其余方括号内容一律按普通文本发送 —— 于是用户收到字面的 "[sigh]"。

    而 `[sigh]` 并不是微信官方表情：wxautox 的 DEFAULT_STICKERS 里
    对应的官方写法是 `[叹气]`。模型是根据 prompt 里教它的方括号 token
    风格（[tickle] 等）**自行发明**了这个 token。

本模块职责：
    1. 维护微信官方表情 token 白名单（优先从 wxautox 动态读取，失败用内置快照）
    2. 把模型常用的英文/口语 token 归一化到官方写法（sigh -> 叹气）
    3. 判断某个方括号片段是否为「合法表情 token」
    4. 清理模型自创的无效 token，避免其以字面形式泄漏给用户

设计取舍（重要，避免误伤正常文本）：
    只清理**明确的方括号 token 形态**（如 `[sigh]`、`[思考]`），
    且必须满足：整段就是一个方括号 token，或后面只跟标点/空白。
    对 `[图片识别结果]`、`[群聊消息-来自群'X'-发送者:Y]` 这类系统注入内容
    一律不动 —— 它们出现在发给模型的内容里，不是模型输出。
"""

import re
from typing import List, Optional, Set, Tuple

from .logging_setup import logger

__all__ = [
    "OFFICIAL_STICKERS",
    "ALIASES",
    "is_official_sticker",
    "normalize_token",
    "extract_sticker_token",
    "strip_invalid_tokens",
    "process_part",
]

# ---------------------------------------------------------------------------
# 内置快照：wxautox4_wechatbot/param.py 的 DEFAULT_STICKERS（113 项，去重后 109）
# 运行时优先从库中动态读取，这里只是兜底，避免库未安装时功能失效。
# ---------------------------------------------------------------------------
_BUILTIN_SNAPSHOT = [
    "[微笑]", "[撇嘴]", "[色]", "[发呆]", "[得意]", "[流泪]", "[害羞]", "[闭嘴]", "[睡]", "[大哭]",
    "[尴尬]", "[发怒]", "[调皮]", "[呲牙]", "[惊讶]", "[难过]", "[囧]", "[抓狂]", "[吐]", "[偷笑]",
    "[愉快]", "[白眼]", "[傲慢]", "[困]", "[惊恐]", "[憨笑]", "[悠闲]", "[咒骂]", "[疑问]", "[嘘]",
    "[晕]", "[衰]", "[骷髅]", "[敲打]", "[再见]", "[擦汗]", "[抠鼻]", "[鼓掌]", "[坏笑]", "[右哼哼]",
    "[鄙视]", "[委屈]", "[快哭了]", "[阴险]", "[亲亲]", "[可怜]", "[笑脸]", "[生病]", "[脸红]", "[破涕为笑]",
    "[恐惧]", "[失望]", "[无语]", "[嘿哈]", "[捂脸]", "[奸笑]", "[机智]", "[皱眉]", "[耶]", "[吃瓜]",
    "[加油]", "[汗]", "[天啊]", "[Emm]", "[社会社会]", "[旺柴]", "[好的]", "[打脸]", "[哇]", "[翻白眼]",
    "[666]", "[让我看看]", "[叹气]", "[苦涩]", "[裂开]", "[嘴唇]", "[爱心]", "[心碎]", "[拥抱]", "[强]",
    "[弱]", "[握手]", "[胜利]", "[抱拳]", "[勾引]", "[拳头]", "[OK]", "[合十]", "[啤酒]", "[咖啡]",
    "[蛋糕]", "[玫瑰]", "[凋谢]", "[菜刀]", "[炸弹]", "[便便]", "[月亮]", "[太阳]", "[庆祝]", "[礼物]",
    "[红包]", "[發]", "[福]", "[烟花]", "[爆竹]", "[猪头]", "[跳跳]", "[发抖]", "[转圈]",
]

# ---------------------------------------------------------------------------
# 别名表：模型爱自创的英文/口语 token -> 微信官方写法
# 依据：v1.04 实际出现过的 [sigh]；其余为同类高频猜测，一并收录
# ---------------------------------------------------------------------------
ALIASES = {
    "[sigh]": "[叹气]",
    "[smile]": "[微笑]",
    "[cry]": "[流泪]",
    "[crying]": "[大哭]",
    "[laugh]": "[偷笑]",
    "[lol]": "[呲牙]",
    "[angry]": "[发怒]",
    "[sad]": "[难过]",
    "[shy]": "[害羞]",
    "[sleep]": "[睡]",
    "[sleepy]": "[睡]",
    "[dizzy]": "[晕]",
    "[confused]": "[疑问]",
    "[surprised]": "[惊讶]",
    "[shock]": "[惊讶]",
    "[thinking]": "[疑问]",
    "[think]": "[疑问]",
    "[speechless]": "[无语]",
    "[helpless]": "[无语]",
    "[facepalm]": "[打脸]",
    "[blush]": "[脸红]",
    "[love]": "[爱心]",
    "[heart]": "[爱心]",
    "[broken_heart]": "[心碎]",
    "[hug]": "[拥抱]",
    "[kiss]": "[亲亲]",
    "[thumbsup]": "[强]",
    "[thumbs_up]": "[强]",
    "[ok]": "[OK]",
    "[clap]": "[鼓掌]",
    "[pray]": "[合十]",
    "[cool]": "[得意]",
    "[proud]": "[得意]",
    "[sweat]": "[汗]",
    "[awkward]": "[尴尬]",
    "[embarrassed]": "[尴尬]",
    "[disappointed]": "[失望]",
    "[fear]": "[恐惧]",
    "[scared]": "[惊恐]",
    "[tired]": "[困]",
    "[sleeping]": "[睡]",
    "[wink]": "[调皮]",
    "[smirk]": "[坏笑]",
    "[grin]": "[呲牙]",
    "[yeah]": "[耶]",
    "[victory]": "[胜利]",
    "[rose]": "[玫瑰]",
    "[cake]": "[蛋糕]",
    "[gift]": "[礼物]",
    "[beer]": "[啤酒]",
    "[coffee]": "[咖啡]",
    "[fireworks]": "[烟花]",
    "[firecracker]": "[爆竹]",
    "[moon]": "[月亮]",
    "[sun]": "[太阳]",
}


def _load_official_stickers() -> Set[str]:
    """优先从 wxautox 库读取官方表情表；失败则用内置快照。"""
    try:
        try:
            from wxautox4_wechatbot.param import DEFAULT_STICKERS  # type: ignore
        except ImportError:
            from wxautox4.param import DEFAULT_STICKERS  # type: ignore
        stickers = {s for s in DEFAULT_STICKERS if isinstance(s, str) and s.startswith("[")}
        if stickers:
            logger.debug(f"已从 wxautox 读取 {len(stickers)} 个官方表情 token")
            return stickers
    except (Exception, SystemExit) as e:
        # 必须连同 SystemExit 一起捕获：wxautox 未授权时会在 import 期直接
        # sys.exit(1)，而 SystemExit 不是 Exception 的子类 —— 只写 except Exception
        # 会让整个进程（或测试）当场退出，而不是优雅退回内置快照。
        logger.debug(f"从 wxautox 读取表情表失败，使用内置快照: {e}")
    return set(_BUILTIN_SNAPSHOT)


OFFICIAL_STICKERS: Set[str] = _load_official_stickers()

# 大小写不敏感索引：小写 token -> 官方写法
_LOWER_INDEX = {s.lower(): s for s in OFFICIAL_STICKERS}

# 匹配「整段就是一个方括号 token」+ 可选后续标点
_FULL_TOKEN_RE = re.compile(r"^\s*(\[[^\[\]\n]{1,12}\])\s*([，。！？~～、,.!?]*)\s*$")
# 匹配文本中任意位置的方括号 token（用于清理）
_ANY_TOKEN_RE = re.compile(r"\[[^\[\]\n]{1,12}\]")

# 系统注入内容的方括号前缀：这些是「发给模型」的标记（图片识别结果、语音转写、
# 群聊来源、合并转发时间戳等），绝不能被当成模型自创 token 清理掉。
SYSTEM_TOKEN_PREFIXES = (
    "[图片识别结果]", "[图片]", "[动画表情]", "[语音消息]", "[卡片链接]",
    "[引用", "[合并转发消息]", "[群聊消息", "[收到拍一拍消息]",
    "[用户发来的文档]", "[文件]", "[视频]", "[位置]", "[名片]",
    "[tickle]", "[tickle_self]", "[recall]",   # 控制 token，由发送端专门处理
)


def _is_system_token(token: str) -> bool:
    """判断 token 是否属于系统注入标记（含时间戳形态 [2026-01-01 ...]）。"""
    if token in ("[tickle]", "[tickle_self]", "[recall]"):
        return True
    for prefix in SYSTEM_TOKEN_PREFIXES:
        if token.startswith(prefix):
            return True
    # 时间戳形态：[2026-10-05 Monday 18:31:47] / [2026-01-01]
    inner = token[1:-1]
    if re.match(r"^\d{4}-\d{2}-\d{2}", inner):
        return True
    return False


def is_official_sticker(token: str) -> bool:
    """判断 token 是否为微信官方表情写法（大小写不敏感）。"""
    if not token or not token.startswith("[") or not token.endswith("]"):
        return False
    return token in OFFICIAL_STICKERS or token.lower() in _LOWER_INDEX


def normalize_token(token: str) -> Optional[str]:
    """
    把任意 token 归一化为官方写法。

    Returns:
        str: 官方 token（可直接发给微信变成表情）
        None: 既不是官方写法、也没有别名映射 —— 属于模型自创的无效 token
    """
    if not token or not token.startswith("[") or not token.endswith("]"):
        return None
    # 1) 官方写法（大小写不敏感）
    if token in OFFICIAL_STICKERS:
        return token
    lowered = token.lower()
    if lowered in _LOWER_INDEX:
        return _LOWER_INDEX[lowered]
    # 2) 别名映射
    if lowered in ALIASES:
        return ALIASES[lowered]
    # 3) 中文别名：去掉空格再试（如 [ 叹气 ]）
    compact = "[" + token[1:-1].strip() + "]"
    if compact in OFFICIAL_STICKERS:
        return compact
    if compact.lower() in _LOWER_INDEX:
        return _LOWER_INDEX[compact.lower()]
    if compact.lower() in ALIASES:
        return ALIASES[compact.lower()]
    return None


def extract_sticker_token(part: str) -> Optional[str]:
    """
    若整段就是一个表情 token（允许尾随标点），返回归一化后的官方 token；否则 None。

    例：
        '[sigh]'      -> '[叹气]'
        '[叹气]'      -> '[叹气]'
        '[叹气]。'    -> '[叹气]'
        '怎么没影了[sigh]' -> None（token 嵌在句子中，不是独立段）
        '[图片]'      -> None（不是官方表情）
    """
    if not part:
        return None
    m = _FULL_TOKEN_RE.match(part)
    if not m:
        return None
    return normalize_token(m.group(1))


# 看起来像「模型编的表情 token」的判定
# 只清理这类，避免误删正文里的 [100] / [附录] / [1,2,3]
_ASCII_WORD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_\- ]{0,15}$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_EMOTION_HINT_RE = re.compile(
    "笑|哭|泪|怒|气|惊|吓|怕|恐|羞|脸红|囧|汗|累|困|睡|晕|无语|尴尬|委屈|"
    "开心|高兴|兴奋|难过|伤心|失望|叹气|叹息|疑|惑|思考|沉思|点赞|鼓掌|加油|爱心|心碎|"
    "拥抱|亲亲|玫瑰|蛋糕|礼物|庆祝|烟|月亮|太阳|强|弱|握手|胜利|抱拳|皱眉|翻白眼|"
    "可怜|生病|恐惧|裂开|苦涩|吃瓜|捂脸|奸笑|机智|坏笑|调皮|得意|"
    # 常见情绪/状态词（模型编表情时会用到）
    "崩溃|焦虑|紧张|放松|淡定|冷漠|无奈|绝望|满足|幸福|甜蜜|酸|醋|烦|闷|爽|疼|痛|"
    "发呆|愣|懵|慌|急|忙|闲|饿|饱|醉|躺平|摆烂|破防|上头|下头|麻了|离谱|绝了|服了"
)


def _looks_like_emotion_token(inner: str) -> bool:
    """
    判断方括号内容是否「像模型编的表情 token」，只对这类做清理，避免误伤正文。

    判定原则（不靠长度猜，靠语义线索）：
        1. 纯 ASCII 单词形态（sigh / cry / lol / thumbs_up / facepalm）→ 像表情
           · 排除含数字的版本号/量纲（v1.0）
        2. 含中文且命中情绪词表（叹气 / 思考 / 委屈 / 微笑 …）→ 像表情
        3. 其余一律**不动**：
           · [100] / [1,2,3] / [2026-01-01]  数字
           · [附录] / [附录说明] / [图片识别结果]  普通名词短语

    这样做的理由：模型编表情时必然使用情绪词（[sigh]/[叹气]/[思考]），
    而正文里的方括号多为名词或数字，用「情绪词」这一语义线索区分最稳。
    """
    s = inner.strip()
    if not s:
        return False
    # 纯 ASCII：单个单词形态才算
    if s.isascii():
        return bool(_ASCII_WORD_RE.match(s))
    # 含数字 → 更可能是正文（[1,2,3]、[2026-01-01]）
    if any(ch.isdigit() for ch in s):
        return False
    # 中文：必须命中情绪词
    return bool(_CJK_RE.search(s) and _EMOTION_HINT_RE.search(s))


def strip_invalid_tokens(text: str) -> Tuple[str, List[str]]:
    """
    清理文本中**无效**的方括号 token，避免其泄漏给用户；并把有效的别名
    token 归一化成微信官方写法（这样微信端会渲染成真表情）。

    保留规则（任一即保留）：
        1. 系统注入标记（[图片识别结果]、[语音消息]、时间戳等）—— 原样不动
        2. 控制 token（[tickle] / [tickle_self] / [recall]）—— 原样不动
        3. 官方表情 token —— 原样保留
        4. 别名可归一的 token —— **替换**为官方写法（如 [sigh] -> [叹气]）
        5. 不像表情 token 的方括号内容（[100] / [附录] / [1,2,3]）—— 原样保留
    只有「像表情 token 但无法识别」的才会被删除。

    Returns:
        (清理后的文本, 被删除的 token 列表)
    """
    if not text or "[" not in text:
        return text, []

    removed: List[str] = []

    def _sub(match: re.Match) -> str:
        token = match.group(0)
        if _is_system_token(token):
            return token                      # 系统标记：绝不动
        normalized = normalize_token(token)
        if normalized is not None:
            return normalized                 # 官方表情或别名：归一化后保留
        if not _looks_like_emotion_token(token[1:-1]):
            return token                      # 不像表情（正文里的方括号）：保留
        removed.append(token)
        return ""

    cleaned = _ANY_TOKEN_RE.sub(_sub, text)

    # 清理因删除 token 产生的多余空白
    if removed:
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        cleaned = re.sub(r"[ \t]+([，。！？~～、,.!?])", r"\1", cleaned)
        cleaned = cleaned.strip()

    return cleaned, removed


def process_part(part: str) -> Tuple[Optional[str], str]:
    """
    处理单个分段消息，供发送端调用。

    Returns:
        (sticker_token, cleaned_text)
            sticker_token: 非 None 时表示这一整段应该作为表情发送
            cleaned_text : 清理掉无效 token 后的文本（sticker 分支下为空）
    """
    if not part:
        return None, ""

    sticker = extract_sticker_token(part)
    if sticker:
        return sticker, ""

    cleaned, removed = strip_invalid_tokens(part)
    if removed:
        logger.warning(f"已剔除模型自创的无效表情 token {removed}（避免以文字形式发给用户）")
    return None, cleaned
