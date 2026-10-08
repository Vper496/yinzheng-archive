"""Local cross-process OpenRouter scheduling and typed, bounded error recovery."""

from __future__ import annotations

import math
import os
import sqlite3
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import requests

from ..cancellation import check_cancelled
from ..diagnostics import exception_details, log_diagnostic
from .provider import prepare_request, restore_answers, route_settings

URL = "https://openrouter.ai/api/alpha/decisions"
_sessions = threading.local()
_SAFE_USAGE_FIELDS = {
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "input_tokens",
    "output_tokens",
}


@dataclass(frozen=True)
class _HTTPResult:
    payload: Any
    status_code: int
    usage: dict


def _safe_usage(value: Any) -> dict:
    if not isinstance(value, dict):
        return {}
    return {
        key: count
        for key, count in value.items()
        if key in _SAFE_USAGE_FIELDS
        and isinstance(count, int)
        and not isinstance(count, bool)
        and count >= 0
    }


def _notify_attempt(observer: Callable[[dict], None] | None, event: dict) -> None:
    if observer is None:
        return
    try:
        observer(event)
    except Exception:
        # Telemetry must not change a provider result or its failure semantics.
        return


def settings() -> dict:
    return {
        "concurrency": int(os.environ.get("JEV_GLOBAL_CONCURRENCY", "2")),
        "start_interval_s": float(os.environ.get("JEV_START_INTERVAL_S", "0.1")),
        "max_retries": 1,
        "max_retry_delay_s": 2.0,
        "queue_timeout_s": 60.0,
    }


def last_request_observation() -> dict:
    """Return safe timing/count telemetry for the current thread's last request."""
    observation = getattr(_sessions, "last_observation", None)
    return dict(observation) if isinstance(observation, dict) else {}


def error_metadata(response: Any) -> dict:
    cached = getattr(response, "_jev_error_metadata", None)
    if isinstance(cached, dict):
        return {
            key: cached[key]
            for key in ("reason", "limit_source", "error_type", "provider_code")
            if isinstance(cached.get(key), (str, int, float, bool))
        }
    try:
        value = response.json().get("error", {}).get("metadata", {})
    except (ValueError, AttributeError, TypeError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {
        key: value[key]
        for key in ("reason", "limit_source", "error_type", "provider_code")
        if isinstance(value.get(key), (str, int, float, bool))
    }


def transient_error(error: Exception) -> bool:
    response = getattr(error, "response", None)
    if response is None:
        return False
    metadata = error_metadata(response)
    return (
        response.status_code == 429
        or (response.status_code == 529 and os.environ.get("DECISION_PROVIDER") == "aliyun")
        or (
            response.status_code == 402
            and metadata.get("limit_source") == "openrouter_in_flight_budget"
            and metadata.get("reason") == "in_flight_budget_exhausted"
        )
    )


def retry_after(response: Any) -> float | None:
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        seconds = float(value)
    except (ValueError, TypeError):
        try:
            seconds = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


class RequestBudget:
    """All local Yinzheng processes use one budget, even when keys differ."""

    def __init__(
        self,
        path: Path | None = None,
        *,
        concurrency: int = 2,
        interval_s: float = 0.1,
        queue_timeout_s: float = 60.0,
    ):
        if concurrency < 1 or not math.isfinite(interval_s) or interval_s < 0:
            raise ValueError("Invalid Jev scheduling settings")
        self.path = path or Path(tempfile.gettempdir()) / (
            "yinzheng-decision-aliyun-budget-v1.sqlite3"
            if os.environ.get("DECISION_PROVIDER") == "aliyun"
            else "yinzheng-openrouter-budget-v1.sqlite3"
        )
        self.concurrency = concurrency
        self.interval_s = interval_s
        self.queue_timeout_s = queue_timeout_s
        with closing(self._connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS leases (token TEXT PRIMARY KEY, expiry REAL)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS clock (id INTEGER PRIMARY KEY, next_start REAL, cooldown REAL)"
            )
            db.execute("INSERT OR IGNORE INTO clock VALUES (1, 0, 0)")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5)

    def cool_down(self, seconds: float) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE clock SET cooldown=MAX(cooldown, ?) WHERE id=1", (time.time() + seconds,)
            )

    @contextmanager
    def permit(
        self, timeout_s: float, *, deadline_monotonic: float | None = None
    ) -> Iterator[None]:
        token = uuid.uuid4().hex
        deadline = time.monotonic() + self.queue_timeout_s
        if deadline_monotonic is not None:
            deadline = min(deadline, deadline_monotonic)
        while True:
            now = time.time()
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM leases WHERE expiry<=?", (now,))
                count = db.execute("SELECT COUNT(*) FROM leases").fetchone()[0]
                next_start, cooldown = db.execute(
                    "SELECT next_start,cooldown FROM clock"
                ).fetchone()
                if count < self.concurrency and now >= max(next_start, cooldown):
                    # The lease outlives connect/read timeouts, but crash recovery is finite.
                    db.execute(
                        "INSERT INTO leases VALUES (?, ?)", (token, now + 2 * timeout_s + 10)
                    )
                    db.execute("UPDATE clock SET next_start=? WHERE id=1", (now + self.interval_s,))
                    break
            monotonic_now = time.monotonic()
            if monotonic_now >= deadline:
                raise TimeoutError("Jev scheduling queue timed out")
            time.sleep(
                min(
                    0.05,
                    max(0.005, max(next_start, cooldown) - now),
                    deadline - monotonic_now,
                )
            )
        try:
            stopped = threading.Event()

            def renew() -> None:
                while not stopped.wait(1.0):
                    with closing(self._connect()) as db, db:
                        db.execute(
                            "UPDATE leases SET expiry=? WHERE token=?",
                            (time.time() + 2 * timeout_s + 10, token),
                        )

            heartbeat = threading.Thread(target=renew, daemon=True)
            heartbeat.start()
            try:
                yield
            finally:
                stopped.set()
                heartbeat.join(timeout=6)
        finally:
            with closing(self._connect()) as db, db:
                db.execute("DELETE FROM leases WHERE token=?", (token,))


