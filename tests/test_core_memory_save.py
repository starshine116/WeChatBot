# -*- coding: utf-8 -*-
"""
核心记忆保存的回归测试（config_editor.py 的 /api/save_core_memory）

背景（这是真实发生过的缺陷）：
    WebUI 的记忆编辑界面只认识 timestamp / importance / summary 三个字段。
    save_core_memory() 原本把提交上来的内容**直接写盘**，于是磁盘上原有的
        hits        —— 被复习（反复提及）的次数
        lastAccess  —— 上次被提及的时间
        strength
    在每次"保存"时被静默抹掉。后果是"反复提及的记忆忘得更慢"这个机制失效，
    新鲜度排序退回用创建时间。

本测试用 Flask 测试客户端真的 POST 一遍，验证：
    1. 界面之外的字段被保留
    2. 界面上改过的字段确实被改
    3. 删除的条目真的没了、新增的条目能加进来
    4. 原文件损坏 / 时间戳被改 / 非法输入等情况不会把保存搞挂

运行：python tests/test_core_memory_save.py
"""

import json
import logging
import os
import shutil
import sys
import tempfile

logging.disable(logging.CRITICAL)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _pick_tmp():
    """挑一个当前环境真正允许写入的临时目录。

    为什么需要这个：受限运行环境下对不同路径的写入授权可能会变化
    （例如整份替换项目目录后，原授权会失效），写不进去时测试要能自愈，
    而不是直接报错。顺序：先项目内（符合本项目其它测试的习惯），
    再系统临时目录，最后工作区根目录。
    """
    cands = [
        os.path.join(ROOT, "_test_tmp_memsave"),
        os.path.join(tempfile.gettempdir(), "_test_tmp_memsave"),
        os.path.join(os.path.dirname(ROOT), "_test_tmp_memsave"),
    ]
    tried = []
    for d in cands:
        try:
            os.makedirs(d, exist_ok=True)
            probe = os.path.join(d, ".write_probe")
            with open(probe, "w", encoding="utf-8") as f:
                f.write("x")
            os.remove(probe)
            return d, tried
        except Exception as e:
            tried.append("%s (%s)" % (d, type(e).__name__))
    return None, tried


TMP, _tried = _pick_tmp()
if TMP is None:
    print("跳过：当前环境不允许写临时文件，无法运行本测试。已尝试：")
    for t in _tried:
        print("   " + t)
    sys.exit(0)
print("临时目录: %s" % TMP)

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


def section(t):
    print(f"\n--- {t} ---")


os.makedirs(TMP, exist_ok=True)          # 已存在，只是确保在位（不会新建目录）

_cwd = os.getcwd()
import config_editor as CE  # noqa: E402  （它 import 时会把 cwd 锚到项目根，之后要还原）
os.chdir(_cwd)

FNAME = "_tmp_memsave_测试用户_角色X_core_memory.json"
MEMFILE = os.path.join(TMP, FNAME)
if os.path.exists(MEMFILE):
    os.remove(MEMFILE)

_real_parse_config = CE.parse_config


def set_core_dir(path):
    CE.parse_config = lambda: {"CORE_MEMORY_DIR": path}


def write_file(entries):
    p = os.path.join(TMP, FNAME)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(entries, f, ensure_ascii=False, indent=2)
    return p


def read_file():
    with open(os.path.join(TMP, FNAME), encoding="utf-8") as f:
        return json.load(f)


def post(memories, filename=FNAME):
    with CE.app.test_client() as c:
        return c.post("/api/save_core_memory/" + filename, json={"memories": memories})


def entry(ts, imp, summary, **extra):
    d = {"timestamp": ts, "importance": imp, "summary": summary}
    d.update(extra)
    return d


set_core_dir(TMP)

# ============================================================================
section("1) 核心：保存时保留界面之外的字段")
# ============================================================================
write_file([
    entry("2026-10-01 Monday 10:00", 4, "第一条记忆", hits=3, lastAccess="2026-10-05 Monday 09:00", strength=4),
    entry("2026-10-02 Tuesday 11:00", 5, "第二条记忆", hits=0, lastAccess="2026-10-02 Tuesday 11:00", strength=5),
])
# 模拟 WebUI 提交：只带 3 个字段，并把第一条的摘要改掉
r = post([
    entry("2026-10-01 Monday 10:00", 4, "第一条记忆（界面改过）"),
    entry("2026-10-02 Tuesday 11:00", 5, "第二条记忆"),
])
check("接口返回 200", r.status_code == 200, r.status_code)
back = read_file()
check("条数不变", len(back) == 2, len(back))
check("改过的摘要已生效", back[0]["summary"] == "第一条记忆（界面改过）", back[0].get("summary"))
check("★ hits 被保留", back[0].get("hits") == 3, back[0].get("hits"))
check("★ lastAccess 被保留", back[0].get("lastAccess") == "2026-10-05 Monday 09:00", back[0].get("lastAccess"))
check("★ strength 被保留", back[0].get("strength") == 4, back[0].get("strength"))
check("第二条的字段也在", back[1].get("hits") == 0 and back[1].get("strength") == 5)

