"""D27 分类审查层「接入运行链路」回归测试（AgentA 复审 #1）。

背景：_review_context 一度只有定义、没有调用（死代码）——八类审查细则既不进
Builder 提示词（实测注意力稀释，A/B 对照已证），也不进 Auditor 链路，等于没落地。
本测试锁死三件事，防止再次退化：
  ① 构造即编译：Auditor 收到卷宗即产出 review_context；
  ② 逐条对应：每条结论的事件 payload 带的是"该结论所引材料"的审查要点；
  ③ 端到端到达：走完整 review_iter（Mock）后，审核环节事件里能看到审查依据。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.auditor import Auditor  # noqa: E402
from app.evidence.locator import Locator  # noqa: E402
from app.schemas import Citation, Finding  # noqa: E402

MATERIALS = [
    {
        "material_id": "T-01-001",
        "case_id": "T",
        "doc_type": "讯问笔录",
        "title": "讯问笔录",
        "source_file": "tests/fixtures/x.docx",
        "page": 0,
        "seq": 1,
        "text": "问：收到预付款后这笔钱用在了什么地方？答：我分三笔转给了我个人的证券账户，没有用于采购。",
    },
    {
        "material_id": "T-02-001",
        "case_id": "T",
        "doc_type": "司法审计报告",
        "title": "审计报告",
        "source_file": "tests/fixtures/x.docx",
        "page": 0,
        "seq": 1,
        "text": "资金流向显示，其中七十九万五千元于收款后三日之内转入张某个人账户，未发现用于合同约定采购用途的支出记录。",
    },
]

RULES = {"crime224": {"elements": [{"element_id": "elm2", "desc": "虚构事实骗取财物"}]}}


def _auditor(locator: Locator | None = None) -> Auditor:
    locator = locator or Locator(MATERIALS, run_id="T")
    return Auditor(RULES, "crime224", locator.search_logs, materials=MATERIALS)


def test_review_context_compiled_at_construction():
    """① 构造即编译：不再需要外部主动调用，实例化即有审查依据。"""
    a = _auditor()
    assert a.review_context, "八类审查细则必须随构造落地，不得是死代码"
    assert "【犯罪嫌疑人被告人供述和辩解】" in a.review_context
    assert "【鉴定意见】" in a.review_context
    assert a.evidence_types(MATERIALS) == ["犯罪嫌疑人被告人供述和辩解", "鉴定意见"]


def test_unclassified_documents_are_not_fabricated_as_physical_evidence():
    materials = [{"material_id": "T-03-001", "doc_type": "其他"}]
    auditor = Auditor(RULES, "crime224", [], materials=materials)
    assert auditor.evidence_types(materials) == []
    assert auditor.review_context == ""
    assert auditor.review_points_for(["T-03-001"]) == {"evidence_types": [], "review_points": []}


def test_finding_event_payload_carries_points_of_cited_types():
    """② 审查要点按结论所引材料给，且要点确实来自该类细则。"""
    locator = Locator(MATERIALS, run_id="T")
    f = Finding(
        type="conflict",
        severity="medium",
        statement="讯问笔录与审计报告的转出数额存在差异，需补齐流水明细",
        rule_ref="R-crime224-elm2",
        citations=[
            Citation(
                material_id="T-01-001", quoted_text="我分三笔转给了我个人的证券账户，没有用于采购"
            ),
            Citation(
                material_id="T-02-001",
                quoted_text="其中七十九万五千元于收款后三日之内转入张某个人账户",
            ),
        ],
    )
    f.citations = [
        c
        for c in (locator.locate(c.quoted_text, prefer_material=c.material_id) for c in f.citations)
        if c is not None
    ]
    passed, intercepted, events = _auditor(locator).review([f])
    assert intercepted == 0

    ev = next(e for e in events if e.event_type == "finding_released")
    assert ev.payload["evidence_types"] == ["犯罪嫌疑人被告人供述和辩解", "鉴定意见"]
    assert ev.payload["review_points"], "放行事件必须带上本条按什么要点复核"
    joined = " ".join(ev.payload["review_points"])
    assert "二人签名" in joined  # 供述类要点
    assert "资质证书" in joined  # 鉴定意见类要点


def test_only_cited_types_are_attached_not_whole_dossier():
    """审查依据与结论一一对应：引一份材料就只带该类要点，不拿整卷要点淹没结论。"""
    locator = Locator(MATERIALS, run_id="T")
    f = Finding(
        type="conflict",
        severity="low",
        statement="审计报告未附鉴定人资质证明，证据能力待定",
        rule_ref="R-crime224-elm2",
        citations=[
            Citation(
                material_id="T-02-001",
                quoted_text="资金流向显示，其中七十九万五千元于收款后三日之内转入张某个人账户",
            )
        ],
    )
    f.citations = [
        c
        for c in (locator.locate(c.quoted_text, prefer_material=c.material_id) for c in f.citations)
        if c is not None
    ]
    _, _, events = _auditor(locator).review([f])
    ev = next(e for e in events if e.event_type == "finding_released")
    assert ev.payload["evidence_types"] == ["鉴定意见"]
    assert all("二人签名" not in p for p in ev.payload["review_points"])


def test_stage_completed_summarizes_review_basis():
    """③ 阶段汇总带审查依据，前端可直接展示"审了什么"。"""
    _, _, events = _auditor().review([])
    summary = next(e for e in events if e.event_type == "stage_completed")
    assert summary.payload["review_basis"]["evidence_types"] == [
        "犯罪嫌疑人被告人供述和辩解",
        "鉴定意见",
    ]
    assert summary.payload["review_basis"]["context_chars"] > 0


def test_pipeline_auditor_stage_exposes_review_basis():
    """端到端：完整流水线（Mock，案例A）的审核环节能看到分类审查依据。

    这一条直接对着 AgentA 的验收要求——"证明相关内容确实到达审核环节"：
    不是测 Auditor 单元，而是跑 review_iter 取事件流，从审核阶段事件里取证。
    """
    from app.orchestrator import load_materials, load_rules, review_iter

    materials = load_materials("data/cases/A/materials.json")
    rules = load_rules("data/standards/element_rules.yaml")
    # 与 API 同源：Mock 复放真实首跑固化件（无固化件时 Mock 只会如实返回空）
    fixture = {
        "builder": json.loads(Path("data/cases/A/mock_reply.json").read_text(encoding="utf-8"))
    }
    events = [
        e
        for e in review_iter(materials, rules, "crime224", "A", fixture=fixture, mock=True)
        if getattr(e, "event_type", None)
    ]

    auditor_events = [e for e in events if e.stage == "auditor"]
    assert auditor_events, "流水线必须产生审核阶段事件"

    started = next(e for e in auditor_events if e.event_type == "stage_started")
    basis = started.payload.get("review_basis")
    assert basis, "审核阶段开始时必须携带分类审查依据（review_basis）"
    assert basis["context_chars"] > 0
    assert basis["evidence_types"], "案例A 卷宗涉及多种法定证据类型，依据不得为空"

    # 每条结论事件也应带 review_points（gap 类无引用材料，允许为空 dict）
    finding_events = [
        e for e in auditor_events if e.event_type in ("finding_released", "finding_intercepted")
    ]
    assert finding_events
    assert any(e.payload.get("review_points") for e in finding_events)
