"""印证 · API 启动入口：python -m app.api（默认 127.0.0.1:8000）。"""
from __future__ import annotations

import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.api.app:app",
                host=os.environ.get("YINZHENG_HOST", "127.0.0.1"),
                port=int(os.environ.get("YINZHENG_PORT", "8000")),
                workers=1)
