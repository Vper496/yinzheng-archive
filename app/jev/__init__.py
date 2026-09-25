"""印证 · Jev 判断门与降级 — System 1 判断 + System 2 推理（契约 §jev-interface）。

模块结构：
- client.py   JevClient（OpenRouter 通道，传输可注入，超时 2s）
- gates.py    四插槽（coverage_verdict / citation_support / severity_score / escalate）
              每插槽自带 LLM 降级（degraded=True → 前端 jev_degraded 事件）
- fallback.py 降级路由辅助（现状：降级目标由 gates 内联 llm.chat 承担）

所有权：毕鑫（运行与校准）；实现=刘政线（2026-09-25，按契约 v0.1 全量落地，
OPENROUTER_API_KEY 配置即活，测试全走注入传输不依赖 key）。
"""
from .client import JevClient, JevError, JevResult
from .gates import JevGates, GateResult, MIN_CONFIDENCE

__all__ = ["JevClient", "JevError", "JevResult", "JevGates", "GateResult",
           "MIN_CONFIDENCE"]
