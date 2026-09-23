"""印证 · 配置中心 — 模型路由、阈值、AI 申报信息源。

设计文档 §4.4：GLM-5.3-Flash（Builder）+ DeepSeek-4.1-Flash（Auditor）异构交叉审计
+ 旗舰升级路由（Adjudicator/文书，低量高值）。
规则要求设计文档标明模型名/版本与 AI 代码占比——本文件即申报数据源，
export_disclosure() 供 P3 一键导出。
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
    reasoning_effort: str | None = None  # 智谱思考档：low/high/max（glm-5.3 系始终思考，low≈快速）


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
    "auditor":     ModelRoute("auditor",     "deepseek", "deepseek-flash",    "DEEPSEEK_API_KEY", 0.0),
    "adjudicator": ModelRoute("adjudicator", "zhipu",    "glm-5.3",         "ZHIPU_API_KEY",    0.3, "low"),
    "document":    ModelRoute("document",    "deepseek", "deepseek-4.1",    "DEEPSEEK_API_KEY", 0.4),
}

# 双厂商标识（异构交叉审计的申报口径）
CROSS_AUDIT_VENDORS = ("zhipu", "deepseek")

# Auditor 拦截与置信度阈值
LOCATE_EXACT_MIN_SCORE = 0.92   # 字符串精确路：归一化相似度下限
LOCATE_VECTOR_MIN_SCORE = 0.60  # 向量兜底路：余弦相似度下限（BGE 接入后生效）
CONFIDENCE_ESCALATE = 0.55      # 低于此置信度 → 升级旗舰档复审
INTERCEPT_ON_UNGROUNDED = True  # 定位失败即拦截（设计书 §4.2 硬规则）

# 路径
DATA_DIR = os.environ.get("YINZHENG_DATA", "data")
RULES_PATH = os.path.join(DATA_DIR, "standards", "element_rules.yaml")


def llm_ready() -> dict[str, bool]:
    """各角色 API Key 是否就绪；未就绪的角色走 Mock（框架联调用）。"""
    return {role: bool(os.environ.get(r.api_env)) for role, r in MODEL_ROUTES.items()}


def export_disclosure() -> dict:
    """P3 设计文档"AI 使用申报"数据源：模型清单 + 异构审计声明。"""
    return {
        "models": [
            {"role": r.role, "provider": r.provider, "model": r.model}
            for r in MODEL_ROUTES.values()
        ],
        "cross_model_verification": {
            "builder_provider": MODEL_ROUTES["builder"].provider,
            "auditor_provider": MODEL_ROUTES["auditor"].provider,
            "heterogeneous": MODEL_ROUTES["builder"].provider != MODEL_ROUTES["auditor"].provider,
        },
        "note": "AI 辅助编程占比由 git 仓库统计得出，P3 定版时回填",
    }
