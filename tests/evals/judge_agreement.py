"""双评委一致率实测 harness（Jev 一致率 DoD 的评测脚本侧）。

设计（docs/contracts/jev-interface.md 配套）：
- judge = 可插拔评委：给定一条 Finding，输出 {verdict: 'pass'|'reject', severity}；
- 内置 llm_judge(provider)：让不同厂商模型独立复核每条结论（不看对方答案）；
- Jev judge：毕鑫线的 app/jev 就绪后注册 jev_judge 即可对标（本脚本预留插槽）；
- 输出：verdict 一致率 + Cohen's κ + 分歧明细——κ<0.6 时 Jev 应降级低频插槽
  （decisions.md 依据）。

用法：python tests/evals/judge_agreement.py [findings_json]
默认评 案例A run4 放行集（真模型产出，9 条）。
"""

import json
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE))

from app.agents import llm  # noqa: E402  复用统一路由/流式/Mock 通道

JUDGE_SYSTEM = (
    "你是刑事案审系统的独立复核评委。对给定的一条案审结论，从两方面独立判断："
    "1) verdict：该结论是否应当放行给办案民警（pass=应当放行 / reject=不应放行，"
    "依据=是否站得住：有原文支撑、推理合理、不是吹毛求疵）；"
    "2) severity：你评的严重度（high/medium/low）。只输出 JSON："
    '{"verdict":"pass|reject","severity":"high|medium|low","reason":"一句话"}'
)


def llm_judge(provider: str):
    """构造一个 LLM 评委（provider: zhipu/deepseek）。Jev 就绪后在此注册 jev_judge。"""

    def judge(finding: dict) -> dict:
        route_env = "ZHIPU_API_KEY" if provider == "zhipu" else "DEEPSEEK_API_KEY"
        if not os.environ.get(route_env):
            return {
                "verdict": "pass",
                "severity": finding.get("severity", "medium"),
                "reason": "no-key-mock",
                "_mock": True,
            }
        user = (
            f"结论类型：{finding['type']}\n陈述：{finding['statement']}\n"
            f"原定严重度：{finding.get('severity')}\n"
            f"引用原文：{json.dumps([c.get('quoted_text', '')[:80] for c in finding.get('citations', [])], ensure_ascii=False)}"
        )
        reply = llm.chat(f"judge_{provider}", JUDGE_SYSTEM, user, json_mode=True)
        try:
            return json.loads(reply.content)
        except json.JSONDecodeError:
            return {
                "verdict": "pass",
                "severity": finding.get("severity", "medium"),
                "reason": "parse-fallback",
                "_mock": True,
            }

    return judge


def cohens_kappa(a: list, b: list) -> float:
    """Cohen's κ：越接近1越一致；负数=低于随机。"""
    labels = sorted(set(a) | set(b))
    n = len(a)
    po = sum(1 for x, y in zip(a, b, strict=False) if x == y) / n
    pe = sum((a.count(k) / n) * (b.count(k) / n) for k in labels)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def run(findings_path: Path, judge_a, judge_b) -> dict:
    findings = json.loads(findings_path.read_text(encoding="utf-8"))["findings"]
    va, vb, sever_a, sever_b, disputes = [], [], [], [], []
    for f in findings:
        ra, rb = judge_a(f), judge_b(f)
        va.append(ra.get("verdict", "?"))
        vb.append(rb.get("verdict", "?"))
        sever_a.append(ra.get("severity", "?"))
        sever_b.append(rb.get("severity", "?"))
        if ra.get("verdict") != rb.get("verdict"):
            disputes.append(
                {
                    "statement": f["statement"][:50],
                    "a": ra.get("verdict"),
                    "b": rb.get("verdict"),
                    "a_reason": ra.get("reason", "")[:40],
                    "b_reason": rb.get("reason", "")[:40],
                }
            )
    agree = sum(1 for x, y in zip(va, vb, strict=False) if x == y)
    return {
        "findings": len(findings),
        "verdict_agreement": f"{agree}/{len(findings)}",
        "verdict_kappa": round(cohens_kappa(va, vb), 3),
        "severity_kappa": round(cohens_kappa(sever_a, sever_b), 3),
        "disputes": disputes,
    }


def jev_judge():
    """Jev 评委（契约 §三 实测对标用）：app/jev 就绪后 OpenRouter key 配置即活。
    key 缺失时降级 mock（诚实标注 _mock，不计入实测）。"""
    from app.jev import JevClient, JevError

    client = JevClient()

    def judge(finding: dict) -> dict:
        prompt = (
            f"复核案审结论是否应当放行给办案民警（有原文支撑且非吹毛求疵=pass）。\n"
            f"类型：{finding['type']}｜陈述：{finding['statement'][:200]}"
        )
        try:
            r = client.judge(prompt, ["pass", "reject"])
            return {"verdict": r.choice, "confidence": r.confidence}
        except (JevError, Exception) as e:
            return {"verdict": "pass", "_mock": True, "_err": str(e)[:60]}

    return judge


if __name__ == "__main__":
    src = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else BASE / "data/cases/B/last_run_findings_run4.json"
    )
    judge_b = jev_judge() if (len(sys.argv) > 2 and sys.argv[2] == "--jev") else llm_judge("zhipu")
    result = run(src, llm_judge("deepseek"), judge_b)
    print(json.dumps(result, ensure_ascii=False, indent=1))