# ============================================================================
section("2) 删除 / 新增")
# ============================================================================
r = post([
    entry("2026-10-01 Monday 10:00", 4, "第一条记忆（界面改过）"),
    entry("2026-10-09 Friday 20:00", 3, "界面新增的一条"),
])
check("接口返回 200", r.status_code == 200, r.status_code)
back = read_file()
check("删掉的条目真的没了", len(back) == 2 and all("第二条" not in b["summary"] for b in back))
check("新增的条目加进来了", any(b["summary"] == "界面新增的一条" for b in back))
new_one = [b for b in back if b["summary"] == "界面新增的一条"][0]
check("新增条目不会凭空多出字段", set(new_one.keys()) == {"timestamp", "importance", "summary"}, sorted(new_one.keys()))
kept_one = [b for b in back if b["summary"].startswith("第一条")][0]
check("删删加加之后原条目字段仍在", kept_one.get("hits") == 3)

# ============================================================================
section("3) 边界：时间戳被改过时按摘要匹配")
# ============================================================================
write_file([entry("2026-10-01 Monday 10:00", 4, "待匹配的记忆", hits=7, lastAccess="x", strength=4)])
r = post([entry("2026-10-03 Wednesday 10:00", 4, "待匹配的记忆")])   # 时间戳改了，摘要没改
back = read_file()
check("时间戳变了也能靠摘要找回并保留字段", back[0].get("hits") == 7, back[0].get("hits"))

# ============================================================================
section("4) 边界：原文件损坏 / 不存在时不挡住保存")
# ============================================================================
with open(os.path.join(TMP, FNAME), "w", encoding="utf-8") as f:
    f.write("{ 这不是合法 JSON ")
r = post([entry("2026-10-10 Saturday 01:00", 3, "损坏文件之后仍能保存")])
check("原文件损坏时仍返回 200", r.status_code == 200, r.status_code)
check("内容已被正常写入", read_file()[0]["summary"] == "损坏文件之后仍能保存")

os.remove(os.path.join(TMP, FNAME))
r = post([entry("2026-10-10 Saturday 02:00", 3, "文件不存在时新建")])
check("文件不存在时能新建", r.status_code == 200 and read_file()[0]["summary"] == "文件不存在时新建")

# ============================================================================
section("5) 原有校验没有被破坏")
# ============================================================================
r = post([entry("2026-10-10 Saturday 04:00", 3, "先写一条")])
before_txt = open(MEMFILE, encoding="utf-8").read()

# 带 '/' 的名字 Flask 路由层面就匹配不上（404），带 '\' 或 ':' 的会进到 _is_safe_filename（400）
for bad, label in (("..%2F..%2Fevil_core_memory.json", "含 / 的穿越名"),
                   ("..%5C..%5Cevil_core_memory.json", "含 \\ 的穿越名"),
                   ("C%3Aevil_core_memory.json", "含 : 的名字"),
                   ("evil.json", "结尾不对的名字")):
    rr = post([entry("2026-10-10 Saturday 05:00", 3, "x")], filename=bad)
    check("拒绝 %s（HTTP %d）" % (label, rr.status_code), rr.status_code in (400, 404), rr.status_code)

leaked = []
for base in (TMP, ROOT, os.path.dirname(TMP)):
    for f in os.listdir(base):
        if "evil" in f:
            leaked.append(os.path.join(base, f))
check("★ 没有任何叫 evil* 的文件被写到目录外", not leaked, leaked)

r = post([{"timestamp": "t", "importance": 3}])
check("缺 summary 仍返回 400", r.status_code == 400, r.status_code)
r = post([{"timestamp": "t", "importance": 99, "summary": "s"}])
check("重要度越界仍返回 400", r.status_code == 400, r.status_code)
r = post([entry("2026-10-10 Saturday 04:00", 3, "格式检查")])
raw = open(MEMFILE, encoding="utf-8").read()
check("写出的是 2 空格缩进的合法 JSON", raw.split("\n")[1].startswith("  {") and json.loads(raw)[0]["summary"] == "格式检查")

# ---- 还原 ----
CE.parse_config = _real_parse_config
if os.path.exists(MEMFILE):
    os.remove(MEMFILE)

print("\n" + "=" * 60)
print(f"通过 {PASS} 项，失败 {FAIL} 项")
if FAILED:
    print("失败项：" + ", ".join(FAILED))
print("=" * 60)
sys.exit(1 if FAIL else 0)
