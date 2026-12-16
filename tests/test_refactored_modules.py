# -*- coding: utf-8 -*-
"""
本次拆分新增/接线的 wechatbot 模块行为测试（离线）

为什么需要这个文件：
    bot.py 拆分后，逻辑被搬进了 24 个 wechatbot 模块，但其中
    chat_type / config_access / fileio / runtime / tempfiles / time_util /
    vision / wx_registry 以及本次新建的 conversation / reminders / ai_client /
    sender / memory / commands / online / keepalive / heartbeat / monitor
    都没有任何测试覆盖。拆分的原则是「行为不变」，那就必须把行为钉住。

安全约定（重要）：
    1. 绝不触碰真实用户数据（CoreMemory/、Memory_Temp/、prompts/、
       chat_contexts.json、wxautox文件下载/）。
       凡是会写文件的模块，一律 monkeypatch 它的 root_dir / _PROJECT_ROOT
       指向本测试自己的临时目录 _test_tmp_refactored/。
    2. 会死循环的守护线程函数（keep_alive / heartbeat_thread_func /
       monitor_memory_usage），一律把 time.sleep 换成抛异常来打断，
       只跑一轮。
    3. 临时目录建在项目内而不是系统临时目录：受限环境下系统临时目录
       可能拒绝写入（PermissionError）。
"""

import datetime
import gc
import logging
import os
import shutil
import sys
import types

logging.disable(logging.CRITICAL)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

TMP = os.path.join(ROOT, "_test_tmp_refactored")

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


def fresh_tmp(sub=""):
    d = os.path.join(TMP, sub) if sub else TMP
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    return d


shutil.rmtree(TMP, ignore_errors=True)
os.makedirs(TMP, exist_ok=True)

# 导入待测模块
from wechatbot import (ai_client, chat_type, commands, config_access,  # noqa: E402
                       conversation, fileio, heartbeat, keepalive, memory,
                       monitor, online, reminders, runtime, security, sender,
                       tempfiles, time_util, wx_registry)

# ============================================================================
section("wx_registry：依赖注入点")
# ============================================================================
wx_registry.register_wx(None)
check("未注册时 get_wx() 为 None", wx_registry.get_wx() is None)
check("未注册时 is_registered() 为 False", wx_registry.is_registered() is False)
fake_client = object()
wx_registry.register_wx(fake_client)
check("注册后 get_wx() 返回同一对象", wx_registry.get_wx() is fake_client)
check("注册后 is_registered() 为 True", wx_registry.is_registered() is True)
wx_registry.register_robot_name("测试机器人")
check("机器人昵称可注册/读取", wx_registry.get_robot_name() == "测试机器人")
wx_registry.register_wx(None)
wx_registry.register_robot_name(None)

# ============================================================================
section("config_access：动态读配置 / 就地改布尔")
# ============================================================================
check("get_dynamic_config 读布尔", config_access.get_dynamic_config("ENABLE_AUTO_MESSAGE") is True)
check("get_dynamic_config 读整数", config_access.get_dynamic_config("PORT") == 5000)
check("get_dynamic_config 读浮点", config_access.get_dynamic_config("TEMPERATURE") == 1.1)
check("get_dynamic_config 读字符串（发布版默认模型留空）", config_access.get_dynamic_config("MODEL") == "")
check("get_dynamic_config 缺失键走默认值",
      config_access.get_dynamic_config("绝不存在的键XYZ", "FALLBACK") == "FALLBACK")

_real_config_path = config_access.config_path
_cfg_dir = fresh_tmp("config")
_cfg_file = os.path.join(_cfg_dir, "config.py")
with open(_cfg_file, "w", encoding="utf-8") as f:
    f.write("A_FLAG = False\nB_NUM = 1\nC_STR = 'abc'\n")
