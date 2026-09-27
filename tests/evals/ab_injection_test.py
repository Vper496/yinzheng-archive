"""A/B 对照实验：证据审查细则注入对 Builder 检出率的影响。

假设：H0 注入无影响；H1 注入稀释注意力（检出下降）；H2 注入增强（检出上升）。
方法：同一卷宗、同一 builder 版本，开关 _evidence_review_brief，各跑 n 轮，
对比检出率均值与分缺陷命中。

用法：python tests/evals/ab_injection_test.py [n=2] [cases=A,B]
输出：tests/evals/results/（追加式留档，永不覆盖）+ 控制台对照表。
      历史各次结果与其口径、来源见 tests/evals/results/README.md。
"""

import json
import statistics
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "tests/evals"))

from eval_case import CASE_KEYWORDS, match_gt  # noqa: E402
from result_store import write_result  # noqa: E402

from app.orchestrator import load_materials, load_rules, review  # noqa: E402


def recall_once(case, rules, materials, gt):
    crime_id = gt["crime_id"]
    findings, coverage, events, record, logs = review(
        materials, rules, crime_id, case, fixture=None
    )
    findings = [f.model_dump() for f in findings]
    hits, extra = {}, []
    for i, f in enumerate(findings, 1):
        gid = match_gt(f, CASE_KEYWORDS[case], gt["defects"])
        if gid and gid not in hits.values():
            hits[gid] = i
        elif not (
            any(k in f["statement"] for k in ("五百", "4000", "差额")) and f["type"] == "conflict"
        ):
            extra.append(i)
    v = sum(1 for f in findings for c in f.get("citations", []) if c.get("state") == "verified")
    c = sum(len(f.get("citations", [])) for f in findings)
    return {
        "recall": len(hits) / len(gt["defects"]),
        "hits": hits,
        "extra_n": len(extra),
        "verified": v,
        "citations": c,
        "findings_n": len(findings),
    }


def main() -> int:
    import time

    n = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    cases = sys.argv[2].split(",") if len(sys.argv) > 2 else ["A", "B"]
    rules = load_rules(BASE / "data/standards/element_rules.yaml")

    # 开关：patch 掉细则注入
    import app.agents.builder as builder_mod

    real_brief = builder_mod._evidence_review_brief
    builder_mod._evidence_review_brief = lambda materials: ""

    results = {}
    try:
        for case in cases:
            gt = json.loads(
                (BASE / f"data/cases/{case}/ground_truth.json").read_text(encoding="utf-8")
            )
            materials = load_materials(f"data/cases/{case}/materials.json")

            # A 组：无细则注入
            builder_mod._evidence_review_brief = lambda m: ""
            runs_off = []
            for i in range(n):
                t0 = time.time()
                r = recall_once(case, rules, materials, gt)
                r["elapsed"] = round(time.time() - t0)
                runs_off.append(r)
                print(
                    f"  {case} OFF第{i + 1}轮: {r['recall']:.0%} 溯源{r['verified']}/{r['citations']}",
                    flush=True,
                )

            # B 组：有细则注入
            builder_mod._evidence_review_brief = real_brief
            runs_on = []
            for i in range(n):
                t0 = time.time()
                r = recall_once(case, rules, materials, gt)
                r["elapsed"] = round(time.time() - t0)
                runs_on.append(r)
                print(
                    f"  {case} ON第{i + 1}轮: {r['recall']:.0%} 溯源{r['verified']}/{r['citations']}",
                    flush=True,
                )

            def stats(runs):
                return {
                    "recall_mean": round(statistics.mean(r["recall"] for r in runs), 3),
                    "recall_std": round(statistics.stdev(r["recall"] for r in runs), 3)
                    if len(runs) > 1
                    else 0,
                    "union_hits": sorted({h for r in runs for h in r["hits"]}),
                    "extra_total": sum(r["extra_n"] for r in runs),
                    "elapsed_mean": round(statistics.mean(r["elapsed"] for r in runs)),
                }

            results[case] = {"injection_off": stats(runs_off), "injection_on": stats(runs_on)}
    finally:
        builder_mod._evidence_review_brief = real_brief

    from app.agents.builder import PROMPT_VERSION

    out = write_result(
        "ab_injection",
        results,
        prompt_version=PROMPT_VERSION,
        cases=cases,
        n_rounds=n,
        note=(
            "A/B 对照：证据审查细则注入开关对检出率的影响（同卷宗同版本各 n 轮）。"
            "结论只用于工程决策，不作为答辩检出率指标。"
        ),
    )

    print("\n===== 对照结论 =====")
    for case, r in results.items():
        off, on = r["injection_off"], r["injection_on"]
        delta = on["recall_mean"] - off["recall_mean"]
        verdict = "注入增强" if delta > 0.05 else "注入稀释" if delta < -0.05 else "无显著差异"
        print(
            f"{case}: OFF {off['recall_mean']:.0%}±{off['recall_std']:.0%} "
            f"(额外误报{off['extra_total']}, {off['elapsed_mean']}s) vs "
            f"ON {on['recall_mean']:.0%}±{on['recall_std']:.0%} "
            f"(额外误报{on['extra_total']}, {on['elapsed_mean']}s) → {verdict}"
        )
    print(f"→ {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
