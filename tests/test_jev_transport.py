"""Recovery distinguishes transient budget pressure from permanent billing errors."""

import json
import subprocess
import sys
import time
from contextlib import contextmanager

import pytest
import requests

from app.jev.transport import RequestBudget, error_metadata, post_decisions, retry_after
from app.cancellation import ReviewCancelled, cancellation_scope


def test_cancel_before_decision_send_and_after_failure_prevents_paid_retry():
    import threading

    cancelled = threading.Event()
    budget = Budget()
    calls = []

    def send(body, timeout):
        calls.append(body)
        cancelled.set()
        raise failure(402, temporary=True, header="0.01")

    with cancellation_scope(cancelled.is_set):
        with pytest.raises(ReviewCancelled):
            post_decisions({"model": "test"}, 2, budget=budget, send=send)
        assert len(calls) == 1
        assert not budget.held
        with pytest.raises(ReviewCancelled):
            post_decisions({"model": "test"}, 2, budget=budget, send=send)
        assert len(calls) == 1


def test_http_response_size_limit_rejects_body_and_closes_transport(monkeypatch):
    from app.jev import transport

    class Response:
        status_code = 200
        closed = False

        def iter_content(self, chunk_size):
            yield b"x" * 1_048_577

        def close(self):
            self.closed = True

        def raise_for_status(self):
            raise AssertionError("oversized body must stop before result processing")

    class Session:
        def post(self, *_args, **_kwargs):
            return response

    response = Response()
    monkeypatch.setattr(transport._sessions, "session", Session(), raising=False)
    with pytest.raises(ValueError, match="byte budget"):
        transport.perform_http({"model": "test"}, 1.0)
    assert response.closed


def failure(status, *, temporary=False, header=None):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(
        {
            "error": {
                "metadata": {
                    "reason": "in_flight_budget_exhausted" if temporary else "balance",
                    "limit_source": "openrouter_in_flight_budget"
                    if temporary
                    else "openrouter_credits",
                    "private": "not logged",
                }
            }
        }
    ).encode()
    if header is not None:
        response.headers["Retry-After"] = header
    return requests.HTTPError(response=response)


class Budget:
    def __init__(self):
        self.held = False
        self.delays = []
        self.permits = []

    @contextmanager
    def permit(self, timeout, *, deadline_monotonic=None):
        assert not self.held
        self.permits.append((timeout, deadline_monotonic))
        self.held = True
        try:
            yield
        finally:
            self.held = False

    def cool_down(self, seconds):
        assert not self.held
        self.delays.append(seconds)


def test_temporary_402_releases_permit_and_respects_retry_after():
    budget = Budget()
    calls = []
    observations = []

    def send(body, timeout):
        calls.append(timeout)
        assert budget.held
        if len(calls) == 1:
            raise failure(402, temporary=True, header="0.01")
        return {
            "answers": {},
            "usage": {"prompt_tokens": 2, "total_tokens": 3, "private": "omit"},
        }

    result = post_decisions(
        {"model": "test-model", "prompt": "private"},
        2,
        budget=budget,
        send=send,
        observer=observations.append,
    )
    assert result["answers"] == {}
    assert len(calls) == 2 and calls[0] <= 2 and calls[1] < calls[0]
    assert budget.delays == [0.01]
    assert len(budget.permits) == 2
    assert budget.permits[0][1] == budget.permits[1][1]
    assert [item["success"] for item in observations] == [False, True]
    assert [item["http_status"] for item in observations] == [402, None]
    assert [item["attempt"] for item in observations] == [1, 2]
    assert all(item["provider"] == "openrouter" for item in observations)
    assert all(item["model"] == "test-model" for item in observations)
    assert observations[0]["usage"] == {}
    assert observations[1]["usage"] == {"prompt_tokens": 2, "total_tokens": 3}
    assert all(item["elapsed_s"] >= 0 for item in observations)
    assert "private" not in json.dumps(observations)


@pytest.mark.parametrize(
    "status,temporary,header", [(402, False, "1"), (402, True, None), (401, False, None)]
)
def test_nonretryable_failure_makes_one_attempt(status, temporary, header):
    calls = []

    def send(*_):
        calls.append(1)
        raise failure(status, temporary=temporary, header=header)

    with pytest.raises(requests.HTTPError):
        post_decisions({}, 2, budget=Budget(), send=send)
    assert calls == [1]