config_access.config_path = lambda: _cfg_file
try:
    r1 = config_access.update_config_boolean("A_FLAG", True)
    r2 = config_access.update_config_boolean("A_FLAG", False)
    r3 = config_access.update_config_boolean("A_FLAG", True)
    txt = open(_cfg_file, encoding="utf-8").read()
    check("update_config_boolean 返回 True", (r1, r2, r3) == (True, True, True))
    check("就地改写布尔值生效", "A_FLAG = True" in txt)
    check("重复改写不会追加重复项", txt.count("A_FLAG") == 1)
    r4 = config_access.update_config_boolean("BRAND_NEW", True)
    txt2 = open(_cfg_file, encoding="utf-8").read()
    check("不存在的键会追加", r4 is True and "BRAND_NEW = True" in txt2)
    check("非布尔项未被误改", "B_NUM = 1" in txt2 and "C_STR = 'abc'" in txt2)
    check("临时文件已清理", not os.path.exists(_cfg_file + ".tmp"))
finally:
    config_access.config_path = _real_config_path

# ============================================================================
section("fileio：编码兜底读写")
# ============================================================================
fs_dir = fresh_tmp("fileio")
gbk_path = os.path.join(fs_dir, "gbk.txt")
with open(gbk_path, "wb") as f:
    f.write("中文内容ABC".encode("gbk"))
check("能读取 GBK 编码文件", fileio.safe_read_file_with_encoding(gbk_path, "FALLBACK") == "中文内容ABC")
check("文件不存在时返回兜底内容",
      fileio.safe_read_file_with_encoding(os.path.join(fs_dir, "没有.txt"), "FALLBACK") == "FALLBACK")
out_path = os.path.join(fs_dir, "out.txt")
fileio.safe_write_file_with_encoding(out_path, "写入测试")
check("写入后可读回", open(out_path, encoding="utf-8").read() == "写入测试")
fileio.safe_write_file_with_encoding(out_path, "追加", mode="a")
check("追加模式生效", open(out_path, encoding="utf-8").read() == "写入测试追加")

# ============================================================================
section("time_util：时间解析与免打扰区间")
# ============================================================================
check("parse_time('08:30') -> time(8,30)", time_util.parse_time("08:30") == datetime.time(8, 30))
check("parse_time('00:00') -> time(0,0)", time_util.parse_time("00:00") == datetime.time(0, 0))
check("parse_time 非法输入回落默认值", time_util.parse_time("垃圾", "07:15") == datetime.time(7, 15))
check("parse_time 不支持秒级格式时回落",
      time_util.parse_time("23:59:59", "00:00") == datetime.time(0, 0))
_rng = time_util.get_quiet_time_range()
check("get_quiet_time_range 返回 (起, 止) 两元素", isinstance(_rng, tuple) and len(_rng) == 2)
check("is_quiet_time 返回布尔", isinstance(time_util.is_quiet_time(), bool))

# ============================================================================
section("runtime：单点归属的根目录")
# ============================================================================
check("get_root_dir() 等于项目根", runtime.get_root_dir() == ROOT)
check("runtime.root_dir 与 get_root_dir() 一致", runtime.root_dir == runtime.get_root_dir())
check("runtime 提供了 bot 共享状态的同名占位",
      all(hasattr(runtime, n) for n in ("chat_contexts", "queue_lock", "user_queues",
                                        "can_send_messages", "user_timers")))

# ============================================================================
section("tempfiles：临时下载目录")
# ============================================================================
check("temp_download_dir() 落在项目内", tempfiles.temp_download_dir().startswith(ROOT))
check("目录名来自常量",
      os.path.basename(tempfiles.temp_download_dir()) == tempfiles.TEMP_DOWNLOAD_DIR_NAME)
_real_project_root = tempfiles._PROJECT_ROOT
try:
    tp = fresh_tmp("tempfiles")
    tempfiles._PROJECT_ROOT = tp
    os.makedirs(tempfiles.temp_download_dir(), exist_ok=True)
    with open(os.path.join(tempfiles.temp_download_dir(), "x.txt"), "w") as f:
        f.write("x")
    tempfiles.clean_up_temp_files()
    check("clean_up_temp_files 会清掉下载目录",
          not os.path.exists(tempfiles.temp_download_dir()))
    tempfiles.clean_up_temp_files()
    check("下载目录不存在时也不报错", True)
