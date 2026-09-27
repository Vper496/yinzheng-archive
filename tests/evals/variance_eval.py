"""多轮方差评测：每案例 n 轮真实案审 → 检出率均值±标准差 + 并集检出 + 分缺陷命中率。

用途：答辩"100%是不是运气"的硬答案——单轮 LLM 方差实证（2026-09-24 定版复跑
发现同配置检出浮动 ±1~2 条），本脚本产出多轮统计量作为评测口径之一。

用法：python tests/evals/variance_eval.py [n=3] [cases=A,B,C]
前置：app/.env 含真实 Key；输出 tests/evals/results/（追加式留档，永不覆盖）
      + 控制台报告。历史各次结果与其口径、来源见 tests/evals/results/README.md。
"""

import json
import statistics
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "tests/evals"))

from eval_case import CASE_KEYWORDS, TRAP_KEYWORDS, match_gt  # noqa: E402
from result_store import write_result  # noqa: E402

from app.orchestrator import load_materials, load_rules, review  # noqa: E402


def recall_once(case: str, rules: dict, materials: list[dict], gt: dict) -> dict:
    crime_id = gt["crime_id"]
    findings, coverage, events, record, logs = review(
        materials, rules, crime_id, case, fixture=None
    )
    findings = [f.model_dump() for f in findings]  # Pydantic → dict（match_gt 契约）
    hits, matched = {}, set()
    trap, extra = [], []
    for i, f in enumerate(findings, 1):
        gid = match_gt(f, CASE_KEYWORDS[case], gt["defects"])
        if gid and gid not in hits.values():
            hits[gid] = i
            matched.add(i)
        elif f["type"] == TRAP_KEYWORDS[case][1] and any(
            k in f["statement"] for k in TRAP_KEYWORDS[case][0]
        ):
            trap.append(i)
        else:
            extra.append(i)
    return {
        "hits": hits,
        "recall": len(hits) / len(gt["defects"]),
        "extra": extra,
        "trap": trap,
        "verified": sum(
            1 for f in findings for c in f.get("citations", []) if c.get("state") == "verified"
        ),
        "citations": sum(len(f.get("citations", [])) for f in findings),
        "sha": record.conclusions_sha256[:8],
        "findings_n": len(findings),
    }


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    cases = sys.argv[2].split(",") if len(sys.argv) > 2 else ["A", "B", "C"]
    rules = load_rules(BASE / "data/standards/element_rules.yaml")

    report: dict = {}
    for case in cases:
        gt = json.loads((BASE / f"data/cases/{case}/ground_truth.json").read_text(encoding="utf-8"))
        materials = load_materials(f"data/cases/{case}/materials.json")
        runs = []
        for i in range(1, n + 1):
            import time

            t0 = time.time()
            r = recall_once(case, rules, materials, gt)
            r["elapsed"] = round(time.time() - t0)
            runs.append(r)
            print(
                f"  {case} 第{i}轮: 检出{len(r['hits'])}/{len(gt['defects'])} "
                f"溯源{r['verified']}/{r['citations']} 陷阱{len(r['trap'])} "
                f"{r['elapsed']}s",
                flush=True,
            )

        recalls = [r["recall"] for r in runs]
        union_hits: set[str] = set()
        for r in runs:
            union_hits |= set(r["hits"])
        defect_rate = {}
        for d in gt["defects"]:
            k = sum(1 for r in runs if d["id"] in r["hits"])
            defect_rate[d["id"]] = f"{k}/{n}"
        report[case] = {
            "recall_mean": round(statistics.mean(recalls), 3),
            "recall_std": round(statistics.stdev(recalls), 3) if n > 1 else 0.0,
            "union_recall": f"{len(union_hits)}/{len(gt['defects'])}",
            "defect_hit_rate": defect_rate,
            "trap_false_positive_runs": sum(len(r["trap"]) for r in runs),
            "traceability": f"{sum(r['verified'] for r in runs)}/"
            f"{sum(r['citations'] for r in runs)}",
            "elapsed_mean_s": round(statistics.mean(r["elapsed"] for r in runs)),
            "runs": [{k: r[k] for k in ("recall", "hits", "extra", "trap", "sha")} for r in runs],
        }
        c = report[case]
        print(
            f"  ⇒ {case}: 检出率 {c['recall_mean'] * 100:.0f}%±{c['recall_std'] * 100:.0f}% "
            f"并集 {c['union_recall']} 陷阱误报 {c['trap_false_positive_runs']}次 "
            f"溯源 {c['traceability']} 均耗时 {c['elapsed_mean_s']}s\n",
            flush=True,
        )

    from app.agents.builder import PROMPT_VERSION

    out = write_result(
        "variance",
        report,
        prompt_version=PROMPT_VERSION,
        cases=cases,
        n_rounds=n,
        note=(
            "多轮方差口径（检出率均值±标准差/并集/分缺陷命中/陷阱误报）；"
            "答辩口径待毕鑫拍板，不得据此单一结果宣称终版指标。"
        ),
    )
    print(f"→ {out}")
    print(f"（追加式留档：本次结果不覆盖历史，各次口径与来源见 {out.parent / 'README.md'}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