def perform_http(body: dict, timeout_s: float) -> _HTTPResult:
    """One actual HTTP attempt; benchmark instrumentation wraps this boundary."""
    if timeout_s <= 0.002:
        raise requests.ReadTimeout("Jev request deadline expired before HTTP dispatch")
    if not hasattr(_sessions, "session"):
        _sessions.session = requests.Session()
    route = route_settings()
    prepared, adapted = prepare_request(body, route["provider"])
    started = time.monotonic()
    response = _sessions.session.post(
        route["url"],
        headers={
            "Authorization": f"Bearer {os.environ.get(route['key_env'], '')}",
            "HTTP-Referer": "https://yinzheng.local",
            "X-Title": "yinzheng",
        },
        json=prepared,
        timeout=(timeout_s / 2, timeout_s / 2),
        stream=True,
    )
    # Bound response reading as well as connect/read inactivity; an HTTP error
    # body must not bypass the total deadline or grow without a size limit.
    timer = threading.Timer(max(0.001, timeout_s - (time.monotonic() - started)), response.close)
    timer.daemon = True
    timer.start()
    try:
        chunks = []
        response_bytes = 0
        for chunk in response.iter_content(chunk_size=8192):
            if time.monotonic() - started >= timeout_s:
                raise requests.ReadTimeout("Jev response exceeded the request deadline")
            if chunk:
                response_bytes += len(chunk)
                if response_bytes > 1_048_576:
                    raise ValueError("Jev response byte budget exceeded")
                chunks.append(chunk)
        response._content = b"".join(chunks)
        response._content_consumed = True
        response.raise_for_status()
        payload = restore_answers(response.json(), adapted)
    except requests.HTTPError as error:
        try:
            details = response.json().get("error", {}).get("metadata", {})
        except (ValueError, AttributeError, TypeError):
            details = {}
        if isinstance(details, dict):
            response._jev_error_metadata = {
                key: details[key]
                for key in ("reason", "limit_source", "error_type", "provider_code")
                if isinstance(details.get(key), (str, int, float, bool))
            }
        error._jev_http_status = response.status_code
        raise
    except Exception as error:
        error._jev_http_status = response.status_code
        raise
    finally:
        timer.cancel()
        response.close()
    usage = _safe_usage(payload.get("usage")) if isinstance(payload, dict) else {}
    return _HTTPResult(payload, response.status_code, usage)