finally:
    tempfiles._PROJECT_ROOT = _real_project_root


# ============================================================================
section("chat_type：群聊/私聊判断与缓存")
# ============================================================================
class FakeChatInfo(dict):
    pass


class FakeChat:
    def __init__(self, who, chat_type):
        self.who = who
        self._info = {"who": who, "chat_type": chat_type}

    def ChatInfo(self):
        return self._info


class FakeWxForChatType:
    def __init__(self, chats):
        self._chats = chats

    def GetAllSubWindow(self):
        return self._chats


chat_type.clear_group_chat_cache()
wx_registry.register_wx(None)
check("wx 未注册时 get_chat_type_info 返回 None", chat_type.get_chat_type_info("某人") is None)
check("wx 未注册时 is_user_group_chat 默认按私聊", chat_type.is_user_group_chat("某人") is False)
check("默认结果被写入缓存", chat_type.group_chat_cache.get("某人") is False)

chat_type.clear_group_chat_cache()
wx_registry.register_wx(FakeWxForChatType([
    FakeChat("群友A", "group"),
    FakeChat("私友B", "friend"),
]))
check("群聊窗口判定为 True", chat_type.get_chat_type_info("群友A") is True)
check("私聊窗口判定为 False", chat_type.get_chat_type_info("私友B") is False)
check("未找到的窗口返回 None", chat_type.get_chat_type_info("不存在的人") is None)
check("is_user_group_chat 命中群聊", chat_type.is_user_group_chat("群友A") is True)
check("is_user_group_chat 命中私聊", chat_type.is_user_group_chat("私友B") is False)
chat_type.update_group_chat_cache()
check("update_group_chat_cache 会写入监听名单", len(chat_type.group_chat_cache) >= 1)
chat_type.clear_group_chat_cache()
check("clear_group_chat_cache 清空缓存", chat_type.group_chat_cache == {})
wx_registry.register_wx(None)

# ============================================================================
section("conversation：上下文合并 / Prompt 组装")
# ============================================================================
merged = conversation.merge_context([
    {"role": "user", "content": "a"},
    {"role": "user", "content": "b"},
    {"role": "assistant", "content": "c"},
])
check("merge_context 合并同角色连续消息",
      merged == [{"role": "user", "content": "a\nb"}, {"role": "assistant", "content": "c"}])
check("merge_context 处理空列表", conversation.merge_context([]) == [])
check("merge_context 单元素原样返回",
      conversation.merge_context([{"role": "user", "content": "x"}]) == [{"role": "user", "content": "x"}])
check("conversation.root_dir 等于项目根", conversation.root_dir == ROOT)
check("conversation.prompt_mapping 与 config.LISTEN_LIST 推导一致", conversation.prompt_mapping == {
    e[0]: e[1] for e in __import__("config").LISTEN_LIST})

_real_conv_root = conversation.root_dir
_real_conv_map = conversation.prompt_mapping
_real_dyn_cfg = conversation.get_dynamic_config
try:
    cdir = fresh_tmp("conversation")
    os.makedirs(os.path.join(cdir, "prompts"), exist_ok=True)
    with open(os.path.join(cdir, "prompts", "角色T.md"), "w", encoding="utf-8") as f:
        f.write("# 角色T\n\n## 记忆片段 [旧]\n**重要度**: 3\n**摘要**: 文件里的旧记忆\n")
    conversation.root_dir = cdir
    conversation.prompt_mapping = {"测试用户": "角色T"}
    conversation.get_dynamic_config = lambda k, d=None: False
    p_no_mem = conversation.get_user_prompt("测试用户")
    check("UPLOAD_MEMORY_TO_AI=False 时剥离记忆片段",
          "## 记忆片段" not in p_no_mem and "角色T" in p_no_mem)
    conversation.get_dynamic_config = lambda k, d=None: True
    p_mem = conversation.get_user_prompt("测试用户")
    check("开启上传记忆时保留记忆片段", "## 记忆片段" in p_mem)
    try:
        conversation.get_user_prompt("没有这个人的映射")
        check("prompt 文件缺失时抛 FileNotFoundError", False)
    except FileNotFoundError:
        check("prompt 文件缺失时抛 FileNotFoundError", True)
