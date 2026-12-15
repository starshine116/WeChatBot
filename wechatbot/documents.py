# -*- coding: utf-8 -*-
"""
文档阅读功能（新功能模块）

职责：
    1. 从微信文件消息下载文件（msg.type == 'file'）
    2. 嗅探真实类型（扩展名 + magic bytes 双校验，防改名的可执行文件/压缩包）
    3. 按类型抽取文本（md/txt/代码直接解码；pdf/docx/xlsx/pptx 用解析库）
    4. 长度策略（全文注入 / 骨架视图 / 可选辅助模型摘要）
    5. 按「用户 + 文件哈希」缓存抽取结果，后续追问无需重发文件
    6. 安全边界（体积上限、解析超时、路径越界防护、解压炸弹防护）

设计约束（与 wechatbot/__init__.py 一致）：
    - 不在 import 期产生副作用
    - 不直接 from config import ...，通过 _cfg() 动态读取，WebUI 改完即生效
    - 不反向 import bot.py；需要主模型/辅助模型时由 bot.py 通过 register_summarizer() 注入

失败策略：任何异常都只返回一段可读的降级说明文本，绝不抛出到消息主循环，
保证「解析不了的文件最多是没读懂，不会把机器人搞挂」。
"""

import hashlib
import json
import os
import re
import shutil
import struct
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from .fileio import read_text_auto_encoding, write_text_utf8

import logging

logger = logging.getLogger(__name__)

# python-docx 为可选依赖：这里做成模块级可选导入，
# 避免「导入失败 → 名字未定义 → 段落被误判为表格」这类隐蔽错误。
try:  # pragma: no cover - 取决于环境是否安装
    from docx.table import Table as _DocxTable
    from docx.text.paragraph import Paragraph as _DocxParagraph
except Exception:  # pragma: no cover
    _DocxTable = None
    _DocxParagraph = None

# ============================================================================
# 配置读取（动态，不缓存旧值）
# ============================================================================

_CONFIG_MODULE = None
_CONFIG_LOCK = threading.Lock()

# 默认值：即使 config.py 里没有这些键（例如用户用了旧配置），也能正常工作
_DEFAULTS: Dict[str, Any] = {
    "ENABLE_DOCUMENT_READING": True,
    "DOCUMENT_MAX_FILE_MB": 20,
    "DOCUMENT_INLINE_MAX_CHARS": 12000,
    "DOCUMENT_USE_ASSISTANT_SUMMARY": True,
    "DOCUMENT_ALLOWED_EXTS": [],
    "DOCUMENT_CLEANUP_AFTER_PARSE": False,
    "DOCUMENT_PARSE_TIMEOUT": 30,
    "DOCUMENT_OUTLINE_MAX_LINES": 60,
    "DOCUMENT_HEAD_CHARS": 4000,
    "DOCUMENT_SAMPLE_LINES": 40,
    "DOCUMENT_CACHE_MAX_FILES": 200,
}

# ── 文件下载超时（三层，全部可由环境变量覆盖）──────────────────────────────
#
# 背景：微信里状态为「未下载」的文件，需要先「点一下」触发微信自身下载。
# wxautox 的 FileMessage.download() 已经内建了这一步（它内部会右键打开文件菜单、
# 选择保存，见库里的 open_file_menu / 保存图片/视频），并且它自己支持
#   download(dir_path=..., force_click=..., timeout=...)
# 所以「自动化下载」是可行的，关键是参数要传对、超时要让它自己控。
#
# 1) 交给库的原生超时（秒）：单次 download 调用最多等多久。
_DOWNLOAD_TIMEOUT_SECONDS = float(os.environ.get("DOCUMENT_DOWNLOAD_TIMEOUT", "30"))

# 2) 线程级硬上限 = 原生超时 + 这个余量。库万一不遵守自己的 timeout 时兜底。
_DOWNLOAD_HARD_TIMEOUT_EXTRA = float(os.environ.get("DOCUMENT_DOWNLOAD_HARD_EXTRA", "10"))

# 3) 单条文件消息的总预算（秒）：所有签名 × 所有重试加起来不得越过它，
#    避免一个卡住的文件长时间占住消息处理线程。
_DOWNLOAD_TOTAL_BUDGET_SECONDS = float(
    os.environ.get("DOCUMENT_DOWNLOAD_TOTAL_BUDGET", "90"))

# 允许的文本/代码扩展名（可直接解码读取）
TEXT_EXTENSIONS = {
    # Markdown / 纯文本
    '.md', '.markdown', '.mdx', '.txt', '.text', '.rst', '.log', '.csv', '.tsv',
    '.ini', '.cfg', '.conf', '.toml', '.env', '.properties', '.gitignore',
    # 代码
    '.py', '.pyw', '.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx', '.vue', '.svelte',
    '.java', '.kt', '.kts', '.scala', '.groovy', '.go', '.rs', '.rb', '.php',
    '.c', '.h', '.cc', '.cpp', '.cxx', '.hpp', '.hh', '.cs', '.m', '.mm', '.swift',
    '.lua', '.pl', '.pm', '.r', '.jl', '.dart', '.sql', '.sh', '.bash', '.zsh',
    '.ps1', '.psm1', '.bat', '.cmd', '.asm', '.s', '.v', '.vhd', '.vb', '.pas',
    # 标记 / 数据 / 配置
    '.json', '.json5', '.jsonl', '.yaml', '.yml', '.xml', '.html', '.htm', '.css',
    '.scss', '.sass', '.less', '.svg', '.tex', '.bib', '.ipynb', '.graphql', '.proto',
    '.diff', '.patch', '.lock', '.editorconfig', '.dockerfile',
}

# 可以用专用解析库处理的富文本 / 办公文档
RICH_EXTENSIONS = {'.pdf', '.docx', '.xlsx', '.pptx'}

# 明确拒绝的压缩/可执行类型（避免把整个包丢给模型，也避免解压炸弹）
BLOCKED_EXTENSIONS = {
    '.exe', '.dll', '.sys', '.msi', '.com', '.scr', '.cpl', '.jar', '.apk',
    '.zip', '.rar', '.7z', '.tar', '.gz', '.bz2', '.xz', '.iso', '.img',
    '.bin', '.dat', '.db', '.sqlite', '.pdb', '.so', '.dylib', '.class',
    '.mp3', '.mp4', '.avi', '.mkv', '.wav', '.flac', '.mov', '.wmv',
}

# 解析线程池：统一为 daemon 线程，避免某个解析库卡死拖住整个进程退出
_PARSE_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="doc-parse")

# 可选：由 bot.py 注入的摘要函数（用于超长文档压缩）
_SUMMARIZER: Optional[Callable[[str, str], Optional[str]]] = None

