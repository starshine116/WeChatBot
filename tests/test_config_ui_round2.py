# -*- coding: utf-8 -*-
"""离线回归：所有模型均手动输入、各官方服务商有官网链接、快速上手用户列表恢复。"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from bs4 import BeautifulSoup  # noqa: E402

import config_editor  # noqa: E402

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


config_editor.app.config["TESTING"] = True
with config_editor.app.test_client() as client:
    resp = client.get("/?skipped=true")
    html = resp.get_data(as_text=True)
    soup = BeautifulSoup(html, "lxml")
    check("完整配置页可渲染", resp.status_code == 200, resp.status_code)

    for input_id, name in [("chatModelInput", "MODEL"), ("assistantModelInput", "ASSISTANT_MODEL"), ("imageModelInput", "MOONSHOT_MODEL"), ("onlineModelInput", "ONLINE_MODEL")]:
        el = soup.find(id=input_id)
        label = el.find_previous("label").get_text(" ", strip=True) if el else ""
        check(f"{name} 是手动文本框", el is not None and el.name == "input" and el.get("type") == "text" and el.get("name") == name,
              str(el)[:140])
        check(f"{name} 使用截图同款标签和占位提示", el is not None and "模型选择: (请自行搜索服务商可用模型后填写)" in label and el.get("placeholder") == "请自行搜索并填写模型名称", label)

    for old_id in ["assistantModelSelect", "customAssistantModel", "finalAssistantModel", "imageModelSelect", "customImageModel", "finalImageModel", "onlineModelSelect", "customOnlineModel", "finalOnlineModel"]:
        check(f"旧下拉/隐藏控件 {old_id} 已移除", soup.find(id=old_id) is None)
    check("页面不再含动态模型下拉逻辑", all(x not in html for x in ["updateImageModelOptions", "updateOnlineModelOptions", "updateAssistantModelOptions"]))

    for sel_id in ["apiProvider", "assistantApiProvider", "imageApiProvider", "onlineApiProvider"]:
        values = [o.get("value") for o in soup.find(id=sel_id).find_all("option")]
        check(f"{sel_id} 含四家官方服务商与其它", values == ["https://api.deepseek.com", "https://api.moonshot.cn/v1", "https://dashscope.aliyuncs.com/compatible-mode/v1", "https://api.minimaxi.com/v1", "other"], str(values))

    for url in ["https://platform.deepseek.com/sign_up", "https://platform.moonshot.cn/", "https://bailian.console.aliyun.com/", "https://platform.minimax.cn/"]:
        check(f"四处 API 配置都列出官网 {url}", len([a for a in soup.select("a[href]") if a.get("href") == url]) == 4, str(len([a for a in soup.select("a[href]") if a.get("href") == url])))

    qresp = client.get("/quick_start")
    qs = qresp.get_data(as_text=True)
    q = BeautifulSoup(qs, "lxml")
    check("快速上手可渲染", qresp.status_code == 200)
    check("用户列表与添加用户按钮恢复", q.find(id="listen-list") is not None and q.find(string=re.compile("添加用户")) is not None)
    check("用户行模板恢复 required 校验", qs.count('name="prompt_file" required') >= 1 and 'onclick="addEntry()"' in qs)
    check("不再用无 Prompt 隐藏用户列表的临时方案", "quick_start_no_prompts" not in qs and "当前还没有可用的 Prompt" not in qs)
    qvals = [o.get("value") for o in q.find(id="quick_start_api_provider").find_all("option")]
    check("快速上手服务商含 MiniMax 等官方选项", qvals == ["deepseek_official", "kimi", "qwen", "minimax", "other"], str(qvals))
    check("不再含旧中转站名称/链接", all(x not in (html + qs).lower() for x in ["weapis", "jiyuanzhiguang", "siliconflow", "my_greatapis", "v1chat.cc", "feishu.cn"]))
    check("已保留官方 DeepSeek 注册链接", "https://platform.deepseek.com/sign_up" in html)

    # 模拟“不填 API Key 直接点保存”：后端必须明确进入完整配置页，不能 bounced 回快速上手。
    orig_update = config_editor.update_config
    captured = {}
    config_editor.update_config = lambda vals: captured.update(vals)
    try:
        # 不跟随跳转，直接检查 Location 是否带跳过自动引导标记。
        post = client.post("/quick_start", data={"quick_start_api_provider": "deepseek_official", "quick_start_api_key": ""}, follow_redirects=False)
        loc = post.headers.get("Location", "")
        check("空 API Key 点保存仍 302 到完整配置页入口", post.status_code == 302 and loc.endswith("/?skipped=true"), loc)
    finally:
        config_editor.update_config = orig_update

print("\n" + "=" * 60)
print(f"通过 {PASS} 项，失败 {FAIL} 项")
if FAILED:
    print("失败项：" + ", ".join(FAILED))
print("=" * 60)
sys.exit(1 if FAIL else 0)