finally:
    conversation.root_dir = _real_conv_root
    conversation.prompt_mapping = _real_conv_map
    conversation.get_dynamic_config = _real_dyn_cfg

# ============================================================================
section("memory：艾宾浩斯遗忘曲线与记忆文件")
# ============================================================================
check("sanitize_user_id_for_filename 把非法字符换成下划线",
      memory.sanitize_user_id_for_filename("a/b:c*d") == "a_b_c_d")
_fields = memory._mem_fields({"timestamp": 5, "importance": 4, "summary": "s"}, 10)
check("_mem_fields 返回四元组", isinstance(_fields, tuple) and len(_fields) == 4)
check("_mem_half_life_hours(1,0) 等于基准", memory._mem_half_life_hours(1, 0) == 48.0)
check("_mem_half_life_hours 随重要度/复习次数增长",
      memory._mem_half_life_hours(3, 2) > memory._mem_half_life_hours(1, 0))
check("_mem_is_core 重要度达阈值 -> True",
      memory._mem_is_core({"timestamp": 0, "importance": 5, "summary": "x"}) is True)
check("_mem_is_core 重要度不足 -> False",
      memory._mem_is_core({"timestamp": 0, "importance": 4, "summary": "x"}) is False)
_f5 = memory._mem_fields(
    {"timestamp": 1, "importance": 5, "summary": "x", "strength": 99.0},
    datetime.datetime.now())
check("_mem_fields 的 strength 由 importance 推导（忽略自带的 strength 字段）", _f5[3] == 5.0)
check("_mem_fields 重要度 3 -> strength 3.0",
      memory._mem_fields({"importance": 3}, datetime.datetime.now())[3] == 3.0)
check("_mem_fields 重要度 10 被夹到 5.0",
      memory._mem_fields({"importance": 10}, datetime.datetime.now())[3] == 5.0)
# 注意 `float(memory.get('importance', 3) or 3)`：0/None/'' 都是 falsy，会退回默认 3
check("_mem_fields 重要度 0 视为缺省 3（falsy 回落）",
      memory._mem_fields({"importance": 0}, datetime.datetime.now())[3] == 3.0)
check("_mem_fields 重要度 None 视为缺省 3",
      memory._mem_fields({"importance": None}, datetime.datetime.now())[3] == 3.0)
check("_mem_fields 负重要度被夹到 1.0",
      memory._mem_fields({"importance": -5}, datetime.datetime.now())[3] == 1.0)
_now = datetime.datetime(2026, 10, 7, 12, 0, 0)
_m_unknown_ts = {"timestamp": "不是时间", "importance": 5, "summary": "z"}
check("_mem_fields 时间戳无法解析时以 now 兜底",
      memory._mem_fields(dict(_m_unknown_ts), _now)[2] == _now)
check("last_access == now 时留存度等于推导出的 strength",
      memory.memory_retention_score(dict(_m_unknown_ts), _now) == 5.0)
_m_old = {"timestamp": "2026-10-07 Wednesday 00:00:00", "importance": 5, "summary": "z"}
check("久未访问的记忆留存度低于 strength",
      memory.memory_retention_score(dict(_m_old), _now) < 5.0)

_real_mp_core = memory.MAX_MEMORY_NUMBER
try:
    memory.MAX_MEMORY_NUMBER = 3
    core = [{"timestamp": 1, "importance": 5, "summary": f"核心{i}", "strength": 1.0, "hits": 0}
            for i in range(2)]
    normal = [{"timestamp": i, "importance": 1, "summary": f"普通{i}", "strength": 1.0, "hits": 0}
              for i in range(10)]
    kept = memory.cleanup_json_memories(core + normal)
    check("cleanup_json_memories 不超过上限", len(kept) <= 3)
    check("cleanup_json_memories 核心记忆全部保留",
          sum(1 for m in kept if m["summary"].startswith("核心")) == 2)
    check("cleanup_json_memories 未超限时原样返回", memory.cleanup_json_memories(normal[:2]) == normal[:2])
