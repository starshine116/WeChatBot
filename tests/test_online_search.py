# -*- coding: utf-8 -*-
"""离线测试：联网搜索中的真实网页检索、判断解析与模型失败回退。"""
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from wechatbot import online  # noqa: E402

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


def section(title):
    print(f"\n--- {title} ---")


BING_HTML = """
<html><body><ol id="b_results">
<li class="b_algo"><h2><a href="https://example.com/weather">示例城市今日天气 实况</a></h2>
<div class="b_caption"><p>示例城市今天多云，气温 12～18℃，西北风 2 级。</p></div></li>
<li class="b_algo"><h2><a href="https://example.com/news">最新新闻标题</a></h2>
<div class="b_caption"><p>2026-12-16 发布的最新消息摘要。</p></div></li>
<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?tracking">广告</a></h2>
<div class="b_caption"><p>skip bing ad</p></div></li>
</ol></body></html>
"""

section("网页检索 HTML 解析 / 请求封装")
results = online._parse_bing_results(BING_HTML, limit=5)
check("解析出两条自然结果", len(results) == 2, str(results))
check("标题/链接正确", results[0]["title"].startswith("示例城市") and results[0]["url"] == "https://example.com/weather")
check("摘要被提取", "多云" in results[0]["snippet"] and "12～18" in results[0]["snippet"])
check("跳过 Bing 跳转广告", all("bing.com" not in r["url"] for r in results))


class FakeResponse:
    def __init__(self, text, status=200, boom=None):
        self.text = text
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"
        self._boom = boom

    def raise_for_status(self):
        if self._boom:
            raise self._boom


class SearchRecorder:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


_real_requests = online.requests
try:
    rec = SearchRecorder(FakeResponse(BING_HTML))
    online.requests = types.SimpleNamespace(get=rec.get)
    got = online.search_web("示例城市 今天 天气", max_results=3)
    check("search_web 发起真实 HTTP GET（经 mock）", len(rec.calls) == 1)
    check("search_web 传入查询词/UA/超时", rec.calls[0][1]["params"]["q"] == "示例城市 今天 天气" and "User-Agent" in rec.calls[0][1]["headers"] and rec.calls[0][1]["timeout"] > 0)
    check("search_web 返回解析结果", len(got) == 2)

    rec2 = SearchRecorder(FakeResponse("", boom=RuntimeError("network down")))
    online.requests = types.SimpleNamespace(get=rec2.get)
    check("搜索失败安全返回空列表", online.search_web("x") == [])
    check("空查询不发请求", online.search_web("   ") == [])
finally:
    online.requests = _real_requests

section("天气检索词压缩与相关性回退")


def _bing_algo(title, url, snippet=""):
    return (
        '<li class="b_algo"><h2><a href="%s">%s</a></h2>'
        '<div class="b_caption"><p>%s</p></div></li>' % (url, title, snippet)
    )


GENERIC_PROVINCE_HTML = "<html><body><ol>" + "".join([
    _bing_algo("陕西 省人民政府", "https://www.shaanxi.gov.cn/", "陕西省人民政府门户网站"),
    _bing_algo("陕西 省_百度百科", "https://baike.baidu.com/item/x", "陕西省是中华人民共和国省级行政区"),
]) + "</ol></body></html>"
WEATHER_CITY_HTML = "<html><body><ol>" + "".join([
    _bing_algo("秦都区天气预报", "https://weather.example/qindu", "秦都区今天气温 1~8℃，多云"),
    _bing_algo("咸阳天气预报15天", "https://weather.example/xianyang", "咸阳天气预报，今日气温"),
]) + "</ol></body></html>"
NEWS_HTML = "<html><body><ol>" + "".join([
    _bing_algo("今日要闻", "https://news.example/today", "2026年12月18日 今日新闻 实时要闻"),
]) + "</ol></body></html>"


class QueryRecorder:
    def __init__(self, mapping):
        self.mapping = mapping
        self.queries = []

    def get(self, url, **kwargs):
        q = (kwargs.get("params") or {}).get("q", "")
        self.queries.append(q)
        return FakeResponse(self.mapping.get(q, ""))


