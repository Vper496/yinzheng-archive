"""Material 契约校验测试（P0-1 Task2，测试先行——先失败，加固 app/schemas.Material 后转绿）。

对齐 docs/contracts/data-contracts.md §1：
  material_id 格式 {case_id}-{doc_seq}-{para_seq}（如 A-03-012），前缀须与 case_id 一致
  case_id ∈ {A, B, C}；doc_type 九值（Literal 已冻结）
  source_file 位于 data/cases/{case_id}/ 下；page ≥ 0（docx 记 0）；seq ≥ 1
  text 非空——原文不清洗不改写，校验只拒收、绝不自动修补
位数上限契约未定（仲裁项），此处不硬编码。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.schemas import Material


def _ok(**over):
    """契约 §1 示例的合法 Material（A-03-012 审计报告段）。"""
    base = dict(
        material_id="A-03-012",
        case_id="A",
        doc_type="司法审计报告",
        title="司法审计报告(节选)",
        source_file="data/cases/A/03_审计报告.docx",
        page=0,
        seq=12,
        text="经审计，张某于2024年3月5日至7日分三笔将79.5万元转入其个人账户……",
    )
    base.update(over)
    return Material(**base)


def test_valid_material_passes():
    m = _ok()
    assert m.material_id == "A-03-012"
    assert m.case_id == "A"


def test_doc_type_restricted_to_nine_values():
    with pytest.raises(ValidationError):
        _ok(doc_type="刑事判决书")  # 九值之外
    assert _ok(doc_type="其他").doc_type == "其他"


def test_case_id_restricted_to_abc():
    with pytest.raises(ValidationError):
        _ok(case_id="T", material_id="T-01-001", source_file="data/cases/T/01.docx")


def test_material_id_prefix_must_match_case_id():
    with pytest.raises(ValidationError):
        _ok(material_id="B-03-012")  # 前缀与 case_id 不一致


def test_material_id_must_be_three_segments_of_digits():
    with pytest.raises(ValidationError):
        _ok(material_id="A-03")  # 缺段
    with pytest.raises(ValidationError):
        _ok(material_id="A-03-abc")  # 非数字段
    with pytest.raises(ValidationError):
        _ok(material_id="A-03-012-9")  # 多余段


def test_source_file_must_be_under_case_dir():
    with pytest.raises(ValidationError):
        _ok(source_file="tests/fixtures/x.docx")  # 不在 data/cases/ 下
    with pytest.raises(ValidationError):
        _ok(source_file="data/cases/B/03_审计报告.docx")  # 目录与 case_id 不符


def test_page_and_seq_bounds():
    with pytest.raises(ValidationError):
        _ok(page=-1)
    with pytest.raises(ValidationError):
        _ok(seq=0)  # 段落序号从 1 起


def test_text_rejects_blank_but_never_rewrites():
    with pytest.raises(ValidationError):
        _ok(text="   ")  # 空白段直接拒收
    # 合法原文含标点/换行/首尾空格——必须原样保留，不做任何 trim/normalize
    raw = "  问：收到预付款后这笔钱用在了什么地方？\n答：我分三笔转给了我个人的证券账户。  "
    m = _ok(text=raw)
    assert m.text == raw
