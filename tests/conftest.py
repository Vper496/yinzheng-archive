"""Explicit offline transport for legacy specialist tests."""

from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def offline_jev_batch_transport(monkeypatch):
    from app.jev import client

    def unavailable(*args, **kwargs):
        raise RuntimeError("Live Jev batch calls are disabled in unit tests")

    monkeypatch.setattr(client, "_openrouter_batch_transport", unavailable)


@pytest.fixture
def retain_context_routes(monkeypatch):
    from app.jev.client import JevClient

    def evaluate_many(self, state, questions):
        return {key: SimpleNamespace(noul=1.0, engine="test-jev") for key in questions}

    monkeypatch.setattr(JevClient, "evaluate_many", evaluate_many)
