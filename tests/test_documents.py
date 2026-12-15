# -*- coding: utf-8 -*-
"""
文档阅读模块的离线测试（不依赖微信、不联网）

运行方式（在 WeChatBot 目录下）：
    python -m tests.test_documents
或：
    python tests/test_documents.py

覆盖场景：
    1. 扩展名嗅探 + magic bytes 校验（含「改名的假文档」）
    2. 危险类型拦截（zip / exe）
    3. 文本多编码读取（UTF-8 / GBK 中文）
    4. 二进制文件误判为文本时优雅降级
    5. 空文件
    6. 损坏 / 非 PDF 的「PDF」
    7. 超长文档 → 骨架视图（结构大纲 + 抽样）
    8. 全文注入（短文档）
    9. PPTX / DOCX / XLSX / PDF 真实样例解析
   10. 文档缓存：写入 → 命中 → 按用户隔离 → 清理
   11. handle_file_message 的路由决策（功能关闭 / 危险类型 / 超限 / 下载失败）
"""

import os
import shutil
import sys
import tempfile
import traceback
import zipfile

# 允许直接以脚本方式运行
_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from wechatbot import documents as D  # noqa: E402

_PASS = 0
_FAIL = 0
_FAILED_NAMES = []


def check(name, condition, detail=""):
    global _PASS, _FAIL
    if condition:
        _PASS += 1
        print(f"  [PASS] {name}")
    else:
        _FAIL += 1
        _FAILED_NAMES.append(name)
        print(f"  [FAIL] {name} {detail}")


def section(title):
    print(f"\n=== {title} ===")


class FakeFileMessage:
    """最小化的文件消息替身。"""

    def __init__(self, path=None, type_='file', filename=None, raise_on_download=False):
        self.path = path
        self.type = type_
        self.filename = filename
        self.raise_on_download = raise_on_download
        self.download_calls = 0

    def download(self, *args, **kwargs):
        self.download_calls += 1
        if self.raise_on_download:
            raise RuntimeError("模拟下载失败")
        return self.path


def write_text(path, text, encoding='utf-8'):
    with open(path, 'w', encoding=encoding) as f:
        f.write(text)
    return path


class patch_cfg:
    """
    临时覆盖配置项。

    注意：documents._cfg() 优先读真实 config.py 的模块属性，
    因此仅改 _DEFAULTS 是无效的（测试初期踩过这个坑）。
    这里同时 patch config 模块属性与 _DEFAULTS，保证两种取值路径都被覆盖。
    """

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.saved = {}

    def __enter__(self):
        cfg_mod = None
        try:
            import config as cfg_mod  # noqa: F401
        except Exception:
            cfg_mod = None
        for key, value in self.kwargs.items():
            self.saved[key] = (cfg_mod, getattr(cfg_mod, key, _MISSING) if cfg_mod else _MISSING,
                               D._DEFAULTS.get(key, _MISSING))
            if cfg_mod is not None:
                setattr(cfg_mod, key, value)
            D._DEFAULTS[key] = value
        return self

    def __exit__(self, *exc):
        for key, (cfg_mod, old_mod, old_default) in self.saved.items():
            if cfg_mod is not None:
                if old_mod is _MISSING:
                    try:
                        delattr(cfg_mod, key)
                    except Exception:
                        pass
                else:
                    setattr(cfg_mod, key, old_mod)
            if old_default is _MISSING:
                D._DEFAULTS.pop(key, None)
            else:
                D._DEFAULTS[key] = old_default
        return False


class _Missing:
    def __repr__(self):
        return '<MISSING>'


_MISSING = _Missing()