# 可选：由 bot.py 注入的图片识别函数（复用已有识图能力）
_IMAGE_RECOGNIZER: Optional[Callable[[str], Optional[str]]] = None


def _cfg(key: str, default: Any = None) -> Any:
    """
    动态读取配置项。

    优先读 config.py（模块级属性，支持 WebUI 改完不重启生效），
    读不到时退回内置默认值。任何异常都不上抛。
    """
    global _CONFIG_MODULE
    fallback = _DEFAULTS.get(key, default)
    try:
        if _CONFIG_MODULE is None:
            with _CONFIG_LOCK:
                if _CONFIG_MODULE is None:
                    import config as _config_module  # 延迟导入，避免测试环境强依赖
                    _CONFIG_MODULE = _config_module
        value = getattr(_CONFIG_MODULE, key, None)
        if value is None:
            return fallback if default is None else default
        return value
    except Exception:
        return fallback if default is None else default


def register_summarizer(func: Optional[Callable[[str, str], Optional[str]]]) -> None:
    """
    注册「文档摘要器」，由 bot.py 注入（通常是辅助模型）。

    func(filename: str, content: str) -> Optional[str]
        成功返回摘要文本，失败返回 None（届时自动退回骨架视图）
    """
    global _SUMMARIZER
    _SUMMARIZER = func
    logger.info(f"文档摘要器已{'注册' if func else '清除'}。")


def register_image_recognizer(func: Optional[Callable[[str], Optional[str]]]) -> None:
    """
    注册图片识别器，由 bot.py 注入（复用 recognize_image_with_moonshot）。

    func(image_path: str) -> Optional[str]
    """
    global _IMAGE_RECOGNIZER
    _IMAGE_RECOGNIZER = func
    logger.info(f"文档模块图片识别器已{'注册' if func else '清除'}。")


# ============================================================================
# 数据结构
# ============================================================================

@dataclass
class DocumentResult:
    """一次文档处理的结果。"""
    ok: bool
    filename: str = ""
    ext: str = ""
    kind: str = "unknown"          # text / pdf / docx / xlsx / pptx / image / unsupported
    content: str = ""              # 抽取到的原始文本
    meta: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    from_cache: bool = False
    elapsed: float = 0.0

    @property
    def char_count(self) -> int:
        return len(self.content or "")


# ============================================================================
# 类型嗅探
# ============================================================================

def sniff_kind(path: str, filename: Optional[str] = None) -> str:
    """
    判定文件真实类型。扩展名只是线索，magic bytes 才是证据。

    Returns:
        'text' | 'pdf' | 'docx' | 'xlsx' | 'pptx' | 'doc' | 'image' |
        'blocked' | 'unsupported'
    """
    name = (filename or os.path.basename(path) or "").lower()
    ext = os.path.splitext(name)[1]

    head = b""
    try:
        with open(path, 'rb') as f:
            head = f.read(8)
    except Exception as e:
        logger.warning(f"读取文件头失败: {path}: {e}")

    # --- magic bytes 优先 ---
    if head.startswith(b'%PDF-'):
        return 'pdf'
    if head.startswith(b'PK\x03\x04') or head.startswith(b'PK\x05\x06'):
        # OOXML 家族，需要看包内结构
        ooxml = _detect_ooxml(path)
        if ooxml:
            return ooxml
        return 'blocked'  # 未知 zip（可能是压缩包）：不解析
    if head.startswith(b'\xd0\xcf\x11\xe0'):
        # OLE2 复合文档：.doc / .xls / .ppt 老格式
        return 'doc'
    if _looks_like_image(head):
        return 'image'
    if head.startswith(b'MZ') or head.startswith(b'\x7fELF'):
        return 'blocked'
    if head.startswith(b'Rar!\x1a\x07') or head.startswith(b'7z\xbc\xaf\x27\x1c'):
        return 'blocked'

    # --- 回退到扩展名 ---
    if ext in TEXT_EXTENSIONS:
        return 'text'
    if ext in RICH_EXTENSIONS:
        # 扩展名声称是富文本但 magic bytes 不匹配 → 按文本赌一把，若含大量 NUL 由上层判为 unsupported
        return 'text'
    if ext in BLOCKED_EXTENSIONS:
        return 'blocked'
    if ext in ('.doc', '.xls', '.ppt'):
        return 'doc'
    if ext in ('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.tif', '.tiff'):
        return 'image'
    return 'unsupported'


def _detect_ooxml(path: str) -> Optional[str]:
    """通过 zip 包内结构判断 OOXML 子类型（docx/xlsx/pptx）。"""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
        if 'word/document.xml' in names:
            return 'docx'
        if 'xl/workbook.xml' in names:
            return 'xlsx'
        if any(n.startswith('ppt/slides/slide') for n in names):
            return 'pptx'
    except Exception as e:
        logger.warning(f"检测 OOXML 结构失败: {path}: {e}")
    return None


def _looks_like_image(head: bytes) -> bool:
    return (
        head.startswith(b'\xff\xd8\xff')            # jpeg
        or head.startswith(b'\x89PNG\r\n\x1a\n')     # png
        or head.startswith(b'GIF87a') or head.startswith(b'GIF89a')  # gif
        or head.startswith(b'BM')                    # bmp
        or head.startswith(b'RIFF') and head[8:12] == b'WEBP'
    )


# ============================================================================
# 各类型文本抽取
# ============================================================================

def _clean_text(text: str) -> str:
    """统一换行、去掉 NUL，保留原始缩进与中文。"""
    if not text:
        return ""
    text = text.replace('\x00', '')
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    return text


def _is_probably_binary(path: str, sample_size: int = 4096) -> bool:
    """简单二进制判定：控制字符（除 \t\n\r）占比过高即视为二进制。"""
    try:
        with open(path, 'rb') as f:
            chunk = f.read(sample_size)
    except Exception:
        return True
    if not chunk:
        return False
    if b'\x00' in chunk:
        return True
    control = sum(1 for b in chunk if b < 32 and b not in (9, 10, 13))
    return control / len(chunk) > 0.10


def _extract_text_file(path: str, max_chars: int) -> Tuple[str, Dict[str, Any], List[str]]:
    meta: Dict[str, Any] = {}
    warnings: List[str] = []
    if _is_probably_binary(path):
        return "", meta, ["文件看起来是二进制内容，无法作为文本读取"]

    content, encoding = read_text_auto_encoding(path, max_chars=max_chars)
    meta['encoding'] = encoding
    if encoding == 'unknown':
        return "", meta, ["多种编码（utf-8/gbk/gb2312 等）均无法解码该文件"]

    meta['lines'] = content.count('\n') + 1
    return content, meta, warnings


