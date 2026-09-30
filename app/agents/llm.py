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
    return json.dumps({"findings": [], "coverage": []}, ensure_ascii=False)


def chat(
    role: str,
    system: str,
    user: str,
    *,
    fixture: dict | None = None,
    json_mode: bool = True,
    force_mock: bool = False,
) -> LLMReply:
    """按角色路由调用大模型（整包版）。Key 缺失或 force_mock → Mock。
    委托 chat_iter 单实现；reply.content 恒为权威全文。"""
    reply: LLMReply | None = None
    for kind, val in chat_iter(
        role, system, user, fixture=fixture, json_mode=json_mode, force_mock=force_mock
    ):
        if kind == "reply":
            reply = val
    assert reply is not None, "chat_iter 必然产出 reply"
    return reply


def chat_iter(
    role: str,
    system: str,
    user: str,
    *,
    fixture: dict | None = None,
    json_mode: bool = True,
    force_mock: bool = False,
):
    """流式版 chat（D22 真流式）：逐步 yield ("delta", 文本增量)，最后 yield ("reply", LLMReply)。

    真实调用在模型生成过程中持续吐增量——消费方（builder.build_stream）据此
    逐条抽出候选结论、即到即审，事件随生成实时外发，而不是憋完整包再爆发。
    网络重试时先 yield ("reset", None)：增量消费方应清空已累积状态防重复。
    """
    route: ModelRoute = MODEL_ROUTES[role]
    key = os.environ.get(route.api_env)

    if not key or force_mock:
        content = _mock_reply(role, user, fixture)
        yield ("delta", content)
        yield ("reply", LLMReply(content=content, provider="mock", model="mock-1", mock=True))
        return

    # 真实调用：OpenAI 兼容 REST（智谱/DeepSeek 均兼容）
    import requests  # 延迟导入，Mock 模式零依赖

    endpoints = {
        "zhipu": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "deepseek": "https://api.deepseek.com/chat/completions",
    }
    payload = {
        "model": route.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": route.temperature,
        # 思考型 flash（glm-5.3-flash 默认带思考链）+大 JSON：默认 max_tokens(1024)必截断
        "max_tokens": 16384,
        "stream": True,  # 流式：字节持续到达，超时语义可靠且进度可见
        # glm-5.3 系始终思考：low 档防思考链吃光 max_tokens（实测 trivial 任务 102→4 tokens）
        **(
            {"reasoning_effort": route.reasoning_effort}
            if route.provider == "zhipu" and route.reasoning_effort
            else {}
        ),
        **({"response_format": {"type": "json_object"}} if json_mode else {}),
    }
    # 生成大 JSON 全程可达数分钟（案例实测端到端 8~17 分钟）；读超时=字节间隔上限
    last_err: Exception | None = None
    for attempt in (1, 2):
        try:
            collected: list[str] = []
            with requests.post(
                endpoints[route.provider],
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
                stream=True,
                timeout=(15, 300),  # 读超时=相邻字节间隔上限（大卷宗生成 >1000s 实测）
            ) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines(decode_unicode=True):
                    if not line or not line.startswith("data:"):
                        continue
                    data = line.removeprefix("data:").strip()
                    if data == "[DONE]":
                        break
                    try:
                        delta = json.loads(data)["choices"][0]["delta"]
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue
                    piece = delta.get("content") or ""
                    if piece:
                        collected.append(piece)
                        yield ("delta", piece)
            content = "".join(collected).strip()
            if not content:
                raise RuntimeError("流式返回空 content（思考链耗尽或截断，检查 max_tokens）")
            yield (
                "reply",
                LLMReply(content=content, provider=route.provider, model=route.model, mock=False),
            )
            return
        except (
            requests.Timeout,
            requests.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
        ) as e:
            last_err = e
            print(
                f"[llm] {route.provider} 第{attempt}次超时/断连，{'重试' if attempt == 1 else '放弃'}",
                flush=True,
            )
            if attempt == 1:
                yield ("reset", None)  # 通知增量消费方清空状态，防重试导致重复候选
    raise RuntimeError(f"LLM 调用重试后仍失败（{route.provider}/{route.model}）") from last_err
