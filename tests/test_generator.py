"""P0-4 尾巴测试：docx 生成器与解析器互为逆变换（合成数据 + 真实案例A）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ingest.generator import generate_case, roundtrip_verify

PROJECT_ROOT = Path(__file__).resolve().parents[1]

SYNTHETIC = [
    {"material_id": "A-1-1", "case_id": "A", "doc_type": "讯问笔录", "title": "讯问笔录",
     "source_file": "data/cases/A/01_讯问笔录.docx", "page": 0, "seq": 1,
     "text": "问：你说一下签订合同的经过。", "meta": {"speaker": "问"}},
    {"material_id": "A-1-2", "case_id": "A", "doc_type": "讯问笔录", "title": "讯问笔录",
     "source_file": "data/cases/A/01_讯问笔录.docx", "page": 0, "seq": 2,
     "text": "答：工程是我虚构的，收了 5万元 保证金。 ‍怪字符保真", "meta": {"speaker": "答"}},
    {"material_id": "A-2-1", "case_id": "A", "doc_type": "司法审计报告", "title": "审计报告",
     "source_file": "data/cases/A/02_审计报告.docx", "page": 0, "seq": 1,
     "text": "2024年1月15日收到转款合计25万元。", "meta": None},
]


def _write_materials(tmp_path: Path) -> Path:
    p = tmp_path / "materials.json"
    p.write_text(json.dumps(SYNTHETIC, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def test_roundtrip_synthetic(tmp_path: Path):
    mj = _write_materials(tmp_path)
    written = generate_case(mj, tmp_path / "docx")
    assert len(written) == 2, "按 source_file 分组应为 2 个 docx"
    assert not roundtrip_verify(mj, tmp_path / "docx"), "逆变换必须零差异"


def test_roundtrip_real_case_a():
    """真实案例A：14 段材料生成 docx 再解析，material_id/text/doc_type 全对账。"""
    mj = PROJECT_ROOT / "data/cases/A/materials.json"
    if not mj.exists():
        import pytest
        pytest.skip("案例A语料未入库")
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "docx"
        written = generate_case(mj, out)
        assert len(written) >= 5, "案例A应有至少 5 份文书"
        diffs = roundtrip_verify(mj, out)
        assert not diffs, f"真实案例逆变换存在差异：{diffs[:5]}"


def test_seq_sorted_numerically_not_lexically(tmp_path: Path):
    """D18 纪律实证：seq 数值序（1..12 含两位数）。若退化成字符串排序（1,10,11,12,2…），
    段落顺序错乱 → 回读文本对不上账。注：seq 须连续（契约：段落序号从 1 连续计）。"""
    mats = [
        {"material_id": f"A-1-{i}", "case_id": "A", "doc_type": "其他", "title": "x",
         "source_file": "data/cases/A/01_x.docx", "page": 0, "seq": i, "text": f"第{i}段"}
        for i in range(1, 13)
    ]
    mj = tmp_path / "materials.json"
    mj.write_text(json.dumps(mats, ensure_ascii=False), encoding="utf-8")
    generate_case(mj, tmp_path / "docx")
    assert not roundtrip_verify(mj, tmp_path / "docx"), "字符串排序会让两位数段错位、文本对账失败"
