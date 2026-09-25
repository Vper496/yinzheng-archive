"""Jev 四插槽 + 降级路径测试——全部走注入传输，拔网线也要能测（契约 DoD）。

覆盖：①Jev 正常路径；②超时/不可用 → 降级 LLM 且 degraded=True；
③置信度过低 → 降级；④四插槽输出形状与合法性。
"""
import json
import sys

import pytest

sys.path.insert(0, ".")
from app.jev import JevClient, JevGates, JevError
from app.jev.gates import _via_llm


def _ok_transport(choice: str, confidence: float = 0.9):
    def transport(model, prompt, choices, timeout):
        return {"model": "typesafe/jev-1.13-20260917",
                "answers": {"decision": {"type": "choice", "choice": choice,
                                         "probabilities": {choice: confidence},
                                         "confidence": confidence}}}
    return transport


def _dead_transport(model, prompt, choices, timeout):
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
    with pytest.raises(ValueError):
        c.judge("判断覆盖", ["covered", "partial", "missing"])


def test_gate_degrades_on_dead_transport(monkeypatch):
    """降级 DoD：Jev 不可用 → 同插槽走 LLM，degraded=True（拔网线场景）。"""
    g = JevGates(client=JevClient(transport=_dead_transport))
    r = g.coverage_verdict("非法占有目的", "供述称还债；流水仅追踪184000")
    assert r.degraded is True and r.engine == "llm_fallback"
    assert r.choice in ("covered", "partial", "missing")


def test_gate_degrades_on_low_confidence(monkeypatch):
    g = JevGates(client=JevClient(transport=_ok_transport("medium", 0.3)),
                 min_confidence=0.6)
    r = g.severity_score("讯问笔录缺二人签名", "程序规定第202条")
    assert r.degraded is True and r.degrade_reason.startswith("置信度")


def test_four_gates_shape_with_healthy_jev():
    g = JevGates(client=JevClient(transport=_ok_transport("covered", 0.9)))
    assert g.coverage_verdict("主体要件", "户籍在卷").choice == "covered"
    g2 = JevGates(client=JevClient(transport=_ok_transport("supports", 0.9)))
    assert g2.citation_support("还债", "材料原文").choice == "supports"
    g3 = JevGates(client=JevClient(transport=_ok_transport("high", 0.9)))
    assert g3.severity_score("冒名签约", "合同诈骗").choice == "high"
    g4 = JevGates(client=JevClient(transport=_ok_transport("escalate", 0.9)))
    assert g4.escalate("置信0.4的覆盖判定", "案例A").choice == "escalate"
