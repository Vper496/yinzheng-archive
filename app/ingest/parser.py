"""卷宗解析 ingest（P0-3）：docx → 契约 §1 段落级 Material。

红线与口径：
- 段落原文**不清洗不改写**（溯源对象）；表格行仅以制表符连接单元格原文；纯空白不编号
- seq 只对非空白段从 1 计数（空白段不占号）
- material_id：正式案例三段；BLIND 会话增加唯一 session_id 段；数字段**不定长不补零**（D18 裁决）
- source_file 记规范路径 data/cases/{case_id}/{文件名}（与被解析文件的实际位置解耦）
- meta 为检索加权槽位（金额/日期/问答角色），**不作为结论依据**（契约 §1）
- 正文按段落/表格的阅读顺序读取；表格每个非空行生成一个 Material，仅以制表符连接单元格原文
- 表格首个非空行独立成为表头 Material，不复制或标注到数据行；§1 没有表格结构字段，Material.text 不能表达列头与值的关联
- Word 正文、页眉页脚、文本框、脚注/尾注、内容控件及嵌套表格按区域保留；图片使用本地 OCR
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.document import Document as DocumentObject
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from ..schemas import DocType, Material

DOC_TYPE_KEYWORDS: list[tuple[str, DocType]] = [
    ("讯问笔录", "讯问笔录"),
    ("询问笔录", "询问笔录"),
    ("被害人陈述", "询问笔录"),  # A-04 口径：被害人陈述以询问笔录固定（title 保留原词）
    ("审计", "司法审计报告"),
    ("提取笔录", "提取笔录"),
    ("价格认定", "价格认定书"),
    ("合同", "合同"),
    ("协议", "合同"),
    ("发票", "发票"),
    ("流水", "银行流水"),
]

_DATE_RE = re.compile(r"\d{4}年\d{1,2}月\d{1,2}日")
_AMOUNT_RE = re.compile(r"\d+(?:\.\d+)?\s*[万亿]?元")
_MAX_DOCX_ENTRIES = 2_048
_MAX_DOCX_ENTRY_UNCOMPRESSED_BYTES = 16 * 1024 * 1024
_MAX_DOCX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
_MAX_DOCUMENT_TEXT_CHARS = 1_000_000


def _check_docx_archive(path: Path) -> None:
    """Bound decompressed input before python-docx loads its XML and related parts."""
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > _MAX_DOCX_ENTRIES:
            raise ValueError("docx_archive_entry_budget_exceeded")
        if any(entry.file_size > _MAX_DOCX_ENTRY_UNCOMPRESSED_BYTES for entry in entries):
            raise ValueError("docx_archive_part_budget_exceeded")
        if sum(entry.file_size for entry in entries) > _MAX_DOCX_UNCOMPRESSED_BYTES:
            raise ValueError("docx_archive_total_budget_exceeded")


def stable_source_key(value: str | Path) -> tuple[str, str]:
    """Filename order shared by directory ingest and API uploads for stable doc_seq IDs."""
    name = Path(value).name
    return unicodedata.normalize("NFKC", name).casefold(), name


def _iter_body_blocks(document: DocumentObject) -> Iterator[Paragraph | Table]:
    """按 Word 正文 XML 顺序产出段落和表格，忽略节属性等非正文块。"""
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, document)
        elif child.tag == qn("w:tbl"):
            yield Table(child, document)


def _table_material_texts(table: Table) -> list[str]:
    """仅用分隔符线性化单元格原文；契约没有字段承载表格行列关联。"""
    rows = [[cell.text for cell in row.cells] for row in table.rows]
    return ["\t".join(cells) for cells in rows if any(cell.strip() for cell in cells)]


def guess_doc_type(filename: str) -> DocType:
    """按文件名猜文书类型（九值兜底"其他"）。调用方显式传参优先。"""
    for keyword, doc_type in DOC_TYPE_KEYWORDS:
        if keyword in filename:
            return doc_type
    return "其他"


def _extract_meta(text: str, doc_type: str) -> dict | None:
    """检索加权槽位：日期/金额/问答角色。仅加权用，不作为结论依据。"""
    meta: dict = {}
    dates = _DATE_RE.findall(text)
    if dates:
        meta["dates"] = dates[:5]
    amounts = [a.replace(" ", "") for a in _AMOUNT_RE.findall(text)]
    if amounts:
        meta["amounts"] = amounts[:5]
    if doc_type in ("讯问笔录", "询问笔录"):
        stripped = text.lstrip()
        if stripped.startswith("问：") or stripped.startswith("问:"):
            meta["speaker"] = "问"
        elif stripped.startswith("答：") or stripped.startswith("答:"):
            meta["speaker"] = "答"
    return meta or None


def parse_docx(
    path: str | Path,
    case_id: str,
    doc_seq: int,
    doc_type: str | None = None,
    *,
    session_id: str | None = None,
) -> list[Material]:
    """单个 docx → 段落级 Material 列表（已过契约校验，非法即拒收）。"""
    path = Path(path)
    if isinstance(doc_seq, bool) or not isinstance(doc_seq, int) or doc_seq < 1:
        raise ValueError("doc_seq 必须为从 1 开始的正整数")
    if case_id == "BLIND" and (
        not session_id or not re.fullmatch(r"[A-Za-z0-9]{6,32}", session_id)
    ):
        raise ValueError("BLIND 卷宗解析必须提供 6–32 位字母数字 session_id")
    explicit_type = doc_type
    if doc_type is None:
        doc_type = guess_doc_type(path.name)
    title = path.stem
    if case_id == "BLIND":
        source_file = f"data/cases/BLIND/sessions/{session_id}/{path.name}"
    else:
        source_file = f"data/cases/{case_id}/{path.name}"
    id_prefix = f"BLIND-{session_id}-" if case_id == "BLIND" else f"{case_id}-"

    _check_docx_archive(path)
    document = Document(str(path))
    materials: list[Material] = []
    para_seq = 0
    text_chars = 0
    from .document_types import classify_materials
    from .docx_content import WordReader

    for entry in WordReader(document).entries():
        for text in [entry.text]:
            if not text.strip():
                continue  # 纯空白段或空白表格行跳过（不占 seq）
            text_chars += len(text)
            if text_chars > _MAX_DOCUMENT_TEXT_CHARS:
                raise ValueError("docx_document_text_budget_exceeded")
            para_seq += 1
            materials.append(
                Material(
                    material_id=f"{id_prefix}{doc_seq}-{para_seq}",
                    case_id=case_id,
                    doc_type=doc_type,  # type: ignore[arg-type]
                    title=title,
                    source_file=source_file,
                    page=0,  # docx 记 0（契约 §1）
                    seq=para_seq,
                    text=text,
                    meta=entry.meta | (_extract_meta(text, doc_type) or {}),
                )
            )
    return classify_materials(materials, path.name, explicit_type)


def parse_document(
    path: str | Path,
    case_id: str,
    doc_seq: int,
    doc_type: str | None = None,
    *,
    session_id: str | None = None,
) -> list[Material]:
    """上传和目录导入共用的 DOCX/PDF 入口。"""
    if Path(path).suffix.lower() == ".pdf":
        from .pdf import parse_pdf

        return parse_pdf(path, case_id, doc_seq, doc_type, session_id=session_id)
    if Path(path).suffix.lower() == ".docx":
        return parse_docx(path, case_id, doc_seq, doc_type, session_id=session_id)
    from .extra_formats import SUPPORTED_SUFFIXES, parse_extra

    if Path(path).suffix.lower() in SUPPORTED_SUFFIXES:
        return parse_extra(path, case_id, doc_seq, session_id)
    raise ValueError("暂不支持这种文件，请使用Word、PDF、扫描图片、文本或Excel文件")


def ingest_dir(dir_path: str | Path, case_id: str) -> list[Material]:
    """目录内全部 DOCX/PDF 按同一文件名序分配 doc_seq。"""
    dir_path = Path(dir_path)
    from .extra_formats import SUPPORTED_SUFFIXES

    files = sorted(
        (
            p
            for p in dir_path.iterdir()
            if p.is_file()
            and p.suffix.lower() in SUPPORTED_SUFFIXES
            and not p.name.startswith("~$")
        ),
        key=stable_source_key,
    )
    materials: list[Material] = []
    for doc_seq, f in enumerate(files, start=1):
        materials.extend(parse_document(f, case_id, doc_seq))
    return materials


def materials_to_json(materials: list[Material]) -> str:
    """落盘格式（与 data/cases/*/materials.json 同构）。"""
    import json

    return json.dumps(
        [m.model_dump(mode="json") for m in materials],
        ensure_ascii=False,
        indent=1,
    )
