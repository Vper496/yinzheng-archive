"""印证 · LLM 路由 — Mock/真实双模。

无 API Key 时自动走 Mock（框架联调与测试）；
Key 就绪后零代码切换：同一接口，OpenAI 兼容 REST。
审计要求：每次真实调用记录 provider/model/版本（进 AuditRecord）。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

from ..config import MODEL_ROUTES, ModelRoute


@dataclass
class LLMReply:
    content: str
    provider: str
    model: str
    mock: bool


def _mock_reply(role: str, prompt: str, fixture: dict[str, Any] | None) -> str:
    """Mock 模式：返回与角色匹配的固定样例（联调与测试专用，不产生业务判断）。"""
    if fixture and role in fixture:
        return json.dumps(fixture[role], ensure_ascii=False)
    return json.dumps({"conclusions": [], "coverage": []}, ensure_ascii=False)


def chat(role: str, system: str, user: str, *, fixture: dict | None = None,
         json_mode: bool = True) -> LLMReply:
    """按角色路由调用大模型。Key 缺失 → Mock。"""
    route: ModelRoute = MODEL_ROUTES[role]
    key = os.environ.get(route.api_env)

    if not key:
        return LLMReply(content=_mock_reply(role, user, fixture),
                        provider="mock", model="mock-1", mock=True)

    # 真实调用：OpenAI 兼容 REST（智谱/DeepSeek 均兼容）。P1 接入时启用。
    import requests  # 延迟导入，Mock 模式零依赖
    endpoints = {
        "zhipu": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "deepseek": "https://api.deepseek.com/chat/completions",
    }
    resp = requests.post(
        endpoints[route.provider],
        headers={"Authorization": f"Bearer {key}"},
        json={
            "model": route.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": route.temperature,
            **({"response_format": {"type": "json_object"}} if json_mode else {}),
        },
        timeout=120,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    return LLMReply(content=content, provider=route.provider, model=route.model, mock=False)
