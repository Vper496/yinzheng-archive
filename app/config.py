"""印证 · 配置中心 — 模型路由、配置就绪状态与 AI 申报信息源。

本模块只报告角色路由和本地 Key 配置，不探测厂商连通性，也不宣称模型输出已被
独立验证。案审真实运行要求 Builder 与 Auditor；文书生成使用独立的 document 角色。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ModelRoute:
    role: str            # builder / auditor / adjudicator / document
    provider: str        # zhipu / deepseek / mock
    model: str           # 厂商模型名+版本（申报用）
    api_env: str         # 环境变量名（key 不入库）
    temperature: float = 0.2
    reasoning_effort: str | None = None  # 显式思考强度，避免厂商默认 high 耗尽输出预算


def _load_env_file() -> None:
    """项目根 .env 读进 os.environ（已设置的不再覆盖）。零依赖版 dotenv——
    key 只落 .env（gitignore 保护），代码里永远只读环境变量（红线4）。"""
    env_path = Path(__file__).resolve().parents[1] / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_env_file()


# 模型路由表（设计书 §4.4 定稿，改动须同步设计文档）
MODEL_ROUTES: dict[str, ModelRoute] = {
    # 异构交叉审计：Builder 与 Auditor 必须不同厂商基座
    "builder":     ModelRoute("builder",     "zhipu",    "glm-5.3-flash",   "ZHIPU_API_KEY",    0.2, "low"),
    "auditor":     ModelRoute("auditor",     "deepseek", "deepseek-flash",    "DEEPSEEK_API_KEY", 0.0, "low"),
    "adjudicator": ModelRoute("adjudicator", "zhipu",    "glm-5.3",         "ZHIPU_API_KEY",    0.3, "low"),
    "document":    ModelRoute("document",    "deepseek", "deepseek-4.1",    "DEEPSEEK_API_KEY", 0.4),
}

# 来源、语义与覆盖审核共用；思考与 JSON 正文共享此额度，仍拒绝截断回复。
AUDITOR_MAX_TOKENS = 32_768

# 双厂商标识（异构交叉审计的申报口径）
CROSS_AUDIT_VENDORS = ("zhipu", "deepseek")
REVIEW_REQUIRED_ROLES = ("builder", "auditor")
DOCUMENT_ROLE = "document"

# 定位参数。向量阈值目前未由本地向量后端使用。
LOCATE_EXACT_MIN_SCORE = 0.92   # 候选相似路的归一化相似度下限；逐字 verified 不由该阈值决定
LOCATE_VECTOR_MIN_SCORE = 0.60  # 向量兜底候选路阈值（当前未启用）
INTERCEPT_ON_UNGROUNDED = True  # 定位失败即拦截（设计书 §4.2 硬规则）

# 路径
DATA_DIR = os.environ.get("YINZHENG_DATA", "data")
RULES_PATH = os.path.join(DATA_DIR, "standards", "element_rules.yaml")


def llm_ready() -> dict[str, bool]:
    """报告各角色的 API Key 是否已配置；不检查网络、余额、权限或模型可用性。"""
    return {role: bool(os.environ.get(r.api_env)) for role, r in MODEL_ROUTES.items()}


def model_readiness() -> dict[str, object]:
    """Separate real case-review readiness from the independently routed document role."""
    configured = llm_ready()
    review_configured = {
        role: configured.get(role, False) for role in REVIEW_REQUIRED_ROLES
    }
    return {
        "review_required_roles": list(REVIEW_REQUIRED_ROLES),
        "review_configured": review_configured,
        "review_ready_for_real": all(review_configured.values()),
        "document_required_role": DOCUMENT_ROLE,
        "document_ready": configured.get(DOCUMENT_ROLE, False),
        "reachability": "not_checked",
    }


def export_disclosure() -> dict:
    """Return configured route metadata without claiming independent legal verification."""
    from .jev.provider import route_settings

    decision = route_settings()
    builder = MODEL_ROUTES["builder"]
    auditor = MODEL_ROUTES["auditor"]
    return {
        "models": [
            {"role": r.role, "provider": r.provider, "model": r.model}
            for r in MODEL_ROUTES.values()
        ],
        "decision_model": {"provider": decision["provider"], "model": decision["model"], "configured": bool(os.environ.get(decision["key_env"])), "reachability": "not_checked"},
        "readiness": model_readiness(),
        "review_model_routing": {
            "builder_provider": builder.provider,
            "auditor_provider": auditor.provider,
            "providers_differ": builder.provider != auditor.provider,
            "independent_legal_verification": False,
        },
        "role_usage": {
            "builder": "案审事实与候选问题提取",
            "auditor": "案审结构/逐项复核与覆盖审核调用",
            "adjudicator": "当前由代码执行确定性去重与排序，未调用独立模型路由",
            "document": "选择卷宗来源素材 ID 并组装逐字节录草稿；其 Key 状态不决定案审真实模式就绪",
        },
        "note": (
            "Key 状态仅表示本地配置；reachability 未探测。模型角色与异厂路由不等于"
            "事实正确、法律审核或独立结论。AI 代码占比待依据 AI 使用台账与版本记录人工统计并填写。"
        ),
    }
