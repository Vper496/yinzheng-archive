"""Explicit status for the vector backend placeholder.

No vector search implementation is present. The default remains disabled; an
explicit request to enable it raises instead of silently returning a fake
searcher or pretending a vector fallback is active.
"""
from __future__ import annotations

import os


class VectorBackendDisabledError(RuntimeError):
    """Raised when configuration requests a backend that has no implementation."""


def vector_backend_status() -> dict[str, str | bool]:
    requested = os.environ.get("YINZHENG_VECTOR") == "1"
    return {
        "state": "disabled",
        "activation_requested": requested,
        "reason": "implementation_unavailable" if requested else "not_configured",
    }


def get_vector_backend() -> None:
    """Return no backend while disabled; reject an explicit unsupported request."""
    status = vector_backend_status()
    if status["activation_requested"]:
        raise VectorBackendDisabledError(
            "YINZHENG_VECTOR=1 was requested, but vector search is not implemented; "
            "disable the flag and use BM25"
        )
    return None
