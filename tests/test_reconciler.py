"""确定性核对器测试：金额勾稽、完整性校验值、提取人数、冻结期限。

用真实 B/C 案例素材做验收（核对器就是为它们的注入缺陷设计的），
再用合成小素材测豁免逻辑（A 案 500 元陷阱量级）。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, ".")
from app.agents import reconciler

BASE = Path("data/cases")


def _mats(case: str) -> list[dict]:
    return json.loads((BASE / case / "materials.json").read_text(encoding="utf-8"))


def test_case_b_flags_integrity():
    cands = reconciler.run(_mats("B"))
    checks = {c["check_id"] for c in cands}
    assert "RECON-INTEGRITY" in checks          # 微信提取无校验值（LLM 三连漏的那条）
    assert "RECON-AMOUNT" in checks             # 统计表 460000 vs 审计 464000


def test_case_c_flags_three():
    checks = {c["check_id"] for c in reconciler.run(_mats("C"))}
    assert {"RECON-INTEGRITY", "RECON-EXTRACTOR", "RECON-FREEZE"} <= checks


def test_case_a_no_false_positive():
    # A 案：500 元浮动是设计陷阱——确定性核对器必须零误报
    assert reconciler.run(_mats("A")) == []


def test_disclaimer_exemption(tmp_path):
    stat = {"material_id": "X-01-001", "case_id": "X", "doc_type": "其他",
            "title": "涉案数额统计表", "source_file": "data/cases/X/01.docx",
            "page": 0, "seq": 1,
            "text": "合计460000元。统计口径：以报案陈述为准，差额系部分被害人按约定上下浮动缴纳。"}
    audit = {"material_id": "X-02-001", "case_id": "X", "doc_type": "司法审计报告",
             "title": "司法审计报告", "source_file": "data/cases/X/02.docx",
             "page": 0, "seq": 1,
             "text": "审计认定合计464000元，差额系部分被害人按约定上下浮动缴纳。"}
    assert reconciler.check_amount_reconciliation([stat, audit]) == []


def test_amount_gap_without_disclaimer(tmp_path):
    stat = {"material_id": "X-01-001", "case_id": "X", "doc_type": "其他",
            "title": "涉案数额统计表", "source_file": "data/cases/X/01.docx",
            "page": 0, "seq": 1, "text": "三名被害人转账合计460000元。"}
    audit = {"material_id": "X-02-001", "case_id": "X", "doc_type": "司法审计报告",
             "title": "司法审计报告", "source_file": "data/cases/X/02.docx",
             "page": 0, "seq": 1, "text": "审计认定涉案金额合计464000元。"}
    cands = reconciler.check_amount_reconciliation([stat, audit])
    assert len(cands) == 1 and cands[0]["type"] == "conflict"
    assert "4,000" in cands[0]["statement"]
