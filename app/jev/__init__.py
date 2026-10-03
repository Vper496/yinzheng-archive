"""印证 · Jev 可选语义路由与旧判断门兼容接口。

模块结构：
- client.py / transport.py：严格答案校验、可注入传输和请求时限。
- context_router.py：主链按案共用的有界路由，失败保留原文材料。
- gates.py：旧四插槽及其内联降级兼容接口，不在当前主案审链调用。

OPENROUTER_API_KEY 只启用可选路由请求；配置存在不代表模型可达或判断已审核。
"""

from .client import JevClient, JevError, JevResult
from .gates import MIN_CONFIDENCE, GateResult, JevGates

__all__ = ["JevClient", "JevError", "JevResult", "JevGates", "GateResult", "MIN_CONFIDENCE"]
