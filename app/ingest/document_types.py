"""文书标题优先于文件名；只使用明确标题和字段，不调用判断模型。"""

from __future__ import annotations

import re

from ..schemas import Material

HEADINGS = [
    ("讯问笔录", "讯问笔录"),
    ("询问笔录", "询问笔录"),
    ("被害人陈述", "询问笔录"),
    ("电子数据提取笔录", "提取笔录"),
    ("提取笔录", "提取笔录"),
    ("司法审计报告", "司法审计报告"),
    ("审计报告", "司法审计报告"),
    ("价格认定书", "价格认定书"),
    ("价格认定结论", "价格认定书"),
    ("银行流水", "银行流水"),
    ("交易明细", "银行流水"),
    ("账户明细", "银行流水"),
    ("发票", "发票"),
    ("合同", "合同"),
    ("协议", "合同"),
]


def heading_type(text: str) -> tuple[str, str] | None:
    compact = re.sub(r"\s+", "", text)
    if len(compact) > 80 or compact.startswith(("问：", "答：", "问:", "答:")):
        return None
    # 避免“我没有签订合同”等叙述被误当成文书标题。
    if any(c in compact for c in "。！？；;"):
        return None
    for keyword, kind in HEADINGS:
        if keyword in compact:
            before, _, after = compact.partition(keyword)
            if len(before) <= 25 and (
                not after or after.startswith(("（", "(", "第", "【", "[", "—", "-", "：", ":"))
            ):
                return kind, text
    return None


def classify_materials(
    materials: list[Material], filename: str, explicit: str | None = None
) -> list[Material]:
    from .parser import _extract_meta, guess_doc_type

    headings = [
        heading_type(m.text)
        if (m.meta or {}).get("source_region", "正文") not in {"页眉", "页脚", "脚注", "尾注"}
        else None
        for m in materials
    ]
    first = next((h for h in headings if h), None)
    content = "\n".join(m.text for m in materials)
    feature_type = None
    if (
        "提取" in content
        and any(w in content for w in ("电子数据", "微信", "聊天记录", "硬盘"))
        and any(w in content for w in ("提取人", "提取时间", "校验", "封存"))
    ):
        feature_type = "提取笔录"
    elif "审计" in content and any(w in content for w in ("审计结论", "审计依据", "审计单位")):
        feature_type = "司法审计报告"
    elif (
        any(w in content for w in ("交易日期", "交易时间"))
        and "余额" in content
        and any(w in content for w in ("对方", "借方", "贷方", "支出", "收入"))
    ):
        feature_type = "银行流水"
    elif re.search(r"(?m)^\s*问[:：]", content) and re.search(r"(?m)^\s*答[:：]", content):
        if any(w in content for w in ("犯罪嫌疑人", "被讯问人", "讯问时间")):
            feature_type = "讯问笔录"
        elif any(w in content for w in ("被询问人", "询问时间", "询问人")):
            feature_type = "询问笔录"
    default = explicit or (first[0] if first else feature_type or guess_doc_type(filename))
    basis = (
        "指定类型"
        if explicit
        else (
            "正文标题"
            if first
            else "正文明确字段"
            if feature_type
            else "文件名"
            if default != "其他"
            else "未确定"
        )
    )
    current = default
    title = None
    for material, heading in zip(materials, headings, strict=True):
        if heading and not explicit:
            current, title = heading
            basis = "正文标题"
        material.doc_type = current
        if title:
            material.title = title.strip()
        meta = material.meta or {}
        meta.update(_extract_meta(material.text, current) or {})
        meta.update(doc_type_basis=basis, original_filename=filename)
        if title:
            meta["document_heading"] = title
        if current == "其他":
            meta["parse_warnings"] = list(
                dict.fromkeys(
                    meta.get("parse_warnings", [])
                    + ["未确定文书类型，正文已读取；开始审查前请核对材料类型"]
                )
            )
        material.meta = meta
    return split_long_materials(materials)


def split_long_materials(materials: list[Material]) -> list[Material]:
    """长段落分成原文连续片段，避免排版导致后续事实读取超限。"""
    output = []
    for material in materials:
        offset = 0
        while offset < len(material.text):
            end = min(len(material.text), offset + 8000)
            if end < len(material.text):
                boundaries = [
                    match.end() for match in re.finditer(r"[。！？；\n]", material.text[offset:end])
                ]
                if boundaries and boundaries[-1] >= 4000:
                    end = offset + boundaries[-1]
                if not material.text[end:].strip():
                    end = len(material.text)
            fragment = material.text[offset:end]
            if not fragment.strip():
                # 连续空白不能生成契约禁止的空段，随下一段原样保留。
                while end < len(material.text) and not material.text[offset:end].strip():
                    end = min(len(material.text), end + 8000)
                fragment = material.text[offset:end]
            seq = len(output) + 1
            data = material.model_dump(mode="python")
            data.update(
                material_id=material.material_id.rsplit("-", 1)[0] + f"-{seq}",
                seq=seq,
                text=fragment,
            )
            if len(material.text) > 8000:
                data["meta"] = (material.meta or {}) | {
                    "original_paragraph": material.seq,
                    "source_text_span": [offset, end],
                }
            output.append(Material.model_validate(data))
            offset = end
    return output