def _extract_pdf(path: str, max_chars: int) -> Tuple[str, Dict[str, Any], List[str]]:
    meta: Dict[str, Any] = {}
    warnings: List[str] = []
    try:
        from pypdf import PdfReader
    except ImportError:
        return "", meta, ["未安装 pypdf，无法解析 PDF（pip install pypdf）"]

    try:
        reader = PdfReader(path)
        if getattr(reader, 'is_encrypted', False):
            try:
                reader.decrypt("")  # 尝试空密码
                warnings.append("PDF 已加密，用空密码尝试解密")
            except Exception:
                return "", meta, ["PDF 已加密且无法解密"]
        pages = len(reader.pages)
        meta['pages'] = pages
        chunks: List[str] = []
        total = 0
        for idx, page in enumerate(reader.pages):
            try:
                page_text = page.extract_text() or ""
            except Exception as e:
                warnings.append(f"第 {idx + 1} 页解析失败: {e}")
                continue
            page_text = page_text.strip()
            if page_text:
                chunks.append(f"【第 {idx + 1} 页】\n{page_text}")
                total += len(page_text)
            if total >= max_chars:
                warnings.append(f"内容过长，仅读取前 {idx + 1}/{pages} 页")
                break
        if not chunks:
            warnings.append("未抽取到文本（可能是扫描版 PDF，需要 OCR）")
        return _clean_text("\n\n".join(chunks)), meta, warnings
    except Exception as e:
        return "", meta, [f"PDF 解析失败: {e}"]


def _extract_docx(path: str, max_chars: int) -> Tuple[str, Dict[str, Any], List[str]]:
    meta: Dict[str, Any] = {}
    warnings: List[str] = []
    try:
        import docx  # python-docx
    except ImportError:
        return "", meta, ["未安装 python-docx，无法解析 Word（pip install python-docx）"]

    try:
        doc = docx.Document(path)
        parts: List[str] = []
        total = 0

        # 正文段落 + 表格（尽量保持原始顺序）
        paragraph_count = 0
        table_count = 0
        for block in _iter_docx_blocks(doc):
            if _is_docx_table(block):
                table_count += 1
                rows: List[str] = []
                for row in block.rows:
                    cells = [c.text.strip().replace('\n', ' ') for c in row.cells]
                    if any(cells):
                        rows.append(" | ".join(cells))
                if rows:
                    table_text = "[表格]\n" + "\n".join(rows)
                    parts.append(table_text)
                    total += len(table_text)
            else:
                text = getattr(block, 'text', block)
                if isinstance(text, str) and text.strip():
                    paragraph_count += 1
                    parts.append(text.strip())
                    total += len(text)
            if total >= max_chars:
                warnings.append("内容过长，已截断")
                break

        meta['paragraphs'] = paragraph_count
        meta['tables'] = table_count
        return _clean_text("\n\n".join(parts)), meta, warnings
    except Exception as e:
        return "", meta, [f"Word 解析失败: {e}"]


def _is_docx_table(block) -> bool:
    """判定 block 是否为 python-docx 表格对象。"""
    if block is None:
        return False
    if _DocxTable is not None:
        try:
            return isinstance(block, _DocxTable)
        except Exception:
            pass
    # 兜底：具备 rows 属性且首行具备 cells 更可能是表格
    return hasattr(block, 'rows') and not hasattr(block, 'text')


def _iter_docx_blocks(doc) -> List[Any]:
    """
    按文档顺序遍历段落与表格。

    python-docx 没有直接提供有序遍历，这里用 body 的 XML 元素顺序还原；
    任何异常都退回「先段落后表格」的简单模式，保证解析不失败。
    """
    try:
        if _DocxTable is None or _DocxParagraph is None:
            raise RuntimeError("python-docx 段落/表格类型不可用")

        blocks: List[Any] = []
        body = doc.element.body
        for child in body.iterchildren():
            tag = str(getattr(child, 'tag', ''))
            if tag.endswith('}p'):
                blocks.append(_DocxParagraph(child, doc))
            elif tag.endswith('}tbl'):
                blocks.append(_DocxTable(child, doc))
        if blocks:
            return blocks
        raise RuntimeError("body 遍历结果为空")
    except Exception as e:
        logger.debug(f"Word 有序遍历不可用，退回简单模式: {e}")
        return list(doc.paragraphs) + list(doc.tables)


def _extract_xlsx(path: str, max_chars: int) -> Tuple[str, Dict[str, Any], List[str]]:
    meta: Dict[str, Any] = {}
    warnings: List[str] = []
    try:
        import openpyxl
    except ImportError:
        return "", meta, ["未安装 openpyxl，无法解析 Excel（pip install openpyxl）"]

    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        parts: List[str] = []
        total = 0
        sheet_infos: List[str] = []
        for ws in wb.worksheets:
            sheet_infos.append(f"{ws.title}({ws.max_row}x{ws.max_column})")
            parts.append(f"【工作表: {ws.title}】共 {ws.max_row} 行 × {ws.max_column} 列")
            row_count = 0
            for row in ws.iter_rows(values_only=True):
                row_count += 1
                cells = ["" if v is None else str(v) for v in row]
                if not any(c.strip() for c in cells):
                    continue
                line = " | ".join(cells).rstrip(" |")
                parts.append(line)
                total += len(line)
                if row_count >= 200 or total >= max_chars:
                    parts.append(f"...（该工作表仅读取前 {row_count} 行，共 {ws.max_row} 行）")
                    warnings.append("内容过长，已截断")
                    break
            if total >= max_chars:
                break
        wb.close()
        meta['sheets'] = sheet_infos
        return _clean_text("\n".join(parts)), meta, warnings
    except Exception as e:
        return "", meta, [f"Excel 解析失败: {e}"]


def _extract_pptx(path: str, max_chars: int) -> Tuple[str, Dict[str, Any], List[str]]:
    meta: Dict[str, Any] = {}
    warnings: List[str] = []
    try:
        from pptx import Presentation
    except ImportError:
        return "", meta, ["未安装 python-pptx，无法解析 PPT（pip install python-pptx）"]

    try:
        prs = Presentation(path)
        parts: List[str] = []
        total = 0
        for idx, slide in enumerate(prs.slides):
            slide_texts: List[str] = []
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text_frame.text.strip():
                    slide_texts.append(shape.text_frame.text.strip())
                if getattr(shape, 'has_table', False) and shape.has_table:
                    for row in shape.table.rows:
                        cells = [c.text.strip().replace('\n', ' ') for c in row.cells]
                        if any(cells):
                            slide_texts.append(" | ".join(cells))
            if slide_texts:
                block = f"【第 {idx + 1} 页】\n" + "\n".join(slide_texts)
                parts.append(block)
                total += len(block)
            if total >= max_chars:
                warnings.append("内容过长，已截断")
                break
        meta['slides'] = len(prs.slides)
        return _clean_text("\n\n".join(parts)), meta, warnings
    except Exception as e:
        return "", meta, [f"PPT 解析失败: {e}"]