# ---------------------------------------------------------------- 1. 嗅探
def test_sniff(tmp):
    section("1. 类型嗅探（扩展名 + magic bytes）")

    p = write_text(os.path.join(tmp, 'a.md'), "# 标题\n内容")
    check("md → text", D.sniff_kind(p) == 'text')

    p = write_text(os.path.join(tmp, 'note.txt'), "你好")
    check("txt → text", D.sniff_kind(p) == 'text')

    p = write_text(os.path.join(tmp, 'script.py'), "print(1)")
    check("py → text", D.sniff_kind(p) == 'text')

    # 改名的假文档：扩展名是 .txt，内容其实是 zip
    p = os.path.join(tmp, 'fake.txt')
    with zipfile.ZipFile(p, 'w') as z:
        z.writestr('x.txt', 'hello')
    check("zip 改名 txt → blocked", D.sniff_kind(p) == 'blocked')

    # 改名的假文档：扩展名是 .md，内容其实是 exe
    p = os.path.join(tmp, 'fake.md')
    with open(p, 'wb') as f:
        f.write(b'MZ\x90\x00\x03\x00\x00\x00')
    check("exe 改名 md → blocked", D.sniff_kind(p) == 'blocked')

    # 真 PDF
    p = os.path.join(tmp, 'real.pdf')
    with open(p, 'wb') as f:
        f.write(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
    check("pdf 头 → pdf", D.sniff_kind(p) == 'pdf')

    # PNG
    p = os.path.join(tmp, 'pic.png')
    with open(p, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + b'\x00' * 32)
    check("png → image", D.sniff_kind(p) == 'image')

    # 老版 OLE 文档
    p = os.path.join(tmp, 'old.doc')
    with open(p, 'wb') as f:
        f.write(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\x00' * 32)
    check("OLE2 → doc", D.sniff_kind(p) == 'doc')

    # 无扩展名的纯文本
    p = write_text(os.path.join(tmp, 'noext'), "plain text content")
    check("无扩展名文本 → unsupported（保守，不猜）", D.sniff_kind(p) == 'unsupported')


# ---------------------------------------------------------------- 2. 危险类型
def test_blocked(tmp):
    section("2. 危险类型拦截")

    p = os.path.join(tmp, 'tool.exe')
    with open(p, 'wb') as f:
        f.write(b'MZ\x90\x00' + b'\x00' * 64)
    r = D.parse_document(p)
    check("exe 不解析", r.ok is False)
    check("exe 有安全提示", any('安全' in w for w in r.warnings), r.warnings)

    p = write_text(os.path.join(tmp, 'data.zip'), "PK fake")
    r = D.parse_document(p)
    check("zip 不解析", r.ok is False)


# ---------------------------------------------------------------- 3. 编码
def test_encoding(tmp):
    section("3. 多编码文本读取")

    p = write_text(os.path.join(tmp, 'utf8.txt'), "中文内容 UTF-8 ✅", encoding='utf-8')
    r = D.parse_document(p)
    check("utf-8 解析成功", r.ok)
    check("utf-8 内容正确", "中文内容" in r.content)
    check("utf-8 记录编码", r.meta.get('encoding') == 'utf-8', r.meta)

    try:
        p = write_text(os.path.join(tmp, 'gbk.txt'), "这是GBK编码的中文内容", encoding='gbk')
    except UnicodeEncodeError:
        p = None
    if p:
        r = D.parse_document(p)
        check("gbk 解析成功", r.ok)
        check("gbk 中文未乱码", "GBK编码的中文" in r.content, r.content[:60])
        check("gbk 记录编码", r.meta.get('encoding') in ('gbk', 'gb2312'), r.meta)

    # 无副作用的读法：不应产生 .bak_ 备份（文档来自微信下载目录，不该改写）
    before = set(os.listdir(tmp))
    r = D.parse_document(p) if p else None
    after = set(os.listdir(tmp))
    check("读取不产生 .bak_ 备份文件", not any('bak_' in n for n in (after - before)), after - before)


# ---------------------------------------------------------------- 4. 二进制 / 空文件
def test_binary_and_empty(tmp):
    section("4. 二进制与空文件降级")

    p = os.path.join(tmp, 'blob.md')
    with open(p, 'wb') as f:
        f.write(bytes(range(256)) * 16)  # 含 NUL，即使扩展名是 md
    r = D.parse_document(p)
    check("二进制内容不产生文本", r.ok is False)

    p = os.path.join(tmp, 'empty.txt')
    write_text(p, "")
    r = D.parse_document(p)
    check("空文件不报错", r.ok is False)
    check("空文件有说明", len(r.warnings) > 0, r.warnings)


# ---------------------------------------------------------------- 5. 坏 PDF
def test_broken_pdf(tmp):
    section("5. 损坏 PDF 优雅降级")

    p = os.path.join(tmp, 'broken.pdf')
    with open(p, 'wb') as f:
        f.write(b'%PDF-1.4\n' + b'this is not a real pdf body' * 10)
    r = D.parse_document(p)
    check("坏 PDF 不抛异常", isinstance(r, D.DocumentResult))
    check("坏 PDF ok=False", r.ok is False)
    check("坏 PDF 有警告", len(r.warnings) > 0, r.warnings)
    text = D.render_for_ai(r)
    check("坏 PDF 渲染不抛异常且含文件名", 'broken.pdf' in text)


# ---------------------------------------------------------------- 6. 骨架视图
def test_skeleton_and_policy(tmp):
    section("6. 长度策略与骨架视图")

    lines = ["# 项目说明", "", "## 安装", "pip install xxx", ""]
    for i in range(300):
        lines.append(f"def func_{i}(a, b):")
        lines.append(f"    return a + b  # 第{i}个函数")
    lines.append("## 结尾")
    long_text = "\n".join(lines)

    p = write_text(os.path.join(tmp, 'long.py'), long_text)
    r = D.parse_document(p, max_chars=200000)
    check("超长文档解析成功", r.ok)
    check("超长文档行数统计", r.meta.get('lines', 0) > 500, r.meta)

    skeleton = D.build_skeleton(long_text, 'long.py', max_lines=20, head_chars=200, sample_lines=10)
    check("骨架含标题", '【文档' in skeleton or '文档：' in skeleton)
    check("骨架含结构大纲", '结构大纲' in skeleton)
    check("骨架含 def", 'def func_0' in skeleton, skeleton[:400])
    check("骨架有长度上限", len(skeleton) < len(long_text) / 2, f"{len(skeleton)} vs {len(long_text)}")

    # 渲染时的长度策略：原文远超 inline 上限 → 不应全文注入
    with patch_cfg(DOCUMENT_INLINE_MAX_CHARS=1000):
        rendered = D.render_for_ai(r, 'long.py')
        check("超长文档标记为骨架视图", '骨架视图' in rendered)
        check("超长文档未全文注入", len(rendered) < len(long_text), f"{len(rendered)} vs {len(long_text)}")
        check("渲染含文件名", 'long.py' in rendered)

    # 短文档 → 全文注入
    p = write_text(os.path.join(tmp, 'short.md'), "# 短文档\n就一句话。")
    r = D.parse_document(p)
    rendered = D.render_for_ai(r, 'short.md')
    check("短文档全文注入", '全文' in rendered and '就一句话' in rendered)

    # 空内容渲染
    r_empty = D.DocumentResult(ok=False, filename='x.md', warnings=['测试警告'])
    rendered = D.render_for_ai(r_empty)
    check("失败文档渲染含警告", '测试警告' in rendered)
    check("失败文档渲染不抛异常", 'x.md' in rendered)


# ---------------------------------------------------------------- 7. 真实富文本样例
def test_rich_formats(tmp):
    section("7. PDF / DOCX / XLSX / PPTX 真实解析")

    # --- PDF ---
    pdf_path = os.path.join(tmp, 'sample.pdf')
    if _make_pdf(pdf_path):
        r = D.parse_document(pdf_path)
        if r.kind == 'pdf' and not any('未安装' in w for w in r.warnings):
            check("pdf 解析成功", r.ok, r.warnings)
            check("pdf 含正文", 'Hello Document' in r.content, r.content[:120])
            check("pdf 记录页数", r.meta.get('pages', 0) >= 1, r.meta)
        else:
            check("pdf 跳过（pypdf 不可用）", True)
    else:
        check("pdf 样例构造跳过", True)

    # --- DOCX ---
    docx_path = os.path.join(tmp, 'sample.docx')
    if _make_docx(docx_path):
        r = D.parse_document(docx_path)
        if not any('未安装' in w for w in r.warnings):
            check("docx 解析成功", r.ok, r.warnings)
            check("docx 含段落文字", '季度报告' in r.content, r.content[:160])
            check("docx 含表格", '表格' in r.content, r.content[:300])
            check("docx 统计表格数", r.meta.get('tables', 0) >= 1, r.meta)
        else:
            check("docx 跳过（python-docx 不可用）", True)
    else:
        check("docx 样例构造跳过", True)

    # --- XLSX ---
    xlsx_path = os.path.join(tmp, 'sample.xlsx')
    if _make_xlsx(xlsx_path):
        r = D.parse_document(xlsx_path)
        if not any('未安装' in w for w in r.warnings):
            check("xlsx 解析成功", r.ok, r.warnings)
            check("xlsx 含表头", '姓名' in r.content, r.content[:160])
            check("xlsx 含数据行", '张三' in r.content, r.content[:200])
            check("xlsx 统计工作表", bool(r.meta.get('sheets')), r.meta)
        else:
            check("xlsx 跳过（openpyxl 不可用）", True)
    else:
        check("xlsx 样例构造跳过", True)

    # --- PPTX ---
    pptx_path = os.path.join(tmp, 'sample.pptx')
    if _make_pptx(pptx_path):
        r = D.parse_document(pptx_path)
        if not any('未安装' in w for w in r.warnings):
            check("pptx 解析成功", r.ok, r.warnings)
            check("pptx 含文字", '产品发布' in r.content, r.content[:160])
        else:
            check("pptx 跳过（python-pptx 不可用）", True)
    else:
        check("pptx 样例构造跳过", True)


def _make_pdf(path):
    """
    手写一个最小但合法的 PDF（含真实文字），不依赖报告生成库。

    这样测试才能真正验证「PDF 文字抽取」，而不是只验证入口不崩。
    """
    content_stream = b"BT /F1 24 Tf 72 700 Td (Hello Document) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content_stream)).encode() + b" >>\nstream\n" + content_stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += str(i).encode() + b" 0 obj\n" + body + b"\nendobj\n"

    xref_pos = len(out)
    n = len(objects) + 1
    out += b"xref\n0 " + str(n).encode() + b"\n"
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += ("%010d 00000 n \n" % off).encode()
    out += b"trailer\n<< /Size " + str(n).encode() + b" /Root 1 0 R >>\n"
    out += b"startxref\n" + str(xref_pos).encode() + b"\n%%EOF\n"

    with open(path, 'wb') as f:
        f.write(bytes(out))
    return True


def _make_docx(path):
    try:
        import docx
        doc = docx.Document()
        doc.add_heading('季度报告', level=1)
        doc.add_paragraph('本季度营收同比增长 12%。')
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = '项目'
        table.cell(0, 1).text = '金额'
        table.cell(1, 0).text = '营收'
        table.cell(1, 1).text = '100万'
        doc.save(path)
        return True
    except ImportError:
        print("    (python-docx 未安装，跳过 DOCX 样例)")
        return False
    except Exception as e:
        print(f"    (构造 DOCX 样例失败: {e})")
        return False


def _make_xlsx(path):
    try:
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = '销售数据'
        ws.append(['姓名', '城市', '销售额'])
        ws.append(['张三', '西安', 1200])
        ws.append(['李四', '北京', 900])
        wb.save(path)
        return True
    except ImportError:
        print("    (openpyxl 未安装，跳过 XLSX 样例)")
        return False
    except Exception as e:
        print(f"    (构造 XLSX 样例失败: {e})")
        return False


def _make_pptx(path):
    try:
        from pptx import Presentation
        from pptx.util import Emu
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        # 不依赖 Pillow：直接放文本框，不用带占位图的版式
        textbox = slide.shapes.add_textbox(Emu(914400), Emu(914400), Emu(5486400), Emu(1828800))
        text_frame = textbox.text_frame
        text_frame.text = '产品发布计划'
        text_frame.add_paragraph().text = '第一阶段：内测'
        prs.save(path)
        return True
    except ImportError as e:
        print(f"    (python-pptx 不可用，跳过 PPTX 样例: {e})")
        return False
    except Exception as e:
        print(f"    (构造 PPTX 样例失败: {type(e).__name__}: {e})")
        return False


# ---------------------------------------------------------------- 8. 缓存
def test_cache(tmp):
    section("8. 文档缓存与隔离")

    # 注意：缓存目录在 main() 里已统一重定向到临时目录（见 set_cache_dir_override），
    # 这里不再单独改配置，否则测试会读到项目 Memory_Temp 里的真实缓存。
    src = write_text(os.path.join(tmp, 'cached.md'), "# 缓存测试\n内容ABC")
    D.clear_cache()

    r = D.process_file(src, user_id='userA', filename='cached.md')
    check("首次处理含内容", '内容ABC' in r)
    check("首次不是缓存", '本地缓存' not in r)

    hit = D.get_cached('userA', 'cached.md')
    check("缓存已写入", hit is not None and '内容ABC' in hit.get('content', ''))

    r2 = D.process_file(src, user_id='userA', filename='cached.md')
    check("二次处理命中缓存", '本地缓存' in r2, r2[:200])
    check("缓存内容一致", '内容ABC' in r2)

    check("其他用户缓存隔离", D.get_cached('userB', 'cached.md') is None)

    removed = D.clear_cache('userA')
    check("按用户清理缓存", removed >= 1, removed)
    check("清理后缓存为空", D.get_cached('userA', 'cached.md') is None)

    # 解析失败的文件不应写入缓存
    bad = os.path.join(tmp, 'bad.md')
    with open(bad, 'wb') as f:
        f.write(b'\x00' * 100)
    D.process_file(bad, user_id='userC', filename='bad.md')
    check("解析失败不写缓存", D.get_cached('userC', 'bad.md') is None)


# ---------------------------------------------------------------- 9. 文件消息入口
def test_handle_file_message(tmp):
    section("9. handle_file_message 路由决策")

    # 清缓存：缓存是跨调用持久化的，残留条目会让本组用例互相干扰
    D.clear_cache()
    src = write_text(os.path.join(tmp, 'msg.md'), "# 来自微信的文件\n关键内容XYZ")

    msg = FakeFileMessage(path=src, filename='msg.md')
    out = D.handle_file_message(msg, 'userX')
    check("正常路径返回内容", out is not None and '关键内容XYZ' in out, str(out)[:120])
    check("下载被调用一次", msg.download_calls == 1)

    # 功能关闭
    with patch_cfg(ENABLE_DOCUMENT_READING=False):
        out = D.handle_file_message(FakeFileMessage(path=src, filename='msg.md'), 'userX')
        check("功能关闭时返回 None", out is None)

    # 下载失败（重试后仍失败）
    msg = FakeFileMessage(path=None, filename='fail.md', raise_on_download=True)
    out = D.handle_file_message(msg, 'userX', download_retries=2)
    check("下载失败不抛异常", out is not None)
    check("下载失败有提示", '下载失败' in str(out), str(out)[:120])
    # 说明：健壮的下载助手每次重试会依次尝试多种调用签名
    # （dir_path / save_path / 无参 / force_click），因此调用次数 > 重试次数。
    # 这里验证「确实重试了」且「次数有界（不会无限循环）」，而非死磕具体数字。
    check("下载有重试（多次尝试）", msg.download_calls > 2, msg.download_calls)
    check("下载次数有界（无死循环）", msg.download_calls <= 20, msg.download_calls)

    # 下载返回空路径
    msg = FakeFileMessage(path=None, filename='none.md')
    out = D.handle_file_message(msg, 'userX', download_retries=1)
    check("空路径有提示", out is not None and '下载失败' in str(out))

    # 危险类型：直接拒绝，不下载
    msg = FakeFileMessage(path=src, filename='virus.exe')
    out = D.handle_file_message(msg, 'userX')
    check("危险类型不下载", msg.download_calls == 0, msg.download_calls)
    check("危险类型有说明", '安全' in str(out))

    # 体积超限（1e-06 MB ≈ 1 字节，任何非空文件都会触发）
    big = os.path.join(tmp, 'big.md')
    write_text(big, "# big\n" + "A" * 1024)
    with patch_cfg(DOCUMENT_MAX_FILE_MB=1e-06):
        out = D.handle_file_message(FakeFileMessage(path=big, filename='big.md'), 'userX')
        check("超限文件被拒绝", '上限' in str(out), str(out)[:120])

        # 回归点：不同名的新文件必须走「校验 + 下载」路径，不能被旧缓存顶掉
        # （曾出现的缺陷：按文件名查缓存时找不到精确匹配就回退到「最近一份」）
        other = os.path.join(tmp, 'another.md')
        write_text(other, "# 另一个文件\n内容不同")
        out = D.handle_file_message(FakeFileMessage(path=other, filename='another.md'), 'userX')
        check("不同名新文件不走旧缓存", '本地缓存' not in str(out), str(out)[:120])
        check("不同名新文件仍受体积限制", '上限' in str(out), str(out)[:120])

    # 体积上限为负数 → 视为不限制（不应误伤正常文件）
    with patch_cfg(DOCUMENT_MAX_FILE_MB=-1):
        small = write_text(os.path.join(tmp, 'small.md'), "# 小文件\n正常内容")
        out = D.handle_file_message(FakeFileMessage(path=small, filename='small.md'), 'userX')
        check("负数上限视为不限制", '上限' not in str(out) and '正常内容' in str(out), str(out)[:120])

    # 取不到文件大小时必须 fail-closed（回归：曾因 OSError 让 size_mb 落到 0 而静默跳过校验）
    class GhostMsg:
        filename = 'ghost.md'

        def __init__(self, target):
            self.target = target

        def download(self):
            # 下载"成功"返回一个随即被删除的路径，模拟文件在教学间隙消失
            return self.target
    ghost = os.path.join(tmp, 'ghost.md')
    write_text(ghost, "# ghost")
    msg_ghost = GhostMsg(ghost)
    with patch_cfg(DOCUMENT_MAX_FILE_MB=-1):  # 关掉上限，专测 stat 失败分支
        real_stat = os.stat
        try:
            os.stat = lambda p, *a, **k: (_ for _ in ()).throw(OSError("模拟 stat 失败"))
            out = D.handle_file_message(msg_ghost, 'userX')
        finally:
            os.stat = real_stat
        check("stat 失败时 fail-closed", '无法确认文件大小' in str(out), str(out)[:120])

    # 没有 filename 属性时不应崩（先清缓存，避免命中前面的 msg.md）
    D.clear_cache()
    src2 = write_text(os.path.join(tmp, 'msg2.md'), "# 来自微信的文件\n关键内容XYZ")

    class NoNameMsg:
        def download(self):
            return src2
    out = D.handle_file_message(NoNameMsg(), 'userX')
    check("缺少 filename 属性不崩", out is not None and '关键内容XYZ' in str(out),
          f"out={str(out)[:300]!r} exists={os.path.exists(src2)}")


# ---------------------------------------------------------------- 10. 摘要钩子
def test_summarizer(tmp):
    section("10. 摘要器注入")

    check("默认无摘要器", D._SUMMARIZER is None)
    D.register_summarizer(lambda name, content: f"摘要:{name}:{len(content)}")
    try:
        check("注册后有摘要器", D._SUMMARIZER is not None)
        prompt = D.build_summary_prompt('a.py', 'print(1)')
        check("摘要提示词含文件名", 'a.py' in prompt)
        check("摘要提示词含内容", 'print(1)' in prompt)
        out = D.summarize_with_assistant('a.py', 'print(1)')
        check("摘要器可调用", out == '摘要:a.py:8', out)
    finally:
        D.register_summarizer(None)
    check("摘要器已清除", D._SUMMARIZER is None)

    # 抛异常的摘要器不应影响主流程
    def boom(name, content):
        raise RuntimeError("boom")
    D.register_summarizer(boom)
    try:
        check("摘要器异常时返回 None", D.summarize_with_assistant('x', 'y') is None)
    finally:
        D.register_summarizer(None)


def main():
    print("文档阅读模块离线测试")
    print(f"Python: {sys.version.split()[0]}")
    # 注意：不使用 tempfile.mkdtemp —— 某些受限环境会禁止随机命名临时目录。
    # 默认在工作区内的 _doctest_tmp 下测试，可用环境变量 DOC_TEST_DIR 覆盖。
    tmp = os.environ.get('DOC_TEST_DIR') or os.path.join(_ROOT, '_doctest_tmp')
    os.makedirs(tmp, exist_ok=True)
    print(f"临时目录: {tmp}")
    # 统一把文档缓存重定向到临时目录：避免污染项目 Memory_Temp，
    # 也避免读到上一次运行残留的缓存（否则用例结果会依赖运行历史）
    D.set_cache_dir_override(os.path.join(tmp, 'doc_cache'))
    try:
        removed = D.clear_cache()
        if removed:
            print(f"已清理临时缓存目录中的残留 {removed} 条")
        print(f"缓存目录: {D._cache_dir()}")
        test_sniff(tmp)
        test_blocked(tmp)
        test_encoding(tmp)
        test_binary_and_empty(tmp)
        test_broken_pdf(tmp)
        test_skeleton_and_policy(tmp)
        test_rich_formats(tmp)
        test_cache(tmp)
        test_handle_file_message(tmp)
        test_summarizer(tmp)
    except Exception:
        print("\n[ERROR] 测试过程中出现未捕获异常：")
        traceback.print_exc()
        global _FAIL
        _FAIL += 1
        _FAILED_NAMES.append('未捕获异常')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n" + "=" * 60)
    print(f"通过 {_PASS} 项，失败 {_FAIL} 项")
    if _FAILED_NAMES:
        print("失败项：" + ", ".join(_FAILED_NAMES))
    print("=" * 60)
    return 1 if _FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
