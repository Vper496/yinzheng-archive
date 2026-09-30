"""A broken stream must restart without retaining its partial response."""

import json

import requests

from app.agents import llm
from app.config import MODEL_ROUTES


def test_premature_stream_end_retries_and_resets_partial_content(monkeypatch):
    monkeypatch.setenv(MODEL_ROUTES["auditor"].api_env, "local-test-only")
    attempts = []

    class Response:
        def __init__(self, broken):
            self.broken = broken

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def raise_for_status(self):
            pass

        def iter_lines(self, **_kwargs):
            content = "unfinished first reply" if self.broken else '{"findings":[]}'
            yield "data: " + json.dumps({"choices": [{"delta": {"content": content}}]})
            if self.broken:
                raise requests.exceptions.ChunkedEncodingError("Response ended prematurely")
            yield "data: [DONE]"

    def post(*_args, **_kwargs):
        attempts.append(True)
        return Response(broken=len(attempts) == 1)

    monkeypatch.setattr(requests, "post", post)
    events = list(llm.chat_iter("auditor", "task", "input"))
    assert len(attempts) == 2
    assert [kind for kind, _ in events] == ["delta", "reset", "delta", "reply"]
    reply = events[-1][1]
    assert reply.content == '{"findings":[]}'
    assert not reply.mock
    assert "unfinished" not in reply.content