finally:
    memory.MAX_MEMORY_NUMBER = _real_mp_core

check("format_json_memories_for_prompt 空输入返回空串",
      memory.format_json_memories_for_prompt([]) == "")
_fmt = memory.format_json_memories_for_prompt(
    [{"timestamp": "2026-10-07", "importance": 5, "summary": "摘要内容"}])
check("format_json_memories_for_prompt 含片段头与摘要",
      "## 记忆片段" in _fmt and "摘要内容" in _fmt and "**重要度**: 5" in _fmt)

# ---- 以下全部写入本测试自己的临时目录 ----
_real_mem_root = memory.root_dir
_real_mem_map = memory.prompt_mapping
try:
    mdir = fresh_tmp("memory")
    os.makedirs(os.path.join(mdir, "prompts"), exist_ok=True)
    with open(os.path.join(mdir, "prompts", "角色M.md"), "w", encoding="utf-8") as f:
        f.write("# 角色M\n")
    memory.root_dir = mdir
    memory.CORE_MEMORY_DIR = "CoreMemory"
    memory.prompt_mapping = {"测试用户": "角色M"}

    p = memory.get_core_memory_file_path("测试用户")
    check("get_core_memory_file_path 用 prompt 名拼文件名",
          os.path.basename(p) == "测试用户_角色M_core_memory.json")
    check("核心记忆文件不存在时返回空列表", memory.load_core_memory_from_json("测试用户") == [])

    mems = [{"timestamp": "2026-10-07", "importance": 4, "summary": "往返", "strength": 3.0, "hits": 1}]
    memory.save_core_memory_to_json("测试用户", mems)
    check("save/load 核心记忆往返一致", memory.load_core_memory_from_json("测试用户") == mems)

    memory.add_memory_to_json("测试用户", "2026-10-08", "新增记忆", 4)
    after_add = memory.load_core_memory_from_json("测试用户")
    check("add_memory_to_json 追加一条", len(after_add) == len(mems) + 1)
    check("add_memory_to_json 写入的摘要正确",
          any(m.get("summary") == "新增记忆" for m in after_add))
    check("add_memory_to_json 透传重要度",
          any(m.get("summary") == "新增记忆" and m.get("importance") == 4 for m in after_add))

    memory.manage_core_memory_capacity("测试用户")
    check("manage_core_memory_capacity 在上限内不删记忆",
          len(memory.load_core_memory_from_json("测试用户")) == len(after_add))
    memory.manage_user_memory_capacity("测试用户")
    check("manage_user_memory_capacity 可执行", True)

    memory.log_user_message_to_memory("测试用户", "用户原话")
    memory.log_ai_reply_to_memory("测试用户", "AI回复")
    memory.log_original_message_to_memory("测试用户", "原始消息")
    log_path = os.path.join(mdir, "Memory_Temp", "测试用户_角色M_log.txt")
    check("三个 log_* 写入同一个日志文件", os.path.exists(log_path))
    log_txt = open(log_path, encoding="utf-8").read() if os.path.exists(log_path) else ""
    check("日志文件含三类内容",
          "用户原话" in log_txt and "AI回复" in log_txt and "原始消息" in log_txt)

    memory.append_to_memory_section("测试用户", "新记忆片段内容")
    prompt_txt = open(os.path.join(mdir, "prompts", "角色M.md"), encoding="utf-8").read()
    check("append_to_memory_section 写进 prompt 文件", "新记忆片段内容" in prompt_txt)

    memory.clear_memory_temp_files("测试用户")
    check("clear_memory_temp_files 按用户清理", not os.path.exists(log_path))

    # manage_memory_capacity：传入显式文件路径，做编码兜底 + 记忆淘汰
    bad = os.path.join(mdir, "bad_encoding.md")
    with open(bad, "wb") as f:
        f.write("## 记忆片段 [x]\n**重要度**: 3\n**摘要**: 编码测试\n".encode("gbk"))
    memory.manage_memory_capacity(bad)
    fixed = open(bad, encoding="utf-8").read()
    check("manage_memory_capacity 把 GBK 文件转成 UTF-8 且内容不丢", "编码测试" in fixed)
    check("manage_memory_capacity 转换后留下备份文件",
          any(n.startswith("bad_encoding.md.bak_") for n in os.listdir(mdir)))
