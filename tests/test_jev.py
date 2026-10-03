"""Jev 四插槽 + 降级路径测试——全部走注入传输，拔网线也要能测（契约 DoD）。

覆盖：①Jev 正常路径；②超时/不可用 → 降级 LLM 且 degraded=True；
③置信度过低 → 降级；④四插槽输出形状与合法性。
"""

import json
import sys

import pytest

sys.path.insert(0, ".")
from app.jev import JevClient, JevGates, JevError  # noqa: E402
from app.jev.gates import GateUnavailableError  # noqa: E402


def _ok_transport(choice: str, confidence: float = 0.9):
    def transport(model, prompt, choices, timeout, criteria=None):
        return {
            "model": "typesafe/jev-1.13-20260917",
            "answers": {
                "decision": {
                    "type": "choice",
                    "choice": choice,
                    "probabilities": {choice: confidence},
                    "confidence": confidence,
                }
            },
        }

    return transport


def _dead_transport(model, prompt, choices, timeout, criteria=None):
    raise TimeoutError("jev 超时")


@pytest.fixture(autouse=True)
def _no_keys(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)


def test_client_parses_choice():
    c = JevClient(transport=_ok_transport("covered", 0.85))
    r = c.judge("判断覆盖", ["covered", "partial", "missing"])
    assert r.choice == "covered" and r.confidence == 0.85 and r.ok


def test_client_rejects_illegal_choice():
    c = JevClient(transport=_ok_transport("不知道"))
    with pytest.raises(JevError):
        c.judge("判断覆盖", ["covered", "partial", "missing"])


def test_gate_degrades_on_dead_transport(monkeypatch):
    """降级 DoD：Jev 不可用 → 同插槽走 LLM，degraded=True（拔网线场景）。"""
    from app.agents.llm import LLMReply
    from app.jev.gates import llm

    monkeypatch.setattr(
        llm,
        "chat",
        lambda *_args, **_kwargs: LLMReply(
            json.dumps({"choice": "partial", "confidence": 0.9}), "test", "test-model", False
        ),
    )
    g = JevGates(client=JevClient(transport=_dead_transport))
    r = g.coverage_verdict("非法占有目的", "供述称还债；流水仅追踪184000")
    assert r.degraded is True and r.engine.startswith("llm_fallback(")
    assert r.choice in ("covered", "partial", "missing")


def test_gate_degrades_on_low_confidence(monkeypatch):
    from app.agents.llm import LLMReply
    from app.jev.gates import llm

    monkeypatch.setattr(
        llm,
        "chat",
        lambda *_args, **_kwargs: LLMReply(
            json.dumps({"choice": "medium", "confidence": 0.9}), "test", "test-model", False
        ),
    )
    g = JevGates(client=JevClient(transport=_ok_transport("medium", 0.3)), min_confidence=0.6)
    r = g.severity_score("讯问笔录缺二人签名", "程序规定第202条")
    assert r.degraded is True and r.degrade_reason.startswith("置信度")


@pytest.mark.parametrize("confidence", [None, True, float("nan"), float("inf"), -0.01, 1.01])
def test_judge_rejects_invalid_confidence(confidence):
    def transport(*_args):
        return {
            "answers": {"decision": {"choice": "covered", "confidence": confidence}},
        }

    with pytest.raises(JevError):
        JevClient(transport=transport).judge("state", ["covered", "missing"])


@pytest.mark.parametrize("confidence", [None, True, float("nan"), float("inf"), -0.01, 1.01])
def test_evaluate_many_rejects_the_same_invalid_confidence(confidence):
    client = JevClient(
        batch_transport=lambda *_: {
            "answers": {"q": {"choice": "covered", "confidence": confidence}},
        }
    )
    with pytest.raises(JevError):
        client.evaluate_many({}, {"q": {"criteria": {"covered": "yes", "missing": "no"}}})


@pytest.mark.parametrize("probability", [True, float("nan"), float("inf"), -0.1, 1.1])
def test_choice_distribution_probabilities_are_validated(probability):
    response = {
        "answers": {
            "decision": {
                "choice": "covered",
                "confidence": 0.9,
                "probabilities": {"covered": probability},
            }
        }
    }
    with pytest.raises(JevError):
        JevClient(transport=lambda *_: response).judge("state", ["covered", "missing"])


