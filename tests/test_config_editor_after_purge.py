"""
论坛清理后验证：config_editor.py 能否正常导入 + WebUI 页面能否渲染。

这一步是删除类操作的必查项 —— 删掉函数后可能有孤儿引用、
index() 可能引用了已删除的变量。用 Flask 测试客户端实际请求页面来验证。
"""

import os
import re
import sys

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


print("=== 1) 导入 config_editor ===")
try:
    import config_editor
    check("模块导入成功", True)
except Exception as e:
    check("模块导入成功", False, f"{type(e).__name__}: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

print("\n=== 2) Flask 测试客户端请求首页 ===")
app = config_editor.app
app.config["TESTING"] = True
with app.test_client() as client:
    resp = client.get("/")
    print(f"  GET / -> HTTP {resp.status_code}")
    if resp.status_code in (301, 302):
        # 启用了登录密码，改用 app_context 直接渲染
        with app.app_context():
            from flask import render_template
            cfg = config_editor.parse_config()
            html = render_template("config_editor.html", config=cfg)
        check("渲染成功（绕过登录）", True)
    else:
        html = resp.get_data(as_text=True)
        check("首页返回 200", resp.status_code == 200, resp.status_code)

print(f"  页面长度: {len(html)} 字符")

print("\n=== 3) 页面内容抽查（核心功能小节是否仍在）===")
for target, label in [
    ("section-user-list", "用户列表"),
    ("section-prompt-management", "Prompt管理"),
    ("section-chat-model", "Chat 模型配置"),
    ("section-image-recognition", "图片/表情包识别"),
    ("section-document-reading", "文档阅读（本次新增）"),
    ("section-online-search", "联网搜索配置"),
    ("section-memory", "记忆管理"),
    ("section-reminders", "定时器与提醒"),
    ("section-fun-lab", "趣味实验室（面板保留）"),
    ("section-logs", "程序运行日志"),
]:
    check(f"含小节 {label}", f'data-target="{target}"' in html)

print("\n=== 4) 论坛残留检查 ===")
# 前端已删除的论坛入口不应再出现
for bad, label in [
    ('/api/forum/', "论坛 API 路径"),
    ("openForum", "打开论坛函数"),
    ("forumCharacterSelect", "论坛角色选择框"),
    ("enableForumCustomModel", "论坛模型开关"),
]:
    check(f"页面不再含 {label}", bad not in html, "仍出现")

print("\n=== 5) 趣味实验室面板现状 ===")
m = re.search(r'<div id="section-fun-lab".*?(?=<div id="section-[a-z-]+"|\Z)', html, re.S)
if m:
    seg = m.group(0)
    print(f"  面板长度: {len(seg)} 字符")
    head = re.sub(r"\s+", " ", seg[:300])
    print(f"  开头: {head}")
    check("面板仍存在（未被删除）", True)
else:
    check("面板仍存在（未被删除）", False)

print("\n" + "=" * 60)
print(f"通过 {PASS} 项，失败 {FAIL} 项")
if FAILED:
    print("失败项：" + ", ".join(FAILED))
print("=" * 60)
sys.exit(1 if FAIL else 0)
