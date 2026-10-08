"""Element retry must recover unsupported gaps without weakening grounding or budgets."""
import json
import pytest
from app.agents import functional_builder as fb
from tests.test_functional_builder import MATERIALS, RULES, Gates, _chat, _reply

pytestmark = pytest.mark.usefixtures('retain_context_routes')


def invalid_gap(payload):
    return {'findings': [{'type': 'gap', 'statement': '在已检索范围内未发现记录',
                         'rule_ref': payload['rule_ref'], 'fact_ids': ['f0']}],
            'analysis': {'fact_ids': ['f0'], 'note': '已有登记'}}


def test_unsupported_gap_retries_same_facts_and_recovers_full_element_analysis():
    requests = []
    def chat(role, system, user, **kwargs):
        payload = json.loads(user)
        if system == fb.ELEMENT_SYSTEM:
            requests.append(payload)
            if len(requests) == 1:
                return _reply(invalid_gap(payload))
            assert '没有这种事实时findings必须为空数组' in payload['repair_instruction']
        return _chat(role, system, user)

    findings, drafts, events, meta = fb.build(MATERIALS, RULES, 'crime234', 'T', ['L-T-1'], chat_fn=chat, gates=Gates())
    assert len(requests) == 2
    assert requests[0] == {k: v for k, v in requests[1].items() if k != 'repair_instruction'}
    assert all(f['kind'] != 'unresolved' for f in requests[1]['facts'])
    assert len(drafts) == 1 and drafts[0]['element_id'] == 'elm3'
    assert all(f.type != 'gap' for f in findings)
    calls = [r for r in meta['model_calls'] if r['phase'] == 'element:elm3']
    assert [r['status'] for r in calls] == ['failed', 'validated']
    assert calls[-1]['repair_attempt'] == 1
    assert calls[0]['error_reason'] == 'Gap drafts require an explicit unresolved source fact'
    assert any(e['payload'].get('repair_attempt') == 1 for e in events)


def test_second_unsupported_gap_remains_incomplete_instead_of_being_dropped():
    requests = []
    def chat(role, system, user, **kwargs):
        payload = json.loads(user)
        if system == fb.ELEMENT_SYSTEM:
            requests.append(payload)
            return _reply(invalid_gap(payload))
        return _chat(role, system, user)
    with pytest.raises(fb.BuilderIncompleteError) as error:
        fb.build(MATERIALS, RULES, 'crime234', 'T', ['L-T-1'], chat_fn=chat, gates=Gates())
    assert len(requests) == 2
    assert error.value.phase == 'element:elm3'
    assert error.value.checkpoint['status'] == 'incomplete'
    assert error.value.checkpoint['coverage_drafts'] == []


def test_element_repair_cannot_bypass_original_call_budget():
    _, _, _, baseline = fb.build(MATERIALS, RULES, 'crime234', 'T', ['L-T-1'], chat_fn=_chat, gates=Gates())
    requests = []
    def chat(role, system, user, **kwargs):
        if system == fb.ELEMENT_SYSTEM:
            payload = json.loads(user)
            requests.append(payload)
            return _reply(invalid_gap(payload))
        return _chat(role, system, user)
    with pytest.raises(fb.BuilderIncompleteError) as error:
        fb.build(MATERIALS, RULES, 'crime234', 'T', ['L-T-1'], chat_fn=chat, gates=Gates(), budget=fb.BuilderBudget(model_calls=len(baseline['model_calls'])))
    assert len(requests) == 1
    assert error.value.reason_code == 'model_calls'
