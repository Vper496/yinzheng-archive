"""Source-to-claim review is exercised with a stub, never a paid model call."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agents.llm import LLMReply
from app.agents.semantic_audit import (
    GENERAL_PROMPT_VERSION,
    GENERAL_SYSTEM,
    MAX_BATCH,
    PROMPT_VERSION,
    SYSTEM,
    review,
)
from app.orchestrator import RunOutcome, review_iter
from app.schemas import Citation, Finding

RULES = {"crime264": {"elements": [{"element_id": "elm2", "desc": "盗窃行为"}]}}
MATERIALS = [
    {
        "material_id": "BLIND-a12345-1-1",
        "doc_type": "询问笔录",
        "title": "证人询问",
        "text": "约17时50分看见一人经过。",
    },
    {
        "material_id": "BLIND-a12345-2-1",
        "doc_type": "讯问笔录",
        "title": "嫌疑人讯问",
        "text": "我大约18时取走平板。",
    },
]


def _finding(statement: str, material_id: str) -> Finding:
    return Finding(
        type="conflict",
        statement=statement,
        severity="high",
        rule_ref="R-crime264-elm2",
        citations=[
            Citation(
                state="verified",
                material_id=material_id,
                quoted_text=next(m["text"] for m in MATERIALS if m["material_id"] == material_id),
                locator={"path": "exact", "score": 1.0},
            )
        ],
    )


def test_unsupported_is_removed_and_uncertain_is_retained():
    findings = [
        _finding("两人时间严重冲突", MATERIALS[0]["material_id"]),
        _finding("需要继续核对设备时钟", MATERIALS[1]["material_id"]),
    ]

    def stub(role, system, user):
        assert role == "auditor"
        assert "crime264" in user
        assert "约17时50分" in user
        return LLMReply(
            content=json.dumps(
                {
                    "decisions": [
                        {"id": "q0", "verdict": "unsupported", "reason": "都是大约时间"},
                        {"id": "q1", "verdict": "uncertain", "reason": "没有校时材料"},
                    ]
                }
            ),
            provider="deepseek",
            model="deepseek-flash",
            mock=False,
        )

    result = review(findings, MATERIALS, RULES, "crime264", chat_fn=stub)
    assert result.performed
    assert result.findings == []
    assert result.raw_candidates == findings
    assert result.rejected == [(findings[0], "都是大约时间")]
    assert result.uncertain == [(findings[1], "没有校时材料")]
    assert result.pending[0]["original_finding"] == findings[1].model_dump(mode="json")
    assert (result.provider, result.model) == ("deepseek", "deepseek-flash")


def test_unavailable_or_incomplete_review_does_not_pretend_to_audit():
    findings = [_finding("两人时间严重冲突", MATERIALS[0]["material_id"])]

    def mock_stub(role, system, user):
        return LLMReply(content='{"decisions":[]}', provider="mock", model="mock-1", mock=True)

    skipped = review(findings, MATERIALS, RULES, "crime264", chat_fn=mock_stub)
    assert not skipped.performed
    assert skipped.findings == []
    assert skipped.raw_candidates == findings
    assert skipped.pending[0]["verdict"] == "unverified"
    assert skipped.error

    def incomplete_stub(role, system, user):
        return LLMReply(content='{"decisions":[]}', provider="deepseek", model="flash", mock=False)

    incomplete = review(findings, MATERIALS, RULES, "crime264", chat_fn=incomplete_stub)
    assert not incomplete.performed
    assert incomplete.findings == []
    assert incomplete.raw_candidates == findings
    assert incomplete.pending[0]["verdict"] == "unverified"
    assert incomplete.error


def test_fenced_json_review_is_accepted():
    finding = _finding("需要核对两份材料时间", MATERIALS[0]["material_id"])

    def fenced_stub(role, system, user):
        return LLMReply(
            content='```json\n{"decisions":[{"id":"q0","verdict":"uncertain","reason":"需核对时钟"}]}\n```',
            provider="deepseek",
            model="flash",
            mock=False,
        )

    result = review([finding], MATERIALS, RULES, "crime264", chat_fn=fenced_stub)
    assert result.performed
    assert result.uncertain == [(finding, "需核对时钟")]


def test_review_includes_other_paragraphs_from_same_document():
    first = {
        **MATERIALS[0],
        "source_file": "synthetic.docx",
        "text": "价格认定书载明标的名称。",
    }
    second = {
        **MATERIALS[1],
        "source_file": "synthetic.docx",
        "text": "价格认定金额为2450元。",
    }
    finding = Finding(
        type="procedure",
        statement="价格认定书没有写金额",
        rule_ref="R-crime264-elm2",
        citations=[
            Citation(
                state="verified",
                material_id=first["material_id"],
                quoted_text=first["text"],
                locator={"path": "exact", "score": 1.0},
            )
        ],
    )

    def stub(role, system, user):
        assert "全合成测试材料" in system
        assert "价格认定金额为2450元" in user
        return LLMReply(
            content='{"decisions":[{"id":"q0","verdict":"unsupported","reason":"另一段载有金额"}]}',
            provider="deepseek",
            model="flash",
            mock=False,
        )

    result = review([finding], [first, second], RULES, "crime264", chat_fn=stub)
    assert result.rejected == [(finding, "另一段载有金额")]


def test_demo_placeholder_does_not_hide_an_independent_fact_conflict():
    materials = [
        {
            "material_id": "T-1-1",
            "source_file": "synthetic-extraction.docx",
            "doc_type": "电子数据提取记录",
            "text": "提取记录中的模拟校验标识为SHA256-SIM-0001，不是真实哈希值，仅用于测试字段抽取。",
        },
        {
            "material_id": "T-1-2",
            "source_file": "synthetic-extraction.docx",
            "doc_type": "电子数据提取记录",
            "text": "操作记录摘要：同一视频文件于17时40分开始复制。",
        },
        {
            "material_id": "T-1-3",
            "source_file": "synthetic-extraction.docx",
            "doc_type": "电子数据提取记录",
            "text": "操作日志：同一视频文件于17时55分开始复制。",
        },
        {
            "material_id": "T-1-0",
            "source_file": "synthetic-extraction.docx",
            "doc_type": "电子数据提取记录",
            "text": "全合成测试材料",
        },
    ]
    placeholder_finding = Finding(
        type="conflict",
        statement="模拟哈希不是实际哈希，因此取证违法且该电子数据应排除。",
        rule_ref="R-crime264-elm2",
        citations=[
            Citation(
                state="verified",
                material_id="T-1-1",
                quoted_text=materials[0]["text"],
                locator={"path": "exact", "score": 1.0},
            )
        ],
    )
    factual_conflict = Finding(
        type="conflict",
        statement="同一视频文件的复制开始时间分别记为17时40分和17时55分，记录相互矛盾。",
        rule_ref="R-crime264-elm2",
        citations=[
            Citation(
                state="verified",
                material_id=material["material_id"],
                quoted_text=material["text"],
                locator={"path": "exact", "score": 1.0},
            )
            for material in materials[1:]
        ],
    )

    def stub(role, system, user):
        payload = json.loads(user)
        assert role == "auditor"
        assert "安全演示占位字段" in system
        assert "不抹去真实的内部矛盾" in system
        assert "SHA256-SIM-0001" in user
        assert "17时40分" in user and "17时55分" in user
        for item in payload["findings"]:
            for source in item["sources"]:
                assert "本次可用材料段落摘录" in source["document_context_scope"]
                assert source["document_context_truncated"] is False
        return LLMReply(
            content=json.dumps(
                {
                    "decisions": [
                        {
                            "id": "q0",
                            "verdict": "unsupported",
                            "reason": "仅凭演示占位哈希不能证明违法",
                        },
                        {"id": "q1", "verdict": "supported", "reason": "同一事实的起始时间不同"},
                    ]
                }
            ),
            provider="deepseek",
            model="flash",
            mock=False,
        )

    result = review(
        [placeholder_finding, factual_conflict], materials, RULES, "crime264", chat_fn=stub
    )
    assert result.performed
    assert result.rejected == [(placeholder_finding, "仅凭演示占位哈希不能证明违法")]
    assert result.findings == [factual_conflict]


@pytest.mark.parametrize(
    ("case_id", "material_id"),
    [("A", "A-03-001"), ("B", "B-06-001"), ("C", "C-11-001")],
)
def test_existing_case_review_does_not_presume_every_document_is_a_demo(
    case_id: str, material_id: str
):
    root = Path(__file__).resolve().parents[1] / "data" / "cases" / case_id
    materials = json.loads((root / "materials.json").read_text(encoding="utf-8"))
    crime_id = json.loads((root / "ground_truth.json").read_text(encoding="utf-8"))["crime_id"]
    material = next(item for item in materials if item["material_id"] == material_id)
    finding = Finding(
        type="procedure",
        statement="需核对所引材料记载的取证程序。",
        rule_ref=f"R-{crime_id}-elm1",
        citations=[
            Citation(
                state="verified",
                material_id=material_id,
                quoted_text=material["text"][:80],
                locator={"path": "exact", "score": 1.0},
            )
        ],
    )

    def stub(role, system, user):
        assert role == "auditor"
        assert "不得预设本卷是全合成测试材料" in system
        assert "【全合成材料标签】本卷是全合成测试材料" not in system
        assert json.loads(user)["findings"][0]["sources"][0]["quoted_text"] == material["text"][:80]
        return LLMReply(
            content=json.dumps(
                {"decisions": [{"id": "q0", "verdict": "supported", "reason": "保留待核对"}]}
            ),
            provider="stub",
            model="offline",
            mock=False,
        )

    result = review([finding], materials, {crime_id: {}}, crime_id, chat_fn=stub)
    assert result.performed and result.findings == [finding]
    assert result.prompt_version == GENERAL_PROMPT_VERSION


def test_all_documents_explicitly_synthetic_preserves_replay_prompt():
    materials = [
        {
            "material_id": f"BLIND-demo-{index}-1",
            "source_file": f"demo-{index}.docx",
            "text": "全合成测试材料",
        }
        for index in (1, 2)
    ]
    finding = Finding(
        type="conflict",
        statement="模拟字段与取证要求存在冲突。",
        rule_ref="R-crime264-elm2",
        citations=[
            Citation(
                state="verified",
                material_id=materials[0]["material_id"],
                quoted_text=materials[0]["text"],
                locator={"path": "exact", "score": 1.0},
            )
        ],
    )

    def stub(role, system, user):
        assert system == SYSTEM
        assert "占位值/安全标签" in system and "判 unsupported" in system
        assert "不能单独证明材料内部存在事实冲突" in system
        payload = json.loads(user)
        source = payload["findings"][0]["sources"][0]
        assert source["document_context"] == (
            f"[{materials[0]['material_id']}] {materials[0]['text']}"
        )
        assert source["quoted_text"] == materials[0]["text"]
        assert source["document_context_truncated"] is False
        return LLMReply(
            content=json.dumps(
                {"decisions": [{"id": "q0", "verdict": "unsupported", "reason": "仅有占位标记"}]}
            ),
            provider="stub",
            model="offline",
            mock=False,
        )

    result = review([finding], materials, RULES, "crime264", chat_fn=stub)
    assert result.performed and result.rejected == [(finding, "仅有占位标记")]
    assert result.prompt_version == PROMPT_VERSION

    materials[1]["text"] = "另一份文书没有全合成标记。"

    def mixed_stub(role, system, user):
        assert system == GENERAL_SYSTEM
        assert "不得预设本卷是全合成测试材料" in system
        assert "不能单独证明真实证据被非法制作" in system
        return LLMReply(
            content=json.dumps(
                {"decisions": [{"id": "q0", "verdict": "uncertain", "reason": "先核对材料来源"}]}
            ),
            provider="stub",
            model="offline",
            mock=False,
        )

    mixed = review([finding], materials, RULES, "crime264", chat_fn=mixed_stub)
    assert mixed.performed and mixed.uncertain == [(finding, "先核对材料来源")]
    assert mixed.prompt_version == GENERAL_PROMPT_VERSION


def test_general_review_identifies_paragraphs_from_one_source_document():
    materials = [
        {
            "material_id": f"T-4-{index}",
            "source_file": "提取笔录.txt",
            "doc_type": "电子数据提取笔录",
            "text": text,
        }
        for index, text in enumerate(
            ("提取笔录记载校验值及人员签名。", "5月4日聊天内容。", "5月5日聊天内容。"), 1
        )
    ]
    finding = Finding(
        type="procedure",
        statement="第2、3份提取笔录没有签名。",
        rule_ref="R-crime287z2-elm3",
        citations=[
            Citation(
                state="verified",
                material_id="T-4-1",
                quoted_text=materials[0]["text"],
                locator={"path": "exact", "score": 1.0},
            )
        ],
    )

    def stub(role, system, user):
        source = json.loads(user)["findings"][0]["sources"][0]
        assert source["source_file"] == "提取笔录.txt"
        assert source["same_document_material_ids"] == ["T-4-1", "T-4-2", "T-4-3"]
        assert "同一个 source_file" in system
        return LLMReply(
            content=json.dumps(
                {"decisions": [{"id": "q0", "verdict": "unsupported", "reason": "同一份文书"}]}
            ),
            provider="stub",
            model="offline",
            mock=False,
        )

    result = review([finding], materials, RULES, "crime287z2", chat_fn=stub)
    assert result.rejected == [(finding, "同一份文书")]


def test_excerpt_only_signature_claim_is_not_upheld_as_a_proven_omission():
    material = {
        "material_id": "T-2-1",
        "source_file": "partial-extraction.docx",
        "doc_type": "电子数据提取记录",
        "text": "提取人员将画面复制至模拟介质，文件名为SIM-CAM-01.mp4。" + "记录" * 1300,
    }
    finding = Finding(
        type="procedure",
        statement="该提取笔录缺少两名提取人员签名和资质，程序违法，应当排除。",
        rule_ref="R-crime264-elm2",
        citations=[
            Citation(
                state="verified",
                material_id=material["material_id"],
                quoted_text="提取人员将画面复制至模拟介质，文件名为SIM-CAM-01.mp4。",
                locator={"path": "exact", "score": 1.0},
            )
        ],
    )
    cautious_check = finding.model_copy(
        update={"statement": "该局部摘录未显示签章，需人工核验完整提取笔录。"}
    )

    captured = {}

    def stub(role, system, user):
        payload = json.loads(user)
        source = payload["findings"][0]["sources"][0]
        captured.update(role=role, system=system, source=source)
        return LLMReply(
            content=json.dumps(
                {
                    "decisions": [
                        {
                            "id": "q0",
                            "verdict": "unsupported",
                            "reason": "摘录不完整，不能认定全文缺签章",
                        },
                        {"id": "q1", "verdict": "uncertain", "reason": "需核对完整笔录"},
                    ]
                }
            ),
            provider="deepseek",
            model="flash",
            mock=False,
        )

    result = review([finding, cautious_check], [material], RULES, "crime264", chat_fn=stub)
    assert result.performed
    assert captured["role"] == "auditor"
    assert "未在引文/上下文看到签名" in captured["system"]
    assert "从不完整摘录断言整份文书缺项" in captured["system"]
    assert captured["source"]["document_context_truncated"] is False
    assert captured["source"]["document_context"] == (
        f"[{material['material_id']}] {material['text']}"
    )
    assert "是否为全文/含签章页未核实" in captured["source"]["document_context_scope"]
    assert result.rejected == [(finding, "摘录不完整，不能认定全文缺签章")]
    assert result.findings == []
    assert result.pending[0]["verdict"] == "uncertain"
    assert result.uncertain == [(cautious_check, "需核对完整笔录")]


def test_semantic_audit_payload_keeps_claim_quotes_and_rule_context_whole():
    quote = "完整引文" * 250
    materials = [
        {
            "material_id": f"M-{index}",
            "source_file": f"record-{index}.txt",
            "doc_type": "记录",
            "title": f"材料{index}",
            "text": quote + "上下文" * 1300,
        }
        for index in range(6)
    ]
    statement = "结论事实" * 400
    remediation = "补查建议" * 180
    element_desc = "要件说明" * 180
    procedure_checks = [f"手续核对项{index}" * 30 for index in range(8)]
    finding = Finding(
        type="conflict",
        statement=statement,
        rule_ref="R-crime264-elm2",
        remediation=remediation,
        citations=[
            Citation(material_id=material["material_id"], quoted_text=quote)
            for material in materials
        ],
    )
    captured = {}

    def stub(_role, _system, user):
        captured["findings"] = json.loads(user)["findings"]
        return LLMReply(
            content=json.dumps({"decisions": [{"id": "q0", "verdict": "supported", "reason": ""}]}),
            provider="deepseek",
            model="flash",
            mock=False,
        )

    result = review(
        [finding],
        materials,
        {
            "crime264": {
                "elements": [{"element_id": "elm2", "desc": element_desc}],
                "procedure_checks": procedure_checks,
            }
        },
        "crime264",
        chat_fn=stub,
    )

    item = captured["findings"][0]
    assert result.findings == [finding]
    assert item["statement"] == statement
    assert item["remediation"] == remediation
    assert item["element_desc"] == element_desc
    assert item["procedure_checks"] == procedure_checks
    assert len(item["sources"]) == len(materials)
    assert all(source["quoted_text"] == quote for source in item["sources"])
    assert all(source["document_context"].endswith("上下文" * 1300) for source in item["sources"])
    assert all(source["document_context_truncated"] is False for source in item["sources"])


def test_review_batches_all_candidates_without_losing_same_document_context():
    source_file = "shared-extraction.docx"
    materials = [
        {
            "material_id": f"T-3-{index}",
            "source_file": source_file,
            "doc_type": "电子数据提取记录",
            "text": f"同一文书第{index}段记载事实编号CASE-{index:02d}。",
        }
        for index in range(14)
    ]
    findings = [
        Finding(
            type="conflict",
            statement=f"第{index}段事实需要核对",
            rule_ref="R-crime264-elm2",
            citations=[
                Citation(
                    state="verified",
                    material_id=material["material_id"],
                    quoted_text=material["text"],
                    locator={"path": "exact", "score": 1.0},
                )
            ],
        )
        for index, material in enumerate(materials)
    ]
    batches: list[tuple[list[str], int, str]] = []

    def stub(role, system, user):
        payload = json.loads(user)
        items = payload["findings"]
        batches.append(([item["id"] for item in items], len(user), user))
        assert role == "auditor"
        assert len(items) <= MAX_BATCH
        for item in items:
            context = item["sources"][0]["document_context"]
            assert "CASE-00" in context
            assert "CASE-13" in context
        return LLMReply(
            content=json.dumps(
                {
                    "decisions": [
                        {"id": item["id"], "verdict": "supported", "reason": ""} for item in items
                    ]
                }
            ),
            provider="deepseek",
            model="flash",
            mock=False,
        )

    result = review(findings, materials, RULES, "crime264", chat_fn=stub)

    assert MAX_BATCH == 7
    assert result.performed
    assert result.findings == findings
    assert [ids for ids, _, _ in batches] == [
        [f"q{index}" for index in range(7)],
        [f"q{index}" for index in range(7, 14)],
    ]
    assert sum(len(ids) for ids, _, _ in batches) == len(findings)
    assert max(char_count for _, char_count, _ in batches) < 18_000


def test_failure_in_later_batch_never_marks_unreviewed_candidates_confirmed():
    materials = [
        {
            "material_id": f"T-4-{index}",
            "doc_type": "询问笔录",
            "text": f"第{index}份材料记载同一待核对事实。",
        }
        for index in range(14)
    ]
    findings = [
        Finding(
            type="conflict",
            statement=f"第{index}份材料存在冲突",
            rule_ref="R-crime264-elm2",
            citations=[
                Citation(
                    state="verified",
                    material_id=material["material_id"],
                    quoted_text=material["text"],
                    locator={"path": "exact", "score": 1.0},
                )
            ],
        )
        for index, material in enumerate(materials)
    ]
    calls = 0

    def fail_second_batch(role, system, user):
        nonlocal calls
        calls += 1
        items = json.loads(user)["findings"]
        if calls == 2:
            raise RuntimeError("stream returned empty content")
        return LLMReply(
            content=json.dumps(
                {
                    "decisions": [
                        {"id": item["id"], "verdict": "unsupported", "reason": "stub rejection"}
                        for item in items
                    ]
                }
            ),
            provider="deepseek",
            model="flash",
            mock=False,
        )

    result = review(findings, materials, RULES, "crime264", chat_fn=fail_second_batch)

    assert calls == 2
    assert result.performed
    assert result.error == "RuntimeError"
    assert result.findings == []
    assert result.raw_candidates == findings
    assert len(result.rejected) == 7
    assert len(result.pending) == 7
    assert result.stage_status == "incomplete"


def test_gap_without_citation_does_not_invoke_semantic_model():
    gap = Finding(
        type="gap",
        statement="在已检索范围内未发现有效价格材料",
        rule_ref="R-crime264-elm2",
        search_log_ids=["L-test-1"],
    )

    def must_not_call(*args, **kwargs):
        raise AssertionError("gap has no cited excerpt")

    result = review([gap], MATERIALS, RULES, "crime264", chat_fn=must_not_call)
    assert result.findings == []
    assert result.raw_candidates == [gap]
    assert result.pending[0]["verdict"] == "unverified"
    assert not result.performed


def test_real_pipeline_uses_functional_builder_and_scoped_review(monkeypatch):
    from app import orchestrator
    from app.agents.coverage_review import CoverageReviewResult
    from app.agents.functional_builder import PROMPT_VERSION as FUNCTIONAL_BUILDER_PROMPT_VERSION
    from app.agents.scoped_review import ScopedReviewResult

    materials = [
        {
            "material_id": f"T-{i}-1",
            "case_id": "T",
            "doc_type": "询问笔录",
            "title": "证人询问",
            "source_file": f"tests/{i}.docx",
            "page": 0,
            "seq": 1,
            "text": "约17时50分看见一人经过。",
        }
        for i in range(1, 17)
    ]
    finding = Finding(
        type="conflict",
        statement="两人时间严重冲突",
        rule_ref="R-crime264-elm2",
        citations=[Citation(material_id="T-1-1", quoted_text="约17时50分")],
    )

    def fake_functional_build(*args, **kwargs):
        element = RULES["crime264"]["elements"][0]
        return (
            [finding],
            [
                {
                    "element_id": element["element_id"],
                    "review_status": "draft",
                    "requirements": {
                        "desc": element["desc"],
                        "law_basis": "",
                        "required_evidence": [],
                        "checks": [],
                    },
                    "fact_ids": [],
                    "candidate_ids": ["c0"],
                    "applicability_draft": {
                        "scope": "whole_element",
                        "status": "uncertain",
                        "branches_complete": False,
                        "branches": [],
                        "basis_fact_ids": [],
                        "reason": "待复核。",
                        "authority": "code_conservative_default",
                    },
                    "linked_material_ids": [],
                    "search_log_ids": list(args[4]),
                    "note": "覆盖草稿待复核。",
                }
            ],
            [],
            {
                "provider": "zhipu",
                "model": "glm-5.3-flash",
                "prompt_version": FUNCTIONAL_BUILDER_PROMPT_VERSION,
            },
        )

    def fake_scoped_review(items, mats, rules, crime_id, **kwargs):
        assert items == [finding]
        assert mats == materials
        assert crime_id == "crime264"
        return ScopedReviewResult(
            findings=[],
            pending=[
                {
                    "candidate_id": "c0",
                    "original_finding": finding.model_dump(mode="json"),
                    "verdict": "uncertain",
                    "reason": "时间表述仍需人工核对。",
                }
            ],
            provider="deepseek",
            model="deepseek-flash",
            performed=True,
        )

    def complete_coverage(drafts, *args, **kwargs):
        return CoverageReviewResult(
            coverage=[
                {
                    **drafts[0],
                    "verdict": "partial",
                    "coverage_state": "aggregated",
                    "review_rule_status": "reviewable",
                }
            ],
            reviews=[],
            performed=False,
            state="complete",
        )

    monkeypatch.setattr(orchestrator.functional_builder, "build", fake_functional_build)
    monkeypatch.setattr(orchestrator.reconciler, "run", lambda *args, **kwargs: [])
    monkeypatch.setattr(orchestrator.scoped_review, "review", fake_scoped_review)
    monkeypatch.setattr(orchestrator.coverage_review, "review", complete_coverage)
    items = list(review_iter(materials, RULES, "crime264", "T", mock=False, run_id="T-test"))
    outcome = next(item for item in items if isinstance(item, RunOutcome))

    assert outcome.findings == []
    assert len(outcome.pending_review) == 1
    assert outcome.pending_review[0]["candidate_id"] == "c0"
    assert outcome.record.models["builder"] == "zhipu/glm-5.3-flash"
    assert outcome.record.models["scoped_review"] == "deepseek/deepseek-flash"
    assert outcome.record.prompt_versions["builder"] == FUNCTIONAL_BUILDER_PROMPT_VERSION
    assert any(
        item.stage == "auditor"
        and item.event_type == "stage_completed"
        and item.payload.get("mode") == "scoped"
        and item.payload.get("pending") == 1
        for item in items
        if not isinstance(item, RunOutcome)
    )


def test_large_result_sends_every_builder_candidate_to_scoped_review(monkeypatch):
    from app import orchestrator
    from app.agents.coverage_review import CoverageReviewResult
    from app.agents.scoped_review import ScopedReviewResult

    materials = [
        {
            "material_id": f"T-{i}-1",
            "case_id": "T",
            "doc_type": "询问笔录",
            "title": f"材料{i}",
            "source_file": f"tests/{i}.docx",
            "page": 0,
            "seq": 1,
            "text": f"第{i}份材料记载了待核对事实。",
        }
        for i in range(1, 21)
    ]
    findings = [
        Finding(
            type="conflict",
            statement=f"第{i}份材料的事实需与其他材料核对",
            rule_ref="R-crime264-elm2",
            citations=[Citation(material_id=f"T-{i}-1", quoted_text=f"第{i}份材料记载")],
        )
        for i in range(1, 21)
    ]

    def functional_build(*args, **kwargs):
        element = RULES["crime264"]["elements"][0]
        return (
            findings,
            [
                {
                    "element_id": element["element_id"],
                    "review_status": "draft",
                    "requirements": {
                        "desc": element["desc"],
                        "law_basis": "",
                        "required_evidence": [],
                        "checks": [],
                    },
                    "fact_ids": [],
                    "candidate_ids": [f"c{index}" for index in range(len(findings))],
                    "applicability_draft": {
                        "scope": "whole_element",
                        "status": "uncertain",
                        "branches_complete": False,
                        "branches": [],
                        "basis_fact_ids": [],
                        "reason": "待复核。",
                        "authority": "code_conservative_default",
                    },
                    "linked_material_ids": [],
                    "search_log_ids": list(args[4]),
                    "note": "覆盖草稿待复核。",
                }
            ],
            [],
            {"provider": "test", "model": "builder", "prompt_version": "test-builder"},
        )

    monkeypatch.setattr(orchestrator.functional_builder, "build", functional_build)
    monkeypatch.setattr(orchestrator.reconciler, "run", lambda *args, **kwargs: [])
    reviewed: list[Finding] = []

    def scoped_review(candidates, *args, **kwargs):
        reviewed.extend(candidates)
        return ScopedReviewResult(
            findings=candidates,
            provider="test",
            model="scoped",
            performed=True,
        )

    def complete_coverage(drafts, *args, **kwargs):
        return CoverageReviewResult(
            coverage=[
                {
                    **drafts[0],
                    "verdict": "partial",
                    "coverage_state": "aggregated",
                    "review_rule_status": "reviewable",
                }
            ],
            reviews=[],
            performed=False,
            state="complete",
        )

    monkeypatch.setattr(orchestrator.scoped_review, "review", scoped_review)
    monkeypatch.setattr(orchestrator.coverage_review, "review", complete_coverage)
    items = list(review_iter(materials, RULES, "crime264", "T", mock=False, run_id="T-cap"))
    outcome = next(item for item in items if isinstance(item, RunOutcome))

    assert {item.statement for item in reviewed} == {finding.statement for finding in findings}
    assert {item.statement for item in outcome.findings} == {
        finding.statement for finding in findings
    }
    assert len(reviewed) == 20