finally:
    memory.root_dir = _real_mem_root
    memory.prompt_mapping = _real_mem_map

# ============================================================================
section("sender：发送侧文本清洗")
# ============================================================================
check("remove_timestamps 去掉行首时间戳",
      sender.remove_timestamps("[2026-10-07 Tuesday 12:00:00] 你好") == "你好")
check("remove_timestamps 对无时间戳文本无副作用", sender.remove_timestamps("你好") == "你好")
check("remove_parentheses_and_content 去半角括号", sender.remove_parentheses_and_content("你(笑)好") == "你好")
check("remove_parentheses_and_content 去全角括号", sender.remove_parentheses_and_content("你（笑）好") == "你好")
_parts = sender.split_message_with_context("第一句\\第二句")
check("split_message_with_context 按反斜杠分段", isinstance(_parts, list) and _parts == ["第一句", "第二句"])
check("split_message_with_context 无分隔时返回单元素", sender.split_message_with_context("abc") == ["abc"])
_empty_emoji = sender.send_emoji("")
check("send_emoji 空情绪返回 None", _empty_emoji is None)
check("send_emoji 未知情绪返回 None", sender.send_emoji("绝不存在的情绪XYZ") is None)

# ============================================================================
section("reminders / ai_client / commands：文本解析工具")
# ============================================================================
check("extract_last_json_or_null 无 JSON 返回 None",
      reminders.extract_last_json_or_null("完全没有 json") is None)
check("extract_last_json_or_null 取最后一个 JSON",
      reminders.extract_last_json_or_null('{"a":1} 中间 {"b":2}') == '{"b":2}')
_dt = datetime.datetime.now() + datetime.timedelta(seconds=90)
check("format_delay_approx 输出人类可读延迟", "分钟" in reminders.format_delay_approx(90, _dt))
_wait = reminders.get_random_wait_time()
check("get_random_wait_time 落在配置区间内", 0.5 * 3600 <= _wait <= 1.0 * 3600)
check("strip_before_thought_tags 去掉思考前缀",
      ai_client.strip_before_thought_tags("想了很久</think>真正的回答") == "真正的回答")
check("strip_before_thought_tags 无标签时原样返回",
      ai_client.strip_before_thought_tags("没有标签") == "没有标签")
check("_extract_command_from_text 识别 / 开头命令",
      commands._extract_command_from_text("/重启") == "/重启")
check("_extract_command_from_text 保留命令参数",
      commands._extract_command_from_text("/重启 现在") == "/重启 现在")
check("_extract_command_from_text 非命令返回 None",
      commands._extract_command_from_text("普通消息") is None)
check("_extract_command_from_text 只认首行",
      commands._extract_command_from_text("前言\n/清空上下文") is None)

# ============================================================================
section("online：联网搜索（注入式客户端）")
# ============================================================================
# 单元测试不访问真实搜索引擎；联网检索/回退逻辑另有 tests/test_online_search.py 覆盖。
_orig_online_search_web = online.search_web
online.search_web = lambda *a, **k: []
check("online 客户端为 None 时返回 None",
      online.get_online_model_response(None, "查询", "u1") is None)


def make_fake_online(content="在线答案", boom=None, no_choices=False):
    captured = {}

    def create(**kw):
        captured.update(kw)
        if boom:
            raise boom
        resp = types.SimpleNamespace()
        resp.choices = [] if no_choices else [
            types.SimpleNamespace(message=types.SimpleNamespace(content=content))]
        return resp

    client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
    return client, captured