# ============================================================================
# 骨架视图（超长文档）
# ============================================================================

_MD_HEADING_RE = re.compile(r'^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$')
_NUM_HEADING_RE = re.compile(r'^\s*(?:第[一二三四五六七八九十百零\d]+[章节篇部分]|[0-9]+(?:\.[0-9]+){0,3}[、.．)）])\s*\S')
_CODE_DEF_RE = re.compile(r'^\s*(?:async\s+def|def|class|interface|struct|enum|func|function|impl|public|private|protected|export)\b')
_JSON_KEY_RE = re.compile(r'^\s*"[^"]{1,60}"\s*:')
_SQL_RE = re.compile(r'^\s*(?:CREATE|ALTER|INSERT|SELECT|UPDATE|DELETE)\b', re.IGNORECASE)


def build_skeleton(content: str, filename: str = "", max_lines: Optional[int] = None,
                   head_chars: Optional[int] = None, sample_lines: Optional[int] = None) -> str:
    """
    为超长文档生成「骨架视图」：开头原文 + 结构大纲 + 抽样片段。

    目标不是替代全文，而是让模型先建立整体认知，细节由用户追问时再取缓存。
    """
    max_lines = int(max_lines if max_lines is not None else _cfg('DOCUMENT_OUTLINE_MAX_LINES', 60))
    head_chars = int(head_chars if head_chars is not None else _cfg('DOCUMENT_HEAD_CHARS', 4000))
    sample_lines = int(sample_lines if sample_lines is not None else _cfg('DOCUMENT_SAMPLE_LINES', 40))

    lines = content.split('\n')
    total_lines = len(lines)

    outline: List[str] = []
    seen = set()
    for i, line in enumerate(lines):
        stripped = line.rstrip()
        if not stripped.strip():
            continue
        matched = False
        m = _MD_HEADING_RE.match(stripped)
        if m:
            outline.append(f"L{i + 1}: {stripped.strip()}")
            matched = True
        elif _CODE_DEF_RE.match(stripped) or _SQL_RE.match(stripped) or _NUM_HEADING_RE.match(stripped):
            outline.append(f"L{i + 1}: {stripped.strip()[:120]}")
            matched = True
        elif _JSON_KEY_RE.match(stripped) and len(outline) < max_lines:
            outline.append(f"L{i + 1}: {stripped.strip()[:120]}")
            matched = True
        if matched:
            if len(outline) >= max_lines:
                outline.append(f"...（结构条目超过 {max_lines} 条，已省略后续）")
                break
            seen.add(i)

    # 抽样：在未被大纲覆盖的行里均匀取点
    samples: List[str] = []
    if sample_lines > 0 and total_lines > 0:
        step = max(1, total_lines // max(1, sample_lines))
        for i in range(0, total_lines, step):
            if i in seen:
                continue
            line = lines[i].rstrip()
            if line.strip():
                samples.append(f"L{i + 1}: {line[:160]}")
            if len(samples) >= sample_lines:
                break

    head = content[:head_chars]
    parts: List[str] = []
    if filename:
        parts.append(f"（文档：{filename}｜共 {total_lines} 行 / {len(content)} 字，以下为骨架视图）")
    parts.append("=== 开头原文 ===")
    parts.append(head + ("\n…（开头已截断）" if len(content) > head_chars else ""))
    if outline:
        parts.append("=== 结构大纲 ===")
        parts.extend(outline)
    if samples:
        parts.append("=== 抽样片段 ===")
        parts.extend(samples)
    return "\n".join(parts)


# ============================================================================
# 缓存
# ============================================================================

_CACHE_DIR_OVERRIDE: Optional[str] = None


def set_cache_dir_override(path: Optional[str]) -> None:
    """
    覆盖缓存目录（测试用；生产路径不要调用）。

    存在这个钩子是因为：测试若直接复用项目 Memory_Temp/doc_cache，
    缓存会跨运行残留，导致用例结果依赖上一次运行的历史。
    """
    global _CACHE_DIR_OVERRIDE
    _CACHE_DIR_OVERRIDE = path
    logger.debug(f"文档缓存目录覆盖: {path}")


def _cache_dir() -> str:
    if _CACHE_DIR_OVERRIDE:
        return _CACHE_DIR_OVERRIDE
    base = _cfg('MEMORY_TEMP_DIR', 'Memory_Temp') or 'Memory_Temp'
    if not os.path.isabs(base):
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), base)
    return os.path.join(base, 'doc_cache')


def _index_path() -> str:
    return os.path.join(_cache_dir(), 'index.json')


def _load_index() -> Dict[str, Any]:
    path = _index_path()
    try:
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception as e:
        logger.warning(f"读取文档缓存索引失败（将重建）: {e}")
    return {}


def _save_index(index: Dict[str, Any]) -> None:
    try:
        path = _index_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(index, f, ensure_ascii=False)
        shutil.move(tmp, path)
    except Exception as e:
        logger.warning(f"保存文档缓存索引失败: {e}")


def _file_hash(path: str) -> str:
    """内容哈希（按块读取，避免大文件占内存）。"""
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def cache_key(user_id: str, path: str) -> str:
    return f"{user_id}::{_file_hash(path)}"


def _prune_cache(index: Dict[str, Any], max_files: int) -> Dict[str, Any]:
    """按写入时间淘汰旧缓存，避免无限增长。"""
    if max_files <= 0 or len(index) <= max_files:
        return index
    items = sorted(index.items(), key=lambda kv: kv[1].get('saved_at', 0))
    for key, meta in items[:len(index) - max_files]:
        try:
            text_file = meta.get('text_file')
            if text_file and os.path.exists(text_file):
                os.remove(text_file)
        except Exception as e:
            logger.warning(f"清理文档缓存文件失败: {e}")
        index.pop(key, None)
    return index


def save_to_cache(user_id: str, path: str, content: str, filename: str, kind: str,
                  meta: Optional[Dict[str, Any]] = None) -> Optional[str]:
    try:
        os.makedirs(_cache_dir(), exist_ok=True)
        key = cache_key(user_id, path)
        text_file = os.path.join(_cache_dir(), hashlib.sha1(key.encode('utf-8')).hexdigest() + '.txt')
        write_text_utf8(text_file, content)
        index = _load_index()
        index[key] = {
            'filename': filename,
            'kind': kind,
            'saved_at': time.time(),
            'saved_at_str': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'text_file': text_file,
            'chars': len(content),
            'meta': meta or {},
        }
        index = _prune_cache(index, int(_cfg('DOCUMENT_CACHE_MAX_FILES', 200)))
        _save_index(index)
        return key
    except Exception as e:
        logger.warning(f"写入文档缓存失败: {e}")
        return None


