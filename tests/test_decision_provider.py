import json
from types import SimpleNamespace

import pytest

from app.jev import transport
from app.jev.client import JevClient
from app.jev.context_router import NOUL_CRITERIA, ContextRouter, RoutingPolicy
from app.jev.provider import prepare_request, restore_answers, route_settings


def body():
    return {
        "model": "decision-model-preview",
        "state": {
            "passage": {"id": "f", "content": "收到100元"},
            "focuses": [{"condition": "收款金额"}],
        },
        "questions": {
            "q0": {
                "type": "noul",
                "instructions": "Does passage.content address focuses[0].condition?",
                "criteria": NOUL_CRITERIA,
            }
        },
    }


def test_explicit_choice_adapter_keeps_source_and_original_request():
    original = body()
    before = json.dumps(original)
    prepared, adapted = prepare_request(original, "aliyun")
    assert json.dumps(original) == before
    assert prepared["state"] == {"passage": original["state"]["passage"]}
    question = prepared["questions"]["q0"]
    assert "收款金额" in question["instructions"]
    assert "focuses[0]" not in question["instructions"]
    assert question["type"] == "choice"
    assert set(question["criteria"]) == {"related", "unrelated"}
    raw = {
        "answers": {
            "q0": {
                "choice": "unrelated",
                "probabilities": {"related": 0.05, "unrelated": 0.95},
                "confidence": 0.9,
            }
        }
    }
    restored = restore_answers(raw, adapted)
    assert restored["answers"]["q0"]["noul"] == 0.05
    assert restored["answers"]["q0"]["decision_confidence"] == 0.9
    assert "noul" not in raw["answers"]["q0"]


@pytest.mark.parametrize(
    "probabilities",
    [
        None,
        {"related": 0.1},
        {"related": 0.1, "unrelated": 0.5},
        {"related": float("nan"), "unrelated": 0.5},
        {"related": True, "unrelated": 0},
    ],
)
def test_adapter_rejects_invalid_probability_distributions(probabilities):
    with pytest.raises(ValueError):
        restore_answers(
            {
                "answers": {
                    "q": {"choice": "unrelated", "confidence": 0.9, "probabilities": probabilities}
                }
            },
            {"q"},
        )


def test_provider_selects_workspace_credentials_and_keeps_old_path(monkeypatch):
    monkeypatch.setenv("DECISION_PROVIDER", "aliyun")
    monkeypatch.setenv("ALIYUN_DECISION_WORKSPACE_ID", "ws-test123")
    route = route_settings()
    assert route["key_env"] == "ALIYUN_DECISION_API_KEY"
    assert route["url"].startswith("https://ws-test123.cn-beijing.")
    client = JevClient()
    assert client.provider == "aliyun" and client.model == "decision-model-preview"
    router = ContextRouter(client=client)
    assert router.policy.workers == 2
    assert router.policy.max_calls == 48 and router.policy.focuses_per_request == 12
    monkeypatch.setenv("DECISION_PROVIDER", "openrouter")
    assert route_settings()["key_env"] == "OPENROUTER_API_KEY"


def test_aliyun_http_uses_correct_key_endpoint_and_restores_answers(monkeypatch):
    monkeypatch.setenv("DECISION_PROVIDER", "aliyun")
    monkeypatch.setenv("ALIYUN_DECISION_WORKSPACE_ID", "ws-test123")
    monkeypatch.setenv("ALIYUN_DECISION_API_KEY", "private-aliyun")
    monkeypatch.setenv("OPENROUTER_API_KEY", "private-old")
    raw = {
        "answers": {
            "q0": {
                "choice": "related",
                "confidence": 0.9,
                "probabilities": {"related": 0.95, "unrelated": 0.05},
            }
        }
    }

    class Response:
        status_code = 200

        def iter_content(self, chunk_size):
            yield json.dumps(raw).encode()

        def close(self):
            pass

        def raise_for_status(self):
            pass

        def json(self):
            return raw

    class Session:
        def post(self, url, **kwargs):
            assert "ws-test123.cn-beijing" in url
            assert kwargs["headers"]["Authorization"] == "Bearer private-aliyun"
            assert kwargs["json"]["questions"]["q0"]["type"] == "choice"
            return Response()

    monkeypatch.setattr(transport._sessions, "session", Session(), raising=False)
    assert transport.perform_http(body(), 2).payload["answers"]["q0"]["noul"] == 0.95


def test_low_confidence_negative_is_retained_even_after_cache_hit():
    class Client:
        model = "decision-model-preview"
        provider = "aliyun"
        timeout_s = 2

        def evaluate_many(self, state, questions, **kwargs):
            return {
                q: SimpleNamespace(
                    noul=0.01,
                    engine="decision(aliyun/test)",
                    provider="aliyun",
                    model=self.model,
                    request_attempts=1,
                    request_latency_s=0.1,
                    raw={"decision_confidence": 0.1},
                )
                for q in questions
            }

    router = ContextRouter(client=Client(), policy=RoutingPolicy(full_context_max_items=0))
    request = body()
    for _ in range(2):
        outcome = router._evaluate(request["state"], request["questions"], "focus")
        assert outcome["choice"] == "uncertain"
        assert outcome["reason"] == "decision_low_confidence"
        assert outcome["probabilities"]["q0"] == 0.01