def test_judge_and_evaluate_many_reject_mock_responses():
    with pytest.raises(JevError):
        JevClient(transport=lambda *_: {"mock": True, "answers": {}}).judge(
            "state", ["covered", "missing"]
        )
    with pytest.raises(JevError):
        JevClient(batch_transport=lambda *_: {"mock": True, "answers": {}}).evaluate_many(
            {}, {"q": {"type": "noul"}}
        )


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        json.dumps({"choice": "covered", "confidence": 0.0}),
        json.dumps({"choice": "invented", "confidence": 1.0}),
        json.dumps({"choice": "covered", "confidence": float("nan")}),
        json.dumps({"choice": "covered", "confidence": 1.01}),
    ],
)
def test_mock_or_invalid_llm_fallback_raises_instead_of_defaulting_to_covered(monkeypatch, content):
    from app.agents.llm import LLMReply
    from app.jev.gates import llm

    monkeypatch.setattr(llm, "chat", lambda *_args, **_kwargs: LLMReply(content, "test", "m", False))
    gate = JevGates(client=JevClient(transport=_dead_transport))
    with pytest.raises(GateUnavailableError):
        gate.coverage_verdict("主体", "没有结论")


def test_mock_llm_fallback_cannot_become_a_success(monkeypatch):
    from app.agents.llm import LLMReply
    from app.jev.gates import llm

    monkeypatch.setattr(
        llm,
        "chat",
        lambda *_args, **_kwargs: LLMReply(
            json.dumps({"choice": "covered", "confidence": 1.0}), "mock", "mock", True
        ),
    )
    gate = JevGates(client=JevClient(transport=_dead_transport))
    with pytest.raises(GateUnavailableError):
        gate.coverage_verdict("主体", "没有结论")


def test_four_gates_shape_with_healthy_jev():
    g = JevGates(client=JevClient(transport=_ok_transport("covered", 0.9)))
    assert g.coverage_verdict("主体要件", "户籍在卷").choice == "covered"
    g2 = JevGates(client=JevClient(transport=_ok_transport("supports", 0.9)))
    assert g2.citation_support("还债", "材料原文").choice == "supports"
    g3 = JevGates(client=JevClient(transport=_ok_transport("high", 0.9)))
    assert g3.severity_score("冒名签约", "合同诈骗").choice == "high"
    g4 = JevGates(client=JevClient(transport=_ok_transport("escalate", 0.9)))
    assert g4.escalate("置信0.4的覆盖判定", "案例A").choice == "escalate"


def test_criteria_carries_substantive_standard():
    """D26 契约 §五：criteria 必须是实质判断标准，禁止占位描述。
    事故根因：占位 criteria 让 Jev 凭先验从严 → 可形式补正的缺口被误判 high。"""
    captured = {}

    def spy_transport(model, prompt, choices, timeout, criteria=None):
        captured["criteria"] = criteria
        captured["prompt"] = prompt
        return {
            "model": "typesafe/jev-1.13",
            "answers": {"decision": {"choice": "low", "confidence": 0.9}},
        }

    g = JevGates(client=JevClient(transport=spy_transport))
    g.severity_score("责任能力材料缺失", "刑法第18条")

    crit = captured["criteria"]
    assert crit is not None, "criteria 未传递到传输层"
    # 三档描述都须含实质标准（长度远超占位式"选项「low」"）
    for k in ("high", "medium", "low"):
        assert k in crit and len(crit[k]) > 15, f"{k} 的 criteria 疑似占位描述"
    # low 档必须写明"可形式补正"这一实务尺度（冲突3 的直接修复）
    assert "形式补正" in crit["low"] or "补充即可" in crit["low"]
    # prompt 须含禁止一律判高的纪律
    assert "一律判 high" in captured["prompt"] or "禁止" in captured["prompt"]


@pytest.mark.parametrize("degraded", [False, True])
def test_coverage_keeps_full_evidence_and_the_same_criteria_on_both_routes(monkeypatch, degraded):
    from app.agents.llm import LLMReply
    from app.jev.gates import CRITERIA_COVERAGE, llm

    observed = {}
    digest = "材料已在卷。" * 180 + "末尾明确记载同一对象数值冲突，解释与核验仍待补充。"

    def transport(model, prompt, choices, timeout, criteria=None):
        observed["jev_prompt"] = prompt
        assert digest in prompt
        assert criteria == CRITERIA_COVERAGE
        if degraded:
            raise TimeoutError("模拟服务不可用")
        return _ok_transport("partial")(model, prompt, choices, timeout, criteria)

    def chat(role, system, user, **kwargs):
        assert role == "auditor"
        observed["fallback_prompt"] = user
        assert digest in user
        assert all(standard in user for standard in CRITERIA_COVERAGE.values())
        return LLMReply(json.dumps({"choice": "partial", "confidence": 0.9}), "test", "test", False)

    monkeypatch.setattr(llm, "chat", chat)
    result = JevGates(client=JevClient(transport=transport)).coverage_verdict("客观结果", digest)
    assert result.choice == "partial" and result.degraded == degraded
    if degraded:
        assert observed["fallback_prompt"].startswith(observed["jev_prompt"])
    else:
        assert "fallback_prompt" not in observed
