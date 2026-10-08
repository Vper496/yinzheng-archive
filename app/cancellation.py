"""Cooperative cancellation at safe boundaries; never abandon an in-flight HTTP call."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_check: ContextVar[Callable[[], bool] | None] = ContextVar(
    "review_cancellation_check", default=None
)


class ReviewCancelled(BaseException):
    """Bypass provider/parser recovery; cancellation must not trigger paid retries."""


def check_cancelled() -> None:
    check = _check.get()
    if check is not None and check():
        raise ReviewCancelled()


@contextmanager
def cancellation_scope(check: Callable[[], bool]) -> Iterator[None]:
    token = _check.set(check)
    try:
        yield
    finally:
        _check.reset(token)
