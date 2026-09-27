"""评测结果归档（追加式）——评测结果不是"唯一真值文件"，而是逐次留档的证据。

问题背景（AgentA 复审 #5）：评测脚本此前把结果写死在同一路径
（tests/evals/variance_results.json、ab_injection_results.json），
后一次运行会**静默覆盖**前一次——不同口径（提示词版本、是否注入、模型路由）
的结果互相顶替，答辩时无法证明"报的是哪一次、什么条件下跑的"。

纪律（本模块强制）：
  ① 一次运行 = 一个文件，文件名带时间戳与提示词版本，**永不覆盖**（重名自动加序号）；
  ② 每个结果文件内嵌 `_meta`：生成时间 / git 提交 / 提示词版本 / 案例与轮次 / 模型路由；
  ③ 结果集只增不改——口径调整就再跑一次，历史留档给评审对照。
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
RESULTS_DIR = Path(__file__).resolve().parent / "results"


def git_rev() -> str:
    """当前提交（短 sha）；非 git 环境返回 unknown。"""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=BASE,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def model_routes() -> dict:
    """Builder/Auditor 实际模型路由（异构交叉审计的身份凭证）。"""
    try:
        from app.config import MODEL_ROUTES

        return {
            role: f"{r.provider}/{r.model}"
            for role, r in MODEL_ROUTES.items()
            if role in ("builder", "auditor")
        }
    except Exception:
        return {}


def _slug(text: str) -> str:
    return re.sub(r"[^\w.-]+", "-", text.strip()).strip("-") or "run"


def write_result(
    name: str,
    payload: dict,
    *,
    prompt_version: str = "",
    cases: list[str] | None = None,
    n_rounds: int | None = None,
    note: str = "",
) -> Path:
    """写一个结果文件（追加式）。返回落盘路径。

    payload 原样保留为 "data" 字段——不重排、不改写，保证留档与脚本产出一致。
    """
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now():%Y%m%d-%H%M}"
    parts = [name, stamp]
    if prompt_version:
        parts.append(_slug(prompt_version))
    path = RESULTS_DIR / f"{'_'.join(parts)}.json"
    suffix = 2
    while path.exists():  # 同分钟重跑：加序号，绝不覆盖
        path = RESULTS_DIR / f"{'_'.join(parts)}-{suffix}.json"
        suffix += 1

    doc = {
        "_meta": {
            "name": name,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "git_rev": git_rev(),
            "prompt_version": prompt_version,
            "cases": cases or [],
            "n_rounds": n_rounds,
            "models": model_routes(),
            "note": note
            or "答辩口径待毕鑫拍板——本目录为追加式留档，任何一次结果都不得覆盖另一次。",
        },
        "data": payload,
    }
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return path
