"""印证 · app/api —— FastAPI 路由与 SSE（契约 docs/contracts/api-contract.md）。"""
from .app import app, create_app  # noqa: F401  （uvicorn app.api.app:app）

__all__ = ["app", "create_app"]