def get_cached(user_id: str, filename: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    取回该用户最近一次缓存的文档内容。

    filename 为 None 时返回该用户最近缓存的一份（用于「继续问刚才那份文档」）。
    """
    try:
        index = _load_index()
        candidates = [
            (k, v) for k, v in index.items()
            if isinstance(k, str) and k.startswith(f"{user_id}::") and v.get('text_file')
        ]
        if not candidates:
            return None
        if filename:
            # 指定了文件名 → 必须精确匹配。
            # 否则「同名但内容不同」的新文件会被当成本地缓存命中，既不校验体积也不真正解析。
            lowered = filename.lower()
            candidates = [kv for kv in candidates if str(kv[1].get('filename', '')).lower() == lowered]
            if not candidates:
                return None
        key, meta = max(candidates, key=lambda kv: kv[1].get('saved_at', 0))
        text_file = meta.get('text_file')
        if not os.path.exists(text_file):
            return None
        content, _ = read_text_auto_encoding(text_file)
        return {
            'key': key,
            'filename': meta.get('filename'),
            'kind': meta.get('kind'),
            'content': content,
            'meta': meta.get('meta') or {},
            'saved_at_str': meta.get('saved_at_str'),
        }
    except Exception as e:
        logger.warning(f"读取文档缓存失败: {e}")
        return None


def clear_cache(user_id: Optional[str] = None) -> int:
    """清空缓存（user_id 为 None 时清全部）。返回清理条数。"""
    try:
        index = _load_index()
        removed = 0
        for key in list(index.keys()):
            if user_id and not key.startswith(f"{user_id}::"):
                continue
            text_file = index[key].get('text_file')
            try:
                if text_file and os.path.exists(text_file):
                    os.remove(text_file)
            except Exception as e:
                logger.warning(f"删除缓存文件失败: {e}")
            index.pop(key, None)
            removed += 1
        _save_index(index)
        return removed
    except Exception as e:
        logger.warning(f"清空文档缓存失败: {e}")
        return 0


# ============================================================================
# 主流程
# ============================================================================

def parse_document(path: str, filename: Optional[str] = None,
                   max_chars: Optional[int] = None) -> DocumentResult:
    """
    解析单个文件为文本（不做长度策略、不做缓存）。

    这是本模块的核心入口，也是测试的主要目标。
    """
    started = time.time()
    filename = filename or os.path.basename(path) or path
    ext = os.path.splitext(filename)[1].lower()
    result = DocumentResult(ok=False, filename=filename, ext=ext)

    if not os.path.exists(path):
        result.warnings.append("文件不存在或已被清理")
        result.elapsed = time.time() - started
        return result

    if max_chars is None:
        max_chars = int(_cfg('DOCUMENT_INLINE_MAX_CHARS', 12000))

    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    result.meta['size_bytes'] = size

    kind = sniff_kind(path, filename)
    result.kind = kind

    if kind == 'blocked':
        result.warnings.append("出于安全考虑，不支持解析该类型文件（压缩包/可执行文件/音视频等）")
        result.elapsed = time.time() - started
        return result

    timeout = float(_cfg('DOCUMENT_PARSE_TIMEOUT', 30))
    extractor = {
        'text': lambda: _extract_text_file(path, max_chars),
        'pdf': lambda: _extract_pdf(path, max_chars),
        'docx': lambda: _extract_docx(path, max_chars),
        'xlsx': lambda: _extract_xlsx(path, max_chars),
        'pptx': lambda: _extract_pptx(path, max_chars),
    }.get(kind)

    if extractor is None:
        if kind == 'doc':
            result.warnings.append("旧版 Office 格式（.doc/.xls/.ppt）暂不支持解析，请另存为 .docx/.xlsx/.pptx 后重发")
        elif kind == 'image':
            result.warnings.append("这是一个图片文件，已交由图片识别流程处理")
        else:
            result.warnings.append(f"暂不支持解析该类型文件（扩展名: {ext or '无'}）")
        result.elapsed = time.time() - started
        return result

    # 带超时的解析，防止畸形文件卡死消息主循环
    future = _PARSE_EXECUTOR.submit(extractor)
    try:
        content, meta, warnings = future.result(timeout=timeout)
    except FuturesTimeoutError:
        future.cancel()
        result.warnings.append(f"解析超时（超过 {timeout:.0f} 秒），已放弃该文件")
        result.elapsed = time.time() - started
        return result
    except Exception as e:
        result.warnings.append(f"解析异常: {e}")
        result.elapsed = time.time() - started
        return result

    result.content = content or ""
    result.meta.update(meta or {})
    result.warnings.extend(warnings or [])
    result.ok = bool(result.content.strip())
    if not result.ok and not result.warnings:
        result.warnings.append("未从文件中抽取到任何文本内容")
    result.elapsed = time.time() - started
    return result


def render_for_ai(result: DocumentResult, filename: Optional[str] = None) -> str:
    """
    把解析结果渲染成注入对话的内容块（含长度策略）。

    返回的字符串会被 bot.py 直接放进 processed_content，因此必须自带上下文说明，
    让模型知道「这是用户发来的文件，不是用户本人说的话」。
    """
    name = filename or result.filename or "未命名文件"
    size_kb = result.meta.get('size_bytes', 0) / 1024.0
    header_bits = [f"文件名: {name}", f"类型: {result.kind}", f"大小: {size_kb:.1f} KB"]
    if result.kind == 'pdf' and result.meta.get('pages'):
        header_bits.append(f"页数: {result.meta['pages']}")
    if result.kind == 'docx':
        header_bits.append(f"段落: {result.meta.get('paragraphs', '?')}，表格: {result.meta.get('tables', '?')}")
    if result.kind == 'xlsx' and result.meta.get('sheets'):
        header_bits.append("工作表: " + ", ".join(result.meta['sheets']))
    if result.from_cache:
        header_bits.append("来源: 本地缓存")

    header = "【用户发来的文档】" + "｜".join(str(b) for b in header_bits)

    if not result.ok:
        reason = "；".join(result.warnings) if result.warnings else "无法解析"
        return (
            f"{header}\n"
            f"（我打不开这个文件：{reason}。请告诉用户你收到了文件但暂时读不了，"
            f"并建议换一种格式，例如 txt / md / pdf / docx。）"
        )

    inline_max = int(_cfg('DOCUMENT_INLINE_MAX_CHARS', 12000))
    content = result.content
    body: str
    if len(content) <= inline_max:
        body = f"=== 文档全文（{len(content)} 字）===\n{content}"
    else:
        skeleton = build_skeleton(content, name)
        summary = None
        if bool(_cfg('DOCUMENT_USE_ASSISTANT_SUMMARY', True)) and _SUMMARIZER is not None:
            try:
                summary = _SUMMARIZER(name, content[:60000])
                if summary and summary.strip():
                    summary = summary.strip()
                    logger.info(f"文档 {name} 已生成摘要（{len(summary)} 字）")
            except Exception as e:
                logger.warning(f"文档摘要生成失败，退回骨架视图: {e}")
        if summary:
            body = (
                f"=== 文档摘要（原文 {len(content)} 字，已压缩）===\n{summary}\n\n"
                f"=== 文档骨架视图（供你了解结构，细节请向用户追问）===\n{skeleton}"
            )
        else:
            body = f"=== 文档骨架视图（原文 {len(content)} 字，过长未全文注入）===\n{skeleton}"

    warnings_text = ""
    if result.warnings:
        warnings_text = "\n（解析提示：" + "；".join(result.warnings) + "）"

    return (
        f"{header}\n"
        f"以下是该文档的内容，请阅读理解后结合你的角色设定自然回应用户：\n"
        f"{body}{warnings_text}"
    )


def process_file(path: str, user_id: str, filename: Optional[str] = None,
                 use_cache: bool = True, save_cache: bool = True) -> str:
    """
    文档处理的完整流程：查缓存 → 解析 → 渲染 → 写缓存。

    Args:
        path: 下载到本地的文件路径
        user_id: 用户标识（用于缓存隔离）
        filename: 原始文件名（微信消息里的名字）
        use_cache: 命中缓存是否直接复用
        save_cache: 是否写入缓存

    Returns:
        str: 可直接注入 processed_content 的文本（任何情况下都不抛异常）
    """
    filename = filename or os.path.basename(path)

    if use_cache:
        cached = get_cached(user_id, filename)
        if cached and cached.get('content'):
            result = DocumentResult(
                ok=True,
                filename=filename,
                ext=os.path.splitext(filename)[1].lower(),
                kind=cached.get('kind') or 'text',
                content=cached['content'],
                meta=cached.get('meta') or {},
                from_cache=True,
            )
            logger.info(f"文档 {filename} 命中缓存（{result.char_count} 字），用户: {user_id}")
            return render_for_ai(result, filename)

    result = parse_document(path, filename)
    logger.info(
        f"文档解析完成: {filename} kind={result.kind} ok={result.ok} "
        f"chars={result.char_count} 耗时={result.elapsed:.2f}s 警告={result.warnings}"
    )
    if save_cache and result.ok:
        save_to_cache(user_id, path, result.content, result.filename, result.kind, result.meta)
    return render_for_ai(result, filename)


# wxautox 默认下载目录只探测一次：未授权时该 import 会 sys.exit()，
# 每次下载都重试既慢又会反复打印「未授权设备」提示。
_WX_SAVE_PATH_RESOLVED = False
_WX_SAVE_PATH_VALUE = None


def _wx_default_save_path():
    """
    返回 wxautox 的 WxParam.DEFAULT_SAVE_PATH；取不到返回 None（只探测一次）。

    必须连同 SystemExit 一起捕获：wxautox 未授权时会在 import 期直接 sys.exit(1)，
    而 SystemExit 不是 Exception 的子类 —— 只写 except Exception 会让整个
    消息处理线程（或测试进程）当场退出，而不是退回候选目录兜底。
    """
    global _WX_SAVE_PATH_RESOLVED, _WX_SAVE_PATH_VALUE
    if _WX_SAVE_PATH_RESOLVED:
        return _WX_SAVE_PATH_VALUE
    try:
        try:
            from wxautox4_wechatbot.param import WxParam
        except ImportError:
            from wxautox4.param import WxParam
        value = getattr(WxParam, "DEFAULT_SAVE_PATH", None)
        _WX_SAVE_PATH_VALUE = str(value) if value else None
    except (Exception, SystemExit):
        _WX_SAVE_PATH_VALUE = None
    _WX_SAVE_PATH_RESOLVED = True
    return _WX_SAVE_PATH_VALUE


def _call_with_timeout(func, limit, *args, **kwargs):
    """
    在守护线程里执行 func，超过 limit 秒就放弃返回。

    为什么需要它：微信里状态为「未下载」的文件，msg.download() 需要先点击消息
    触发微信自身下载，这一步可能长时间阻塞，会卡住整个消息处理线程，
    表现为「机器人反应很慢、不回复」。它是第二道保险 ——
    第一道是传给 download() 的原生 timeout 参数。

    注意：第二个参数名必须**不能**叫 timeout，否则调用方转发
    `download(**{"timeout": ...})` 时会与它撞名
    （TypeError: got multiple values for argument 'timeout'）。

    Returns:
        (ok: bool, 返回值或None, 说明)
        ok=False 时说明超时或异常原因。
    """
    result = {}
    done = threading.Event()

    def runner():
        try:
            result["value"] = func(*args, **kwargs)
        except Exception as e:  # noqa: BLE001 - 需要把异常带回去给调用方判断
            result["error"] = e
        finally:
            done.set()

    t = threading.Thread(target=runner, daemon=True, name="doc-download")
    t.start()
    if not done.wait(limit):
        return False, None, f"下载超时（超过 {limit:.1f} 秒未返回，文件可能处于未下载状态）"
    if "error" in result:
        e = result["error"]
        return False, None, f"下载异常 {type(e).__name__}: {e}"
    return True, result.get("value"), "ok"


def _try_download_call(msg, kwargs, hard_timeout=None):
    """
    尝试一次 download 调用（带线程级硬超时兜底）。

    Args:
        kwargs: 传给 msg.download(**kwargs) 的参数（dir_path / force_click / timeout / save_path）
        hard_timeout: 线程级硬上限（秒）；None 时用 原生超时 + 余量

    Returns:
        (路径或None, 说明, 是否超时)
        第三个元素仅用于记录/诊断：调用方**不应**因为单次超时就放弃 ——
        未下载的文件本来就容易超时，而真正能救回它的 force_click 往往排在后面。
    """
    if hard_timeout is None:
        hard_timeout = _DOWNLOAD_TIMEOUT_SECONDS + _DOWNLOAD_HARD_TIMEOUT_EXTRA
    if kwargs:
        ok, ret, why = _call_with_timeout(msg.download, hard_timeout, **kwargs)
    else:
        ok, ret, why = _call_with_timeout(msg.download, hard_timeout)
    if not ok:
        timed_out = "超时" in why
        return None, f"{why} {kwargs}", timed_out

    if ret is None:
        return None, f"返回 None {kwargs}", False

    # 关键：wxauto 失败时返回 WxResponse（dict 子类），必须先排除
    if isinstance(ret, dict):
        status = ret.get("status")
        message = ret.get("message")
        return None, f"返回 WxResponse(status={status!r}, message={message!r}) {kwargs}", False

    # 正常情况返回 Path
    # 注意：本函数对外契约是「恒返回 3 元组 (路径, 说明, 是否超时)」。
    # 下面三处曾漏掉第三个元素，导致**下载成功时**调用方
    # `got, why, was_timeout = _try_download_call(...)` 抛
    # ValueError: not enough values to unpack —— 于是文件永远走不到解析，
    # 表现为「发文件没有任何反应/只回复一句处理失败」。
    try:
        candidate = str(ret)
    except Exception:
        return None, f"返回无法转字符串: {type(ret).__name__} {kwargs}", False
    if not candidate:
        return None, f"返回空 {kwargs}", False
    return candidate, f"返回 {candidate!r} {kwargs}", False


def _download_file_message(msg, filename, download_dir=None, retries=3):
    """
    健壮的文件下载：返回本地真实路径，失败返回 None。

    相比原实现的改进：
      - 识别 WxResponse（dict）：wxautox 下载失败时返回它而不抛异常
      - 目录不存在时先创建（wxautox 默认存到 <cwd>/wxautox文件下载）
      - 相对路径会在候选目录中逐个解析
      - 依次尝试 dir_path / save_path / 无参 / force_click 多种签名
      - 3 次重试之间等待更久（微信文件下载比图片慢）
    """
    # 1) 尽量用 wxautox 的默认保存目录，并确保它存在
    candidate_dirs = []
    if download_dir:
        candidate_dirs.append(str(download_dir))
    default_save = _wx_default_save_path()
    if default_save:
        candidate_dirs.append(default_save)
    # 同时把「当前工作目录」和「项目根目录」都作为候选：
    # 从计划任务/服务启动时 cwd 未必是项目根，微信实际落盘的位置可能是后者。
    _project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for _d in (os.path.join(os.getcwd(), "wxautox文件下载"),
               os.path.join(_project_root, "wxautox文件下载")):
        if _d not in candidate_dirs:
            candidate_dirs.append(_d)

    for d in candidate_dirs:
        try:
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
                logger.info(f"已创建文件下载目录: {d}")
        except Exception as e:
            logger.debug(f"创建下载目录失败（忽略）: {d}: {e}")

    primary_dir = candidate_dirs[0] if candidate_dirs else None

    # ── 调用签名与顺序（关键）────────────────────────────────────────────
    # FileMessage.download 的原生参数是 dir_path / force_click / timeout。
    # 其中 force_click 才是「程序替你点一下、触发微信下载」的开关 ——
    # 服务器上收到的文件多半还是「未下载」状态，只有它能救回来。
    # 因此 force_click 必须排在最前，绝不能排在后面被超时提前掐掉。
    native_timeout = max(1, int(_DOWNLOAD_TIMEOUT_SECONDS))
    hard_timeout = _DOWNLOAD_TIMEOUT_SECONDS + _DOWNLOAD_HARD_TIMEOUT_EXTRA
    deadline = time.time() + _DOWNLOAD_TOTAL_BUDGET_SECONDS

    def _build_attempts():
        # 顺序理由：force_click 排最前（服务器场景必需）。带 timeout 的变体在前，
        # 不带 timeout 的变体在后（覆盖不认识 timeout 参数的版本）。
        # 总签名数刻意控制在 6 个以内，保证「重试次数 × 签名数」仍有界。
        seq = []
        if primary_dir:
            seq.append({"dir_path": primary_dir, "force_click": True, "timeout": native_timeout})
            seq.append({"dir_path": primary_dir, "force_click": True})
        seq.append({"force_click": True, "timeout": native_timeout})
        seq.append({"force_click": True})
        if primary_dir:
            # 不点击的快速路径：文件其实已经下载好时最快命中
            seq.append({"dir_path": primary_dir})
        seq.append({})
        return seq

    for attempt in range(max(1, int(retries))):
        if time.time() > deadline:
            logger.warning(
                f"文件下载已达总时限 {_DOWNLOAD_TOTAL_BUDGET_SECONDS:.0f} 秒，停止重试: {filename}"
            )
            break

        not_found = []
        resolved = None
        saw_timeout = False

        for kwargs in _build_attempts():
            if time.time() > deadline:
                logger.warning(
                    f"文件下载已达总时限 {_DOWNLOAD_TOTAL_BUDGET_SECONDS:.0f} 秒，停止尝试: {filename}"
                )
                break

            got, why, was_timeout = _try_download_call(msg, kwargs, hard_timeout)
            if was_timeout:
                saw_timeout = True
            if not got:
                not_found.append(why)
                # 注意：这里**不能**因为超时就放弃 ——
                # 未下载的文件本来就会让第一条签名超时，而救它的 force_click
                # 可能还在后面。只有总预算用尽才停（本轮循环顶部判断）。
                continue

            # 绝对路径且存在 → 直接用
            if os.path.isabs(got) and os.path.isfile(got):
                resolved = got
                break

            # 相对路径或不存在 → 在候选目录里找同名文件
            base = os.path.basename(got)
            looked = []
            for d in candidate_dirs:
                if not d:
                    continue
                cand = os.path.join(d, base)
                looked.append(cand)
                if os.path.isfile(cand):
                    resolved = cand
                    break
            if resolved:
                break

            # 处理过程中微信可能把文件落到默认目录
            time.sleep(0.8)
            if os.path.isabs(got) and os.path.isfile(got):
                resolved = got
                break
            not_found.append(f"{why}；已查 {looked}")

        if resolved:
            logger.info(f"文件下载成功 (第{attempt + 1}次尝试): {resolved}")
            return resolved

        logger.warning(f"文件下载未成功 (第{attempt + 1}/{retries}次): " + " | ".join(not_found[:6]))
        if saw_timeout:
            logger.warning(
                f"其中有调用超时（文件可能处于「未下载」状态，或微信窗口不可见/被锁定）: {filename}"
            )
        if time.time() > deadline:
            break
        if attempt < retries - 1:
            time.sleep(2.5)

    # 兜底：默认目录里最近 2 分钟内出现、且**文件名匹配**的文件。
    #
    # 收紧原因：宽松的「取最近一个文件」会抓错对象 —— 若目录里恰好有别的
    # 刚下载的文件，就会把不相干的文件当成用户发来的文档解析，比直接失败更糟。
    # 因此这里要求文件名匹配（完整名 或 去掉扩展名的主体一致），否则宁可返回 None。
    try:
        target_base = (filename or "").strip()
        target_stem = os.path.splitext(target_base)[0]
        best = None
        best_mtime = 0.0
        now = time.time()
        for d in candidate_dirs:
            if not d or not os.path.isdir(d):
                continue
            for name in os.listdir(d):
                full = os.path.join(d, name)
                if not os.path.isfile(full):
                    continue
                mtime = os.path.getmtime(full)
                if now - mtime > 120:
                    continue
                # 必须文件名匹配才考虑（避免误抓无关文件）
                stem = os.path.splitext(name)[0]
                matched = (
                    (target_base and name == target_base)
                    or (target_stem and stem == target_stem)
                    or (target_base and target_base in name)
                )
                if not matched:
                    continue
                if mtime > best_mtime:
                    best, best_mtime = full, mtime
        if best:
            logger.warning(f"下载接口未返回有效路径，但按文件名匹配兜底选中: {best}")
            return best
        logger.info("下载接口未返回有效路径，且目录中没有文件名匹配的近期文件，已放弃兜底")
    except Exception as e:
        logger.debug(f"兜底查找失败: {e}")

    return None


def handle_file_message(msg, user_id: str, download_dir: Optional[str] = None,
                        download_retries: int = 3) -> Optional[str]:
    """
    微信文件消息入口，供 bot.py 的 handle_wxauto_message 调用。

    Args:
        msg: wxautox 的 FileMessage 对象（需要有 download() 方法）
        user_id: 用户标识
        download_dir: 下载目录，None 时用 wxautox 默认目录
        download_retries: 下载重试次数（对齐图片处理的 3 次重试）

    Returns:
        str | None: 渲染好的文档内容；功能关闭/下载失败时返回 None
    """
    if not bool(_cfg('ENABLE_DOCUMENT_READING', True)):
        logger.info("文档阅读功能已禁用，忽略文件消息。")
        return None

    filename = None
    for attr in ('filename', 'file_name', 'name'):
        value = getattr(msg, attr, None)
        if isinstance(value, str) and value.strip():
            filename = value.strip()
            break
    if not filename:
        content_attr = getattr(msg, 'content', None)
        if isinstance(content_attr, str) and content_attr.strip():
            filename = os.path.basename(content_attr.strip())
    filename = filename or "微信文件"

    ext = os.path.splitext(filename)[1].lower()
    if ext in BLOCKED_EXTENSIONS:
        logger.info(f"文件 {filename} 属于不支持的受保护类型，直接拒绝解析。")
        return f"【用户发来的文档】文件名: {filename}｜（该类型文件出于安全考虑不支持读取，请告知用户换用文本/PDF/Office 格式）"

    max_mb = float(_cfg('DOCUMENT_MAX_FILE_MB', 20))

    # --- 1. 先看缓存：同一文件重复发送时无需再次下载 ---
    #     （危险类型与体积上限的校验在缓存之前/下载之后各有一道，缓存不能成为绕过校验的通道）
    cached = get_cached(user_id, filename)
    if cached and cached.get('content'):
        result = DocumentResult(
            ok=True,
            filename=filename,
            ext=ext,
            kind=cached.get('kind') or 'text',
            content=cached['content'],
            meta=cached.get('meta') or {},
            from_cache=True,
        )
        logger.info(f"文件 {filename} 命中缓存（{result.char_count} 字），跳过下载。用户: {user_id}")
        return render_for_ai(result, filename)

    # 下载（重试有界：最多 download_retries 次，不会无限循环）
    path = _download_file_message(msg, filename,
                                  download_dir=download_dir,
                                  retries=download_retries)

    if not path:
        logger.error(f"文件下载失败（已尝试 {download_retries} 次）: {filename}")
        return (
            f"【用户发来的文档】文件名: {filename}｜"
            f"（文件下载失败：没能把文件保存到本地。请告知用户：微信里这个文件可能还是"
            f"「未下载」状态 —— 先在该文件消息上点一下，等它显示已下载（或点开后能正常"
            f"打开），再重新发一次；也可以直接把内容粘贴成文字发来）"
        )

    # 消息对象没给出文件名时（部分版本/场景下 filename 缺失），用下载到的真实路径补齐，
    # 否则扩展名丢失会导致本来可解析的 md/txt 被误判为「不支持的二进制文件」。
    if filename in ("微信文件", "") or not os.path.splitext(filename)[1]:
        derived = os.path.basename(path)
        if os.path.splitext(derived)[1]:
            logger.info(f"消息未提供有效文件名，改用下载路径推断: {derived}")
            filename = derived

    # 体积校验必须 fail-closed：取不到大小时按「超限」处理，
    # 否则 OSError 会让 size_mb 落到 0.0，从而静默跳过整个体积限制。
    try:
        size_mb = os.stat(path).st_size / 1024.0 / 1024.0
    except OSError as e:
        logger.error(f"无法获取文件大小，出于安全考虑拒绝解析: {filename} ({e})")
        return (
            f"【用户发来的文档】文件名: {filename}｜"
            f"（无法确认文件大小，出于安全考虑未读取，请告知用户稍后重试）"
        )

    if not (max_mb > 0) or size_mb > max_mb:
        if max_mb > 0:
            logger.warning(f"文件 {filename} 体积 {size_mb:.4f}MB 超过上限 {max_mb}MB，拒绝解析。")
            return (
                f"【用户发来的文档】文件名: {filename}｜大小: {size_mb:.4f} MB｜"
                f"（文件超过 {max_mb}MB 上限未读取，请告知用户文件太大）"
            )
        # max_mb <= 0 视为不限制
        logger.info(f"体积限制未启用（DOCUMENT_MAX_FILE_MB={max_mb}），跳过体积校验。")

    result_text = process_file(path, user_id, filename=filename, use_cache=False)

    if bool(_cfg('DOCUMENT_CLEANUP_AFTER_PARSE', False)):
        try:
            os.remove(path)
            logger.info(f"解析完成，已清理临时文件: {path}")
        except Exception as e:
            logger.warning(f"清理文档临时文件失败: {e}")

    return result_text


def build_summary_prompt(filename: str, content: str) -> str:
    """
    构造「文档摘要」提示词，bot.py 用它调用辅助模型。

    单独抽出来是为了让 bot.py 侧只需要一行调用，也便于测试。
    """
    return (
        f"请阅读下面这份文档《{filename}》，输出一份中文摘要，用于让另一个 AI 快速了解文档内容。\n"
        f"要求：\n"
        f"1. 先一句话说明这是什么文档；\n"
        f"2. 分点列出核心内容、关键结论、重要数据（保留原文中的关键数字与专有名词）；\n"
        f"3. 如果文档是代码，请说明它的用途、主要模块/函数职责、依赖与入口；\n"
        f"4. 总长度控制在 800 字以内，不要评价、不要客套、不要复述全部细节；\n"
        f"5. 直接输出摘要正文，不要添加「好的」「以下是」之类的开场白。\n\n"
        f"=== 文档内容 ===\n{content}"
    )


def summarize_with_assistant(filename: str, content: str) -> Optional[str]:
    """
    默认摘要实现：调用 bot.py 注入的摘要器；未注入则返回 None（上层退回骨架视图）。
    """
    if _SUMMARIZER is None:
        return None
    try:
        return _SUMMARIZER(filename, content)
    except Exception as e:
        logger.warning(f"调用摘要器失败: {e}")
        return None