def test_429_backoff_is_bounded_and_timeout_is_not_retried():
    budget = Budget()
    calls = []

    def send(*_):
        calls.append(1)
        raise failure(429)

    with pytest.raises(requests.HTTPError):
        post_decisions({}, 2, budget=budget, send=send)
    assert len(calls) == 2 and budget.delays == [0.5]
    timeout_calls = []

    def timeout(*_):
        timeout_calls.append(1)
        raise requests.ReadTimeout()

    with pytest.raises(requests.ReadTimeout):
        post_decisions({}, 2, budget=budget, send=timeout)
    assert timeout_calls == [1]


def test_retry_wait_cannot_outlive_the_call_deadline():
    budget = Budget()
    calls = []

    def send(*_):
        calls.append(1)
        raise failure(429)

    with pytest.raises(requests.HTTPError):
        post_decisions({}, 0.05, budget=budget, send=send)
    assert calls == [1]
    assert len(budget.permits) == 1
    assert budget.permits[0][1] is not None


def test_safe_metadata_and_invalid_retry_after():
    response = failure(402, temporary=True, header="nan").response
    assert error_metadata(response) == {
        "reason": "in_flight_budget_exhausted",
        "limit_source": "openrouter_in_flight_budget",
    }
    assert retry_after(response) is None


def test_expired_lease_recovers_and_normal_exit_releases(tmp_path):
    budget = RequestBudget(tmp_path / "leases.sqlite", concurrency=1, interval_s=0)
    with budget._connect() as db:
        db.execute("INSERT INTO leases VALUES ('crashed', ?)", (time.time() - 1,))
    with budget.permit(2):
        with budget._connect() as db:
            assert db.execute("SELECT COUNT(*) FROM leases").fetchone()[0] == 1
    with budget._connect() as db:
        assert db.execute("SELECT COUNT(*) FROM leases").fetchone()[0] == 0


def test_global_concurrency_is_shared_across_processes(tmp_path):
    path = tmp_path / "global.sqlite"
    RequestBudget(path, concurrency=2, interval_s=0)
    source = """
import json,sys,time
from pathlib import Path
from app.jev.transport import RequestBudget
budget=RequestBudget(Path(sys.argv[1]),concurrency=2,interval_s=0)
with budget.permit(2):
    start=time.time()
    time.sleep(0.15)
    end=time.time()
print(json.dumps([start,end]))
"""
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", source, str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for _ in range(4)
    ]
    edges = []
    for process in processes:
        output, errors = process.communicate(timeout=15)
        assert process.returncode == 0, errors
        start, end = json.loads(output)
        edges.extend([(start, 1), (end, -1)])
    active = 0
    for _, delta in sorted(edges):
        active += delta
        assert active <= 2


def test_cooldown_is_enforced_by_another_budget_instance(tmp_path):
    path = tmp_path / "cooldown.sqlite"
    first = RequestBudget(path, interval_s=0)
    other = RequestBudget(path, interval_s=0)
    first.cool_down(0.08)
    begun = time.monotonic()
    with other.permit(2):
        assert time.monotonic() - begun >= 0.06


def test_full_queue_times_out_without_stealing_a_live_lease(tmp_path):
    budget = RequestBudget(
        tmp_path / "queue.sqlite", concurrency=1, interval_s=0, queue_timeout_s=0.05
    )
    with budget.permit(2):
        with pytest.raises(TimeoutError, match="scheduling queue"):
            with budget.permit(2):
                pytest.fail("The active lease must not be stolen")


def test_failure_diagnostics_keep_read_timeout_type_without_secret_text():
    events = []

    def send(body, timeout):
        raise requests.ReadTimeout("Bearer PRIVATE_KEY request_body=PRIVATE_MATERIAL")

    with pytest.raises(requests.ReadTimeout) as caught:
        post_decisions({"model": "test"}, 2, budget=Budget(), send=send, observer=events.append)
    assert events[0]["exception_type"] == "ReadTimeout"
    assert events[0]["error_reason"] == "read_timeout"
    assert caught.value.transport_observation["attempts"] == 1
    assert "PRIVATE" not in json.dumps(events + [caught.value.transport_observation])


def test_queue_failure_diagnostics_account_wait_without_http(tmp_path):
    budget = RequestBudget(tmp_path / "diagnostic.sqlite", interval_s=0)
    budget.cool_down(1)

    def send(body, timeout):
        pytest.fail("Queued request must never reach HTTP")

    with pytest.raises(TimeoutError) as caught:
        post_decisions({"model": "test"}, 0.05, budget=budget, send=send)
    observed = caught.value.transport_observation
    assert observed["attempts"] == 0
    assert observed["failure_phase"] == "queue"
    assert observed["error_reason"] == "queue_timeout"
    assert observed["queue_wait_s"] >= 0.04
