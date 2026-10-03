"""起诉意见书素材草稿的来源绑定与阻断回归。

本文件在整改授权阶段只补回归断言，不执行测试；Mock/假响应避免外部模型请求。
冻结的 data/cases/*/mock_document.json 保持不变。
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, ".")
from app.documents.indictment import generate
from app.review_context import FinalResultSnapshot

MATS = json.loads(Path("data/cases/A/materials.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _no_provider_credentials(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)


def _legacy_fixture(paragraphs):
    return {"document": {"paragraphs": paragraphs}}


def _select_first(monkeypatch):
    observed = {}

    def fake_chat(role, system, user, **kwargs):
        payload = json.loads(user.split("\n", 1)[1])
        observed.update({"role": role, "system": system, "kwargs": kwargs})
        observed["payload"] = payload
        first_id = payload["source_units"][0]["unit_id"]
        return SimpleNamespace(
            content=json.dumps({"unit_ids": [first_id]}),
            provider="mock",
            model="selection-fixture",
            mock=bool(kwargs.get("force_mock")),
        )

    monkeypatch.setattr("app.documents.indictment.llm.chat", fake_chat)
    return observed


def test_only_selected_literal_units_are_rendered_as_an_incomplete_draft(monkeypatch):
    observed = _select_first(monkeypatch)
    materials = [
        {
            "material_id": "A-01-001",
            "case_id": "A",
            "doc_type": "讯问笔录",
            "title": "讯问笔录",
            "seq": 1,
            "text": "\n \n账户收到1,000元，时间记录为12:30，笔录原文保留该限定。另一句不应自动进入素材稿。",
        }
    ]

    doc, meta = generate(
        "A",
        "合同诈骗罪",
        "刑法第224条",
        materials,
        None,
        False,
        run_id="caller-supplied-but-unbound",
    )

    assert "账户收到1,000元，时间记录为12:30，笔录原文保留该限定。" in doc
    assert "另一句不应自动进入素材稿" not in doc
    assert "【独立材料草稿：未绑定案审运行快照和有效罪名】" in doc
    assert "起诉意见书素材草稿" in doc
    assert "证据充分" in doc and "移送结论" in doc
    assert "现将本案移送审查起诉" not in doc
    assert meta["review_context_status"] == "independent_draft_no_run_snapshot"
    assert meta["run_id"] is None
    assert meta["status"] == "draft_incomplete"
    assert meta["completion_status"] == "incomplete"
    assert meta["human_approval_required"] is True
    assert meta["human_approval_status"] == "pending"
    assert meta["source_bound"] is True
    assert meta["registry_claims_used"] is False
    assert meta["anchor_stats"] == {"total": 1, "verified": 1, "stripped": 0}
    assert meta["candidate_unit_count"] == 2
    assert observed["kwargs"]["max_attempts"] == 1
    assert observed["kwargs"]["deadline_seconds"] > 0
    assert observed["kwargs"]["max_input_chars"] > 0
    assert observed["kwargs"]["max_output_chars"] > 0
    assert observed["kwargs"]["max_tokens"] > 0


def test_legacy_mock_prose_is_discarded_and_bad_anchor_body_is_blocked():
    quote = "基本上都拿去还债了"
    paragraphs = [
        {
            "kind": "facts",
            "text": "模型编写的魏某供述叙述[^A-03-001]。",
            "anchors": [
                {"material_id": "A-03-001", "quoted_text": quote},
            ],
        },
        {
            "kind": "facts",
            "text": "虚构金额九千万元[^A-99-999]。",
            "anchors": [
                {
                    "material_id": "A-99-999",
                    "quoted_text": "材料里根本不存在的一句话",
                }
            ],
        },
    ]

    doc, meta = generate(
        "A",
        "合同诈骗罪",
        "刑法第224条",
        MATS,
        _legacy_fixture(paragraphs),
        True,
    )

    assert quote in doc
    assert "模型编写的魏某供述叙述" not in doc
    assert "虚构金额九千万元" not in doc
    assert "材料里根本不存在的一句话" not in doc
    assert meta["anchor_stats"] == {"total": 2, "verified": 1, "stripped": 1}
    assert meta["status"] == "blocked"
    assert meta["blocked_clauses"]
    assert "Mock 演示" in doc
    assert "移送审查起诉" not in doc
    assert "第一百六十二条" not in doc


def test_unexpected_mock_reply_is_rejected_before_source_selection(monkeypatch):
    def unexpected_mock_chat(role, system, user, **kwargs):
        payload = json.loads(user.split("\n", 1)[1])
        first_id = payload["source_units"][0]["unit_id"]
        return SimpleNamespace(
            content=json.dumps({"unit_ids": [first_id]}),
            provider="mock",
            model="unexpected-mock",
            mock=True,
        )

    monkeypatch.setattr("app.documents.indictment.llm.chat", unexpected_mock_chat)
    materials = [
        {
            "material_id": "A-01-001",
            "case_id": "A",
            "doc_type": "笔录",
            "title": "笔录",
            "seq": 1,
            "text": "这段真实来源不能由意外 Mock 响应放行。",
        }
    ]

    doc, meta = generate("A", "合同诈骗罪", "刑法第224条", materials)

    assert meta["status"] == "blocked"
    assert meta["blocked_clauses"][0]["reason"] == "unexpected_mock_reply"
    assert meta["mock"] is True
    assert meta["anchor_stats"]["verified"] == 0
    assert meta["citations"] == []
    assert "这段真实来源不能由意外 Mock 响应放行" not in doc
    assert "Mock 演示" in doc


def test_unknown_or_regex_shaped_ids_cannot_escape_the_unit_allowlist(monkeypatch):
    observed = _select_first(monkeypatch)
    materials = [
        {
            "material_id": "A-] [^EVIL]",
            "case_id": "A",
            "doc_type": "笔录",
            "title": "测试材料",
            "seq": 1,
            "text": "原文节录内容。",
        }
    ]

    def invalid_chat(role, system, user, **kwargs):
        observed["called"] = True
        return SimpleNamespace(
            content=json.dumps({"unit_ids": ["u-not-present", "[^A-01-001]"]}),
            provider="mock",
            model="invalid-selection",
            mock=True,
        )

    monkeypatch.setattr("app.documents.indictment.llm.chat", invalid_chat)
    doc, meta = generate("A", "合同诈骗罪", "刑法第224条", materials, None, True)

    assert meta["status"] == "blocked"
    assert meta["anchor_stats"]["verified"] == 0
    assert len(meta["blocked_clauses"]) == 2
    assert meta["citations"] == []
    assert "原文节录内容" not in doc
    assert "[^EVIL]" not in doc
    assert "生成阻断" in doc


def test_legacy_anchor_with_arbitrary_material_id_uses_safe_generated_token():
    material_id = "BLIND-abc123-1-1 ] [^INJECT]"
    quote = "我收到款项后转入个人账户。"
    materials = [
        {
            "material_id": material_id,
            "case_id": "BLIND",
            "doc_type": "讯问笔录",
            "title": "讯问笔录",
            "source_file": "data/cases/BLIND/sessions/abc123/01.docx",
            "page": 0,
            "seq": 1,
            "text": quote,
        }
    ]
    fixture = _legacy_fixture(
        [
            {
                "kind": "facts",
                "text": "模型自由叙事必须丢弃",
                "anchors": [
                    {"material_id": material_id, "quoted_text": quote},
                ],
            }
        ]
    )

    doc, meta = generate(
        "BLIND", "合同诈骗罪", "刑法第224条", materials, fixture, True
    )

    assert quote in doc
    assert "模型自由叙事必须丢弃" not in doc
    assert "[^INJECT]" not in doc
    assert meta["anchor_stats"] == {"total": 1, "verified": 1, "stripped": 0}
    assert meta["citations"][0]["material_id"] == material_id
    assert meta["citations"][0]["quoted_text"] == quote
    assert meta["citations"][0]["source_binding"] == "exact_literal"


def test_builder_claim_text_is_never_promoted_to_document_fact(monkeypatch):
    _select_first(monkeypatch)
    materials = [
        {
            "material_id": "A-01-001",
            "case_id": "A",
            "doc_type": "讯问笔录",
            "title": "讯问笔录",
            "seq": 1,
            "text": "当事人于一月签订书面合同。",
        }
    ]
    registry = {
        "schema_version": "builder.fact_registry.v1",
        "facts": [
            {
                "fact_id": "F-1",
                "claim": "当事人盗窃九千万元并具有非法占有目的",
                "citations": [],
                "semantic_status": "verified",
            }
        ],
        "quotes": [],
    }

    doc, meta = generate(
        "A",
        "合同诈骗罪",
        "刑法第224条",
        materials,
        None,
        False,
        fact_registry=registry,
    )

    assert "当事人于一月签订书面合同。" in doc
    assert "盗窃九千万元" not in doc
    assert "非法占有目的" not in doc
    assert meta["registry_claims_used"] is False
    assert meta["builder_claims_promoted_to_verified"] is False
    assert meta["registry_status"] == "literal_quote_index_only"


def test_run_binding_checks_snapshot_identity_pending_review_and_catalog(monkeypatch):
    _select_first(monkeypatch)
    pending = [{"candidate_id": "P-A-1", "status": "pending"}]
    snapshot = FinalResultSnapshot.build([], pending).context()
    snapshot["crime_id"] = "crime224"
    review_context = {
        "run_id": "run-a-20261003",
        "case_id": "A",
        "crime_id": "crime224",
        "completion_status": "incomplete",
        "stage_statuses": {"document": "not_started"},
        "pending_review": pending,
        "retrieval_hints": [],
        "model_observations": [],
        "result_snapshot": snapshot,
    }
    materials = [
        {
            "material_id": "A-01-001",
            "case_id": "A",
            "doc_type": "笔录",
            "title": "笔录",
            "seq": 1,
            "text": "材料记载一笔收款。",
        }
    ]

    doc, meta = generate(
        "A",
        "合同诈骗罪",
        "刑法第224条",
        materials,
        None,
        False,
        review_context=review_context,
        run_id="run-a-20261003",
    )

    assert meta["review_context_status"] == "run_bound"
    assert meta["run_id"] == "run-a-20261003"
    assert meta["crime_id"] == "crime224"
    assert meta["pending_review_count"] == 1
    assert meta["snapshot_integrity_status"] == "catalog_hash_and_membership_verified"
    assert "待核事项：1 项" in doc
    assert meta["human_approval_status"] == "pending"


def test_run_identity_mismatch_blocks_before_model_call(monkeypatch):
    called = False

    def unexpected_chat(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("identity mismatch must stop before model use")

    monkeypatch.setattr("app.documents.indictment.llm.chat", unexpected_chat)
    pending = []
    snapshot = FinalResultSnapshot.build([], pending).context()
    snapshot["crime_id"] = "crime224"
    context = {
        "run_id": "run-a",
        "case_id": "A",
        "crime_id": "crime224",
        "completion_status": "incomplete",
        "stage_statuses": {},
        "pending_review": pending,
        "result_snapshot": snapshot,
    }

    doc, meta = generate(
        "A",
        "合同诈骗罪",
        "刑法第224条",
        MATS,
        None,
        False,
        review_context=context,
        run_id="run-b",
    )

    assert called is False
    assert meta["status"] == "blocked"
    assert meta["blocked_clauses"][0]["reason"] == "run_identity_mismatch"
    assert "未绑定" not in doc