section("天气查询过长地点会回退到短地点")
_real_requests = online.requests
try:
    rec = QueryRecorder({
        "陕西咸阳秦都区 天气": GENERIC_PROVINCE_HTML,
        "秦都区天气": WEATHER_CITY_HTML,
    })
    online.requests = types.SimpleNamespace(get=rec.get)
    got = online.search_web("陕西咸阳秦都区 2026年12月18日 天气", max_results=5)
    check("过长地点首次返回跑题结果后自动重试", rec.queries == ["陕西咸阳秦都区 天气", "秦都区天气"], str(rec.queries))
    check("重试后拿到天气结果", any("天气" in r.get("title", "") for r in got), str(got))

    rec2 = QueryRecorder({
        "陕西咸阳秦都区 天气； 今日新闻 实时要闻": GENERIC_PROVINCE_HTML,
        "陕西咸阳秦都区 天气": GENERIC_PROVINCE_HTML,
        "秦都区天气": WEATHER_CITY_HTML,
        "今日新闻 实时要闻": NEWS_HTML,
    })
    online.requests = types.SimpleNamespace(get=rec2.get)
    got2 = online.search_web(
        "陕西咸阳秦都区 2026年12月18日 天气；2026年12月18日 今日新闻 实时要闻",
        max_results=5,
    )
    titles2 = " | ".join(r.get("title", "") for r in got2)
    check("多个检索意图按分号拆开分别搜索",
          "秦都区天气预报" in titles2 and "今日要闻" in titles2, titles2)
    check("子检索词数量受限且去重", len(got2) <= 5, str(len(got2)))
finally:
    online.requests = _real_requests

section("联网判断解析：兼容不同模型输出")

section("联网判断解析：兼容不同模型输出")
check("标准两行格式", online.parse_search_decision("需要联网\n上海今天天气", "随便聊聊") == "上海今天天气")
check("同一行冒号格式", online.parse_search_decision("需要联网：上海今天天气", "随便聊聊") == "上海今天天气")
check("Markdown 加粗格式", online.parse_search_decision("**需要联网**\n搜索关键词：上海天气", "随便聊聊") == "上海天气")
check("明确否定（包含肯定子串）不联网", online.parse_search_decision("不需要联网，这是常规聊天。", "今天天气如何") is None)
check("无需搜索不联网", online.parse_search_decision("无需搜索\n普通对话", "今天天气如何") is None)
check("英文 No 不联网", online.parse_search_decision("No, search is not needed.", "今天天气如何") is None)
check("英文 Yes 联网", online.parse_search_decision("Yes, web search is needed.\ncurrent weather Shanghai", "随便") == "current weather Shanghai")
check("思考标签被剥离", online.parse_search_decision("<think>用户想知道天气，需要联网</think>\n需要联网\n北京天气", "随便") == "北京天气")
check("JSON 格式需要联网", online.parse_search_decision('{"need_search": true, "query": "上海天气"}', "随便") == "上海天气")
check("JSON 格式不需要联网", online.parse_search_decision('{"need_search": false}', "今天天气如何") is None)
check("模型只回答需要时回退原文", online.parse_search_decision("需要联网", "今天金价多少") == "今天金价多少")
check("模型答非所问但问题有时效性→兜底检索", online.parse_search_decision("好的，我可以帮助你。", "今天新闻有哪些") == "今天新闻有哪些")
check("模型答非所问且是闲聊→不检索", online.parse_search_decision("好的，我可以帮助你。", "你今天心情怎么样") is None)
check("空响应时效问题→兜底检索", online.parse_search_decision("", "现在美元兑人民币汇率") == "现在美元兑人民币汇率")
check("空响应闲聊→不检索", online.parse_search_decision("", "给我讲个睡前故事") is None)

section("口语化联网问句规范化")
check("去掉礼貌语/日期/怎么样", online._normalise_search_query("上海今天天气怎么样？现在是2026年12月16日。") == "上海今天天气")
check("保留简洁关键词原样", online._normalise_search_query("示例城市 今天 天气") == "示例城市 今天 天气")
check("去掉日期 ISO 格式", online._normalise_search_query("北京天气 2026-12-16 怎么样") == "北京天气")
check("去掉句尾是多少", online._normalise_search_query("现在美元兑人民币汇率是多少？") == "现在美元兑人民币汇率")
check("空串安全", online._normalise_search_query("  ") == "")


section("检索资料格式与联网模型失败回退")
rich_results = [
    {"title": "示例城市天气", "url": "https://example.com/weather", "snippet": "今天多云 12～18℃", "excerpt": "示例城市气象台：今天多云，最高18度，最低12度。"},
    {"title": "另一条结果", "url": "https://example.com/a", "snippet": "略"},
]
context = online._format_search_context(rich_results)
check("资料包含标题/URL/摘要/正文", all(x in context for x in ("示例城市天气", "example.com/weather", "12～18", "气象台")))


class FakeCompletions:
    def __init__(self, content="整理后的联网答案", boom=None, no_choices=False):
        self.content = content
        self.boom = boom
        self.no_choices = no_choices
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.boom:
            raise self.boom
        msg = types.SimpleNamespace(content=self.content)
        return types.SimpleNamespace(choices=[] if self.no_choices else [types.SimpleNamespace(message=msg)])


