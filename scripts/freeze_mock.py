"""把一次真实 builder 输出固化为案例的 Mock 复放件（data/cases/{X}/mock_reply.json）。

与 A 案固化件同口径：search_log_ids 换成 L:{element_id} 占位符，
运行时 orchestrator.remap 自动映射回当次真实检索日志。
需要 .env 里有可用 Key（走真实 GLM）。用法：python -m scripts.freeze_mock B C
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

from app.agents import builder
from app.evidence.locator import Locator
from app.knowledge import BM25Index
from app.orchestrator import load_materials, load_rules

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "data" / "standards" / "element_rules.yaml"


def freeze(case_id: str) -> None:
    gt = json.loads((ROOT / "data" / "cases" / case_id / "ground_truth.json")
                    .read_text(encoding="utf-8"))
    crime_id = gt.get("crime_id", "crime224")
    materials = load_materials(ROOT / "data" / "cases" / case_id / "materials.json")
    rules = load_rules(RULES)

    # Stage-0 复刻：逐要件真实 BM25 检索落日志（与 orchestrator 完全同构）
    locator = Locator(materials, f"freeze-{case_id}")
    mat_index = BM25Index([(m["material_id"], m["text"]) for m in materials])
    crime_name = rules.get(crime_id, {}).get("crime_name", crime_id)
    element_logs: dict[str, str] = {}
    for e in rules.get(crime_id, {}).get("elements", []):
        q = f"{e.get('element_id', '')} {e.get('desc', '')} {crime_name}"
        hits = mat_index.search(q, k=5)
        element_logs[e["element_id"]] = locator.log_search(
            q, [{"material_id": mid, "score": s} for mid, s in hits])

    print(f"[{case_id}] crime={crime_id} materials={len(materials)} "
          f"element_logs={len(element_logs)}，真实 builder 起跑…", flush=True)
    findings, coverage, _events, meta = builder.build(
        materials, rules, crime_id, f"freeze-{case_id}",
        list(element_logs.values()), mock=False)
    print(f"[{case_id}] builder 完成：{len(findings)} 结论 / {len(coverage)} 覆盖 "
          f"（{meta.get('provider')}/{meta.get('model')}）", flush=True)

    log2ph = {log: f"L:{elm}" for elm, log in element_logs.items()}

    def remap(ids: list[str]) -> list[str]:
        return [log2ph.get(i, i) for i in ids]

    out_findings = []
    for f in findings:
        d = f.model_dump(mode="json")
        d["search_log_ids"] = remap(d.get("search_log_ids", []))
        out_findings.append({k: v for k, v in d.items()
                             if v not in ("", [], None) or k in
                             ("type", "statement", "rule_ref", "search_log_ids",
                              "citations")})
    for cv in coverage:
        cv["search_log_ids"] = remap(cv.get("search_log_ids", []))

    out = {"findings": out_findings, "coverage": coverage,
           "_note": (f"案例{case_id} Mock 复放：{date.today().isoformat()} 真实首跑"
                     f"（{meta.get('model')}，{len(findings)}结论）输出固化；"
                     "search_log_ids 已换 L:elmN 占位符，运行时由 orchestrator 重映射"
                     "到当次真实检索日志。")}
    target = ROOT / "data" / "cases" / case_id / "mock_reply.json"
    target.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{case_id}] 固化完成 → {target}", flush=True)


if __name__ == "__main__":
    for cid in (sys.argv[1:] or ["B", "C"]):
        freeze(cid)