_c, _kw = make_fake_online()
check("online 正常返回内容", online.get_online_model_response(_c, "查示例城市天气", "u2") == "在线答案")
check("online 传入 model/temperature/max_tokens",
      "model" in _kw and _kw.get("temperature") is not None and _kw.get("max_tokens"))
check("online 把查询与固定提示拼进 prompt",
      "查示例城市天气" in _kw["messages"][0]["content"] and "示例城市" in _kw["messages"][0]["content"])
check("online stream=False", _kw.get("stream") is False)
_c3, _ = make_fake_online(content="先想</think>最终回答")
check("online 剥离 </think> 之前的内容",
      online.get_online_model_response(_c3, "q", "u3") == "最终回答")
_c4, _ = make_fake_online(no_choices=True)
check("online 空 choices 返回 None", online.get_online_model_response(_c4, "q", "u4") is None)
_c5, _ = make_fake_online(content=None)
check("online 空 content 返回 None", online.get_online_model_response(_c5, "q", "u5") is None)
_c6, _ = make_fake_online(boom=RuntimeError("网络炸了"))
check("online 异常被吞掉并返回 None（不打断消息流程）",
      online.get_online_model_response(_c6, "q", "u6") is None)
online.search_web = _orig_online_search_web

# ============================================================================
section("keepalive：注入式监听重建")
# ============================================================================
_ka_calls = []


class FakeWxForKeepAlive:
    listen = {"已监听的人": object()}

    def AddListenChat(self, nickname, callback):
        _ka_calls.append((nickname, callback))


def _fake_cb(msg, chat):
    pass


_ka_real_sleep = keepalive.time.sleep
keepalive.time.sleep = lambda s: (_ for _ in ()).throw(StopIteration)
try:
    keepalive.keep_alive(FakeWxForKeepAlive(), ["已监听的人", "丢失的人"], _fake_cb)
except StopIteration:
    pass
finally:
    keepalive.time.sleep = _ka_real_sleep
check("keep_alive 只重加丢失的用户",
      [c[0] for c in _ka_calls] == ["丢失的人"])
check("keep_alive 使用注入的回调", _ka_calls and _ka_calls[0][1] is _fake_cb)

_ka_calls.clear()
keepalive.time.sleep = lambda s: (_ for _ in ()).throw(StopIteration)
try:
    keepalive.keep_alive(FakeWxForKeepAlive(), ["已监听的人"], _fake_cb)
except StopIteration:
    pass
finally:
    keepalive.time.sleep = _ka_real_sleep
check("keep_alive 名单完整时不重加", _ka_calls == [])

# ============================================================================
section("heartbeat：注入式心跳与失败退避")
# ============================================================================
_hb_seen = {}


def _fake_post(url, json=None, timeout=None):
    _hb_seen.update(url=url, json=json, timeout=timeout)
    return types.SimpleNamespace(status_code=200)


_hb_real_post = heartbeat.requests.post
heartbeat.requests.post = _fake_post
try:
    ok = heartbeat.send_heartbeat("http://localhost:5000")
    check("send_heartbeat 成功返回 True", ok is True)
    check("send_heartbeat 打对 URL", _hb_seen["url"] == "http://localhost:5000/bot_heartbeat")
    check("send_heartbeat payload 含 pid 且 status=alive",
          _hb_seen["json"].get("status") == "alive" and "pid" in _hb_seen["json"])
    check("send_heartbeat 超时 5 秒", _hb_seen["timeout"] == 5)

    def _fail_post(url, json=None, timeout=None):
        return types.SimpleNamespace(status_code=500)

    heartbeat.requests.post = _fail_post
    check("send_heartbeat 非 200 返回 False", heartbeat.send_heartbeat("http://x") is False)

    def _boom_post(url, json=None, timeout=None):
        raise heartbeat.requests.exceptions.RequestException("断网")

    heartbeat.requests.post = _boom_post
    check("send_heartbeat 网络异常返回 False", heartbeat.send_heartbeat("http://x") is False)
finally:
    heartbeat.requests.post = _hb_real_post