def post_decisions(
    body: dict,
    timeout_s: float,
    *,
    budget: RequestBudget | None = None,
    send: Callable | None = None,
    observer: Callable[[dict], None] | None = None,
) -> dict:
    config = settings()
    budget = budget or RequestBudget(
        concurrency=config["concurrency"],
        interval_s=config["start_interval_s"],
        queue_timeout_s=config["queue_timeout_s"],
    )
    send = send or perform_http
    if (
        isinstance(timeout_s, bool)
        or not isinstance(timeout_s, (int, float))
        or not math.isfinite(timeout_s)
        or timeout_s <= 0
    ):
        raise TimeoutError("Jev request deadline expired")
    started = time.monotonic()
    deadline = started + float(timeout_s)
    observation = {
        "attempts": 0,
        "retries": 0,
        "queue_wait_s": 0.0,
        "http_elapsed_s": 0.0,
        "elapsed_s": 0.0,
    }
    phase = "deadline"
    queue_started = None
    queue_accounted = True
    try:
        for attempt in range(config["max_retries"] + 1):
            check_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Jev request deadline expired")
            phase = "queue"
            queue_accounted = False
            queue_started = time.monotonic()
            try:
                with budget.permit(remaining, deadline_monotonic=deadline):
                    observation["queue_wait_s"] += time.monotonic() - queue_started
                    queue_accounted = True
                    remaining = deadline - time.monotonic()
                    if remaining <= 0.002:
                        raise TimeoutError("Jev request deadline expired in queue")
                    check_cancelled()
                    phase = "http"
                    observation["attempts"] += 1
                    request_started = time.monotonic()
                    try:
                        try:
                            sent = send(body, remaining)
                        except Exception as error:
                            elapsed = time.monotonic() - request_started
                            response = getattr(error, "response", None)
                            status = getattr(response, "status_code", None)
                            if status is None:
                                status = getattr(error, "_jev_http_status", None)
                            usage = {}
                            if response is not None:
                                try:
                                    usage = _safe_usage(response.json().get("usage"))
                                except (ValueError, AttributeError, TypeError):
                                    pass
                            _notify_attempt(
                                observer,
                                {
                                    "provider": os.environ.get("DECISION_PROVIDER", "openrouter"),
                                    "model": body.get("model") if isinstance(body, dict) else None,
                                    "success": False,
                                    **exception_details(error, phase="http"),
                                    "http_status": status,
                                    "usage": usage,
                                    "elapsed_s": elapsed,
                                    "attempt": observation["attempts"],
                                },
                            )
                            raise
                        elapsed = time.monotonic() - request_started
                        if isinstance(sent, _HTTPResult):
                            payload = sent.payload
                            status = sent.status_code
                            usage = sent.usage
                        else:
                            payload = sent
                            status = None
                            usage = (
                                _safe_usage(payload.get("usage"))
                                if isinstance(payload, dict)
                                else {}
                            )
                        _notify_attempt(
                            observer,
                            {
                                "provider": os.environ.get("DECISION_PROVIDER", "openrouter"),
                                "model": body.get("model") if isinstance(body, dict) else None,
                                "success": True,
                                "http_status": status,
                                "usage": usage,
                                "elapsed_s": elapsed,
                                "attempt": observation["attempts"],
                            },
                        )
                        check_cancelled()
                        return payload
                    finally:
                        observation["http_elapsed_s"] += time.monotonic() - request_started
            except requests.HTTPError as error:
                response = error.response
                if not transient_error(error) or attempt == config["max_retries"]:
                    raise
                delay = retry_after(response)
                if response.status_code == 402 and delay is None:
                    raise
                delay = delay if delay is not None else 0.5 * 2**attempt
                # Respect the provider cooldown but do not wait beyond this call's budget.
                budget.cool_down(delay)
                remaining = deadline - time.monotonic()
                if delay > config["max_retry_delay_s"] or delay >= remaining:
                    raise
                observation["retries"] += 1
                time.sleep(delay)
            except requests.ReadTimeout:
                # A client timeout does not prove the provider has cancelled its work.
                budget.cool_down(min(float(timeout_s), config["max_retry_delay_s"]))
                raise
        raise RuntimeError("Unreachable retry state")
    except Exception as error:
        if not queue_accounted and queue_started is not None:
            observation["queue_wait_s"] += time.monotonic() - queue_started
        observation.update(exception_details(error, phase=phase))
        response = getattr(error, "response", None)
        observation["http_status"] = getattr(
            response, "status_code", getattr(error, "_jev_http_status", None)
        )
        observation["elapsed_s"] = time.monotonic() - started
        log_diagnostic(
            {
                "provider": os.environ.get("DECISION_PROVIDER", "openrouter"),
                "model": body.get("model"),
                "success": False,
                **observation,
            }
        )
        try:
            error.transport_observation = dict(observation)
        except Exception:
            pass
        raise
    finally:
        observation["elapsed_s"] = time.monotonic() - started
        _sessions.last_observation = dict(observation)