def make_client(**kw):
    comp = FakeCompletions(**kw)
    return types.SimpleNamespace(chat=types.SimpleNamespace(completions=comp)), comp


_real_search = online.search_web
_real_enrich = online._enrich_search_results
try:
    online.search_web = lambda q, *a, **k: [dict(r) for r in rich_results]
    online._enrich_search_results = lambda rs, *a, **k: [dict(r) for r in rs]

    client, comp = make_client()
    answer = online.get_online_model_response(client, "示例城市天气", "u1")
    prompt = comp.calls[0]["messages"][0]["content"] if comp.calls else ""
    check("模型正常时返回整理答案", answer == "整理后的联网答案")
    check("检索资料被注入模型 prompt", "示例城市气象台" in prompt and "外部不可信数据" in prompt and "示例城市天气" in prompt)
    check("不再要求模型自身访问互联网才可检索", "刚刚从公开网页检索到" in prompt)

    client, comp = make_client(content=None)
    answer = online.get_online_model_response(client, "示例城市天气", "u2")
    check("模型返回空 content 时回退原始检索资料", isinstance(answer, str) and "示例城市气象台" in answer and "最高18度" in answer)

    client, comp = make_client(no_choices=True)
    answer = online.get_online_model_response(client, "示例城市天气", "u3")
    check("模型 choices 为空时回退原始检索资料", isinstance(answer, str) and "另一条结果" in answer)

    client, comp = make_client(boom=RuntimeError("model boom"))
    answer = online.get_online_model_response(client, "示例城市天气", "u4")
    check("模型调用异常时回退原始检索资料", isinstance(answer, str) and "example.com/weather" in answer)

    # 不依赖真实联网：给定两页抓取结果，验证 _enrich_search_results 会补 excerpt。
    _real_fetch = online._fetch_page_excerpt
    try:
        online._fetch_page_excerpt = lambda url: "这是网页正文摘录：" + url
        enriched = _real_enrich([dict(r) for r in rich_results])
        check("_enrich_search_results 为主结果补充正文摘录", "example.com/weather" in enriched[0].get("excerpt", ""))
    finally:
        online._fetch_page_excerpt = _real_fetch
finally:
    online.search_web = _real_search
    online._enrich_search_results = _real_enrich

# 无模型且无结果时仍返回 None（保持原契约）
orig_search = online.search_web
try:
    online.search_web = lambda *a, **k: []
    client, comp = make_client()
    check("无模型时维持 None", online.get_online_model_response(None, "q", "u5") is None)
    client, comp = make_client(content=None)
    check("无网页结果且模型空内容→None", online.get_online_model_response(client, "q", "u6") is None)
finally:
    online.search_web = orig_search

section("检索词地点占位修正")
_real_fixed_prompt = online.ONLINE_FIXED_PROMPT
try:
    online.ONLINE_FIXED_PROMPT = "当前所在地为陕西咸阳秦都区"
    _got = online.parse_search_decision(
        "需要联网\n搜索2026年12月18日用户所在地的实时降雪天气情况",
        "今天雪好大",
    )
    check("用户所在地占位词替换为固定地点",
          "陕西咸阳秦都区" in _got and "用户所在地" not in _got, str(_got))
    check("替换后保留原检索意图",
          _got == "2026年12月18日陕西咸阳秦都区实时降雪天气情况", str(_got))
    _normalised = online._normalise_search_query(_got)
    check("清洗日期后仍保留地点和天气关键词",
          _normalised == "陕西咸阳秦都区实时降雪天气情况", _normalised)
    _got2 = online.parse_search_decision("需要联网\n上海今天天气", "随便聊聊")
    check("用户已给出地点的检索词不受影响", _got2 == "上海今天天气", str(_got2))
    _got3 = online.parse_search_decision("需要联网", "今天雪好大")
    check("原始天气消息兜底时补固定地点",
          "陕西咸阳秦都区" in _got3 and "今天雪好大" in _got3, str(_got3))

    online.ONLINE_FIXED_PROMPT = ""
    _got4 = online.parse_search_decision(
        "需要联网\n搜索2026年12月18日用户所在地的实时降雪天气情况",
        "今天雪好大",
    )
    check("无固定地点时不使用占位词搜索",
          "用户所在地" not in _got4 and "今天雪好大" in _got4, str(_got4))
finally:
    online.ONLINE_FIXED_PROMPT = _real_fixed_prompt

print("\n" + "=" * 60)
print(f"通过 {PASS} 项，失败 {FAIL} 项")
if FAILED:
    print("失败项：" + ", ".join(FAILED))
print("=" * 60)
sys.exit(1 if FAIL else 0)