_hb_sleeps = []
_hb_real_sleep = heartbeat.time.sleep
_real_send_heartbeat = heartbeat.send_heartbeat


def _hb_sleep(s):
    _hb_sleeps.append(s)
    if len(_hb_sleeps) >= 4:
        raise StopIteration


heartbeat.time.sleep = _hb_sleep
heartbeat.send_heartbeat = lambda base: False
try:
    heartbeat.heartbeat_thread_func("http://x", 5)
except StopIteration:
    pass
finally:
    heartbeat.time.sleep = _hb_real_sleep
    heartbeat.send_heartbeat = _real_send_heartbeat
check("心跳连续失败 3 次后进入退避间隔", _hb_sleeps == [5, 5, 30, 30])

# 恢复成功时应回到正常间隔
_hb_sleeps.clear()
_hb_state = {"fail": 2}


def _flaky_send(base):
    if _hb_state["fail"] > 0:
        _hb_state["fail"] -= 1
        return False
    return True


heartbeat.time.sleep = _hb_sleep
heartbeat.send_heartbeat = _flaky_send
try:
    heartbeat.heartbeat_thread_func("http://x", 5)
except StopIteration:
    pass
finally:
    heartbeat.time.sleep = _hb_real_sleep
    heartbeat.send_heartbeat = _real_send_heartbeat
check("心跳恢复后回到正常间隔", _hb_sleeps == [5, 5, 5, 5])

# ============================================================================
section("monitor：内存监控（假 psutil）")
# ============================================================================
_gc_called = []
_real_collect = gc.collect
_real_process = None
_fake_psutil = types.ModuleType("psutil")


class _FakeMemInfo:
    rss = 500 * 1024 * 1024          # 500MB > 328MB 阈值


class _FakeProcess:
    def __init__(self, pid):
        self.pid = pid

    def memory_info(self):
        return _FakeMemInfo()


_fake_psutil.Process = _FakeProcess
_old_psutil = sys.modules.get("psutil")
sys.modules["psutil"] = _fake_psutil
gc.collect = lambda *a, **k: _gc_called.append(1)
_mon_real_sleep = monitor.time.sleep
monitor.time.sleep = lambda s: (_ for _ in ()).throw(StopIteration)
try:
    monitor.monitor_memory_usage()
except StopIteration:
    pass
finally:
    monitor.time.sleep = _mon_real_sleep
    gc.collect = _real_collect
    if _old_psutil is not None:
        sys.modules["psutil"] = _old_psutil
    else:
        sys.modules.pop("psutil", None)
check("超过阈值时触发 gc.collect", len(_gc_called) >= 1)


class _LowMemInfo:
    rss = 10 * 1024 * 1024


class _LowProcess:
    def __init__(self, pid):
        pass

    def memory_info(self):
        return _LowMemInfo()


_fake_psutil.Process = _LowProcess
sys.modules["psutil"] = _fake_psutil
_gc_called.clear()
gc.collect = lambda *a, **k: _gc_called.append(1)
monitor.time.sleep = lambda s: (_ for _ in ()).throw(StopIteration)
try:
    monitor.monitor_memory_usage()
except StopIteration:
    pass
finally:
    monitor.time.sleep = _mon_real_sleep
    gc.collect = _real_collect
    if _old_psutil is not None:
        sys.modules["psutil"] = _old_psutil
    else:
        sys.modules.pop("psutil", None)
check("未超阈值时不触发 gc.collect", _gc_called == [])

# ============================================================================
section("security：不受信域名判断（放行优先）")
# ============================================================================
check("可信域名放行", security.is_base_url_untrusted("https://api.deepseek.com/v1") is False)
check("空 base_url 放行", security.is_base_url_untrusted("") is False)

# ============================================================================
# 清理
# ============================================================================
shutil.rmtree(TMP, ignore_errors=True)

print("\n" + "=" * 60)
print(f"通过 {PASS} 项，失败 {FAIL} 项")
if FAILED:
    print("失败项：" + ", ".join(FAILED))
print("=" * 60)
sys.exit(1 if FAIL else 0)
