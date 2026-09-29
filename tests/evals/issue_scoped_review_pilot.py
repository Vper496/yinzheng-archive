"""Diagnostic: split source, reasoning, and duplicate review by task.

The fixed source reports and dossier hashes are preregistered in docs/plans.
This script does not change the production pipeline or publish its decisions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.agents import llm  # noqa: E402
from app.agents.llm import LLMReply  # noqa: E402
from app.config import llm_ready  # noqa: E402
from app.ingest.parser import parse_docx  # noqa: E402
from app.orchestrator import load_rules  # noqa: E402
from app.schemas import Finding, Material  # noqa: E402

CASES = {
    "novel": {
        "report": ROOT / "tests/evals/results/novel_crime287z2_20260929_live_01.json",
        "report_sha256": "c902d9ee0753e3fe86e06b6e79c7b04e90b83337e7e3f9897e36c341d7610fe3",
        "input_sha256": "6578df4bbf4490e779230d8d637fbdf51c9f29811b6da96946c8c5d852965b0a",
        "crime_id": "crime287z2",
        "finding_ids": [
            "F-BLIND-01",
            "F-BLIND-03",
            "F-BLIND-05",
            "F-BLIND-06",
            "F-BLIND-07",
        ],
    },
    "theft": {
        "report": ROOT / "tests/evals/results/replay_69_20260929_v2_b7_verified.json",
        "report_sha256": "336f72d08ce77b2e9737353b2662a6ca61fa881b5fda8c76f9d6093a212bea29",
        "input_sha256": "3e13719535716661ba2899c38d09f53cd2c6e621c91c7bbf21a005409d7ef42c",
        "crime_id": "crime264",
        "finding_ids": ["F-BLIND-02", "F-BLIND-09"],
    },
}

SOURCE_SYSTEM = (
    "你只负责核对卷内事实，不判断罪名、证据排除或最终结论。"
    "每个 material_id 是一段材料；同一个 source_file 的多个编号属于同一文书。"
    "文书目录覆盖本次输入的全部文书，摘录只覆盖所选段落。"
    "不能把摘录没显示的内容说成全卷不存在；明确记载'尚无/未附/未查实'时，"
    "须同时保留卷内已经存在的线索。"
    "明确标注仅供模拟、演示或测试的字段，须标记其用途；不能仅凭占位内容推断真实取证缺陷。"
    "把候选结论拆成可核对的事实主张，逐项给 supported/contradicted/not_shown。"
    "仅使用提供的 material_id；不要自报页码。"
    '只输出 JSON：{"facts":[{"claim":"...","status":"supported|contradicted|not_shown",'
    '"source_ids":["..."]}],"source_limit":"一句话说明摘录边界"}。'
)
REASON_SYSTEM = (
    "你只负责审查这一条候选结论是否能按原有类型和措辞发布。"
    "依据材料核对结果、当前少量原文和规则摘要；不要推定未展示材料全卷不存在。"
    "若一句话混有正确线索和错误推断，原结论判 unsupported 或 uncertain，"
    "在 preserve_point 中保留有据线索。"
    "conflict 要区分不能并存的事实与统计分类口径错误；收到款项不等于知道付款人具体遭遇。"
    "procedure 不能从同文书其他段落未重复签名或哈希推定违规。"
    "明确仅供测试字段抽取的模拟校验值属于演示占位，不是待核的真实哈希缺失；"
    "不得在 preserve_point 或 narrow_issue 中把这种占位继续写成取证疑点。"
    "如果同条候选还包含独立的设备时钟、校时记录等线索，应单独保留那些线索。"
    "gap 要区分完全没有材料与已有初步线索但关键环节仍待核实。"
    "不自行断言定罪、证据排除或补正的确定法律后果。"
    '只输出 JSON：{"verdict":"supported|unsupported|uncertain","reason":"...",'
    '"preserve_point":"有据部分或空串","narrow_issue":"可核对的收窄表述或空串"}。'
)
DEDUP_SYSTEM = (
    "你只负责比较这些已单独核对的候选结论是否针对同一事实核心。"
    "不同金额、时间、资金方向、取证步骤或法律争点不得合并；"
    "同一问题换说法可以合并，即使引用段落不完全相同。"
    '只输出 JSON：{"groups":[{"ids":["...","..."],"reason":"..."}]}。'
    "未分组的结论即保持独立。"
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_case(case_name: str) -> tuple[dict, list[dict], list[Finding], dict]:
    config = CASES[case_name]
    if _sha256(config["report"]) != config["report_sha256"]:
        raise ValueError("Fixed source report hash differs")
    report = json.loads(config["report"].read_text(encoding="utf-8"))
    if case_name == "novel":
        raw = json.loads(
            (ROOT / "tests/evals/fixtures/novel_crime287z2/materials.json").read_text(
                encoding="utf-8"
            )
        )
        materials = [Material.model_validate(item).model_dump(mode="json") for item in raw]
    else:
        files = sorted((ROOT.parent / "解析测试_全合成").glob("*.docx"))
        materials = [
            material.model_dump(mode="json")
            for index, file in enumerate(files, 1)
            for material in parse_docx(file, "BLIND", index, session_id="9db8ecca152a")
        ]
        if len(files) != 6 or len(materials) != 69:
            raise ValueError("Synthetic theft dossier file count differs")
    digest = hashlib.sha256(
        json.dumps(materials, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    if digest != config["input_sha256"] or report["input"]["sha256"] != digest:
        raise ValueError("Fixed dossier input hash differs")
    by_id = {item["finding_id"]: Finding.model_validate(item) for item in report["findings"]}
    findings = [by_id[finding_id] for finding_id in config["finding_ids"]]
    return report, materials, findings, config


def _bigrams(value: str) -> set[str]:
    normalized = re.sub(r"[\W_]+", "", value.casefold())
    return {normalized[index : index + 2] for index in range(len(normalized) - 1)}


def _document_inventory(materials: list[dict]) -> list[dict]:
    documents: dict[str, dict] = {}
    for material in materials:
        source = str(material.get("source_file", ""))
        item = documents.setdefault(
            source,
            {
                "source_file": Path(source).name,
                "doc_type": material.get("doc_type", ""),
                "title": material.get("title", ""),
                "paragraph_count": 0,
            },
        )
        item["paragraph_count"] += 1
    return list(documents.values())


def _selected_sources(finding: Finding, materials: list[dict], report: dict) -> list[dict]:
    by_id = {material["material_id"]: material for material in materials}
    cited = [citation.material_id for citation in finding.citations]
    element_id = finding.rule_ref.rsplit("-", 1)[-1]
    linked = next(
        (
            item.get("linked_material_ids", [])
            for item in report["coverage"]
            if item.get("element_id") == element_id
        ),
        [],
    )
    hits = [
        hit.get("material_id", "")
        for log in report["audit"].get("search_logs", [])
        if log.get("log_id") in finding.search_log_ids
        for hit in log.get("hits", [])
    ]
    query = _bigrams(finding.statement)

    def rank(material: dict) -> tuple[int, int]:
        text = " ".join(str(material.get(field, "")) for field in ("title", "doc_type", "text"))
        mid = material["material_id"]
        return (len(query & _bigrams(text)), int(mid in linked) + int(mid in hits))

    ranked = sorted(materials, key=rank, reverse=True)
    best_score = rank(ranked[0])[0] if ranked else 0
    related = [material for material in ranked if rank(material)[0] >= max(1, best_score // 3)]
    selected_ids: list[str] = []
    for mid in cited + [material["material_id"] for material in related]:
        if mid in by_id and mid not in selected_ids:
            selected_ids.append(mid)
    return [
        {
            "material_id": mid,
            "source_file": Path(str(by_id[mid].get("source_file", ""))).name,
            "text": str(by_id[mid].get("text", "")),
        }
        for mid in selected_ids
    ]


def _rule_brief(rules: dict, crime_id: str, finding: Finding) -> dict:
    element_id = finding.rule_ref.rsplit("-", 1)[-1]
    element = next(
        (
            item
            for item in rules[crime_id].get("elements", [])
            if item.get("element_id") == element_id
        ),
        {},
    )
    return {
        "element_id": element_id,
        "desc": element.get("desc", ""),
        "required_evidence": element.get("required_evidence", []),
    }


def _read_json(content: str) -> dict:
    body = content.strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[-1]
        if body.rstrip().endswith("```"):
            body = body.rstrip()[:-3]
    result = json.loads(body.strip())
    if not isinstance(result, dict):
        raise ValueError("Model returned a non-object JSON value")
    return result


def _user_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=sorted(CASES), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--finding-id", action="append")
    args = parser.parse_args()

    report, materials, findings, config = _load_case(args.case)
    if args.finding_id:
        selected = set(args.finding_id)
        unknown = selected - set(config["finding_ids"])
        if unknown:
            raise SystemExit(f"Finding IDs outside fixed candidate set: {sorted(unknown)}")
        findings = [finding for finding in findings if finding.finding_id in selected]
    rules = load_rules(ROOT / "data/standards/element_rules.yaml")
    inventory = _document_inventory(materials)
    prepared: list[tuple[Finding, list[dict], str]] = []
    for finding in findings:
        sources = _selected_sources(finding, materials, report)
        source_user = _user_json(
            {
                "candidate": {
                    "id": finding.finding_id,
                    "type": finding.type,
                    "statement": finding.statement,
                },
                "document_inventory": inventory,
                "selected_excerpts": sources,
            }
        )
        prepared.append((finding, sources, source_user))
    if args.prepare_only:
        for finding, sources, source_user in prepared:
            print(
                finding.finding_id,
                "source_prompt_chars=",
                len(SOURCE_SYSTEM) + len(source_user),
                "sources=",
                ",".join(item["material_id"] for item in sources),
            )
        return
    if not llm_ready()["auditor"]:
        raise SystemExit("Real Auditor model is not configured")
    if args.output.exists() or args.cache.exists():
        raise SystemExit("Use new output and cache paths for every diagnostic run")
    args.cache.parent.mkdir(parents=True, exist_ok=True)
    args.cache.touch(exist_ok=False)
    calls: list[dict] = []
    decisions: list[dict] = []
    dedup: dict = {}
    error = ""
    started = time.monotonic()

    def chat(stage: str, system: str, user: str) -> dict:
        begun = time.monotonic()
        prompt_sha256 = hashlib.sha256((system + "\n" + user).encode()).hexdigest()
        reply: LLMReply = llm.chat("auditor", system, user)
        if reply.mock:
            raise RuntimeError("Pilot unexpectedly used a Mock response")
        with args.cache.open("a", encoding="utf-8") as handle:
            handle.write(
                _user_json(
                    {
                        "stage": stage,
                        "prompt_sha256": prompt_sha256,
                        "reply": {
                            "content": reply.content,
                            "provider": reply.provider,
                            "model": reply.model,
                            "mock": reply.mock,
                        },
                    }
                )
                + "\n"
            )
        calls.append(
            {
                "stage": stage,
                "provider": reply.provider,
                "model": reply.model,
                "mock": reply.mock,
                "prompt_chars": len(system) + len(user),
                "prompt_sha256": prompt_sha256,
                "elapsed_s": round(time.monotonic() - begun, 2),
            }
        )
        print(f"call {len(calls)} {stage} complete", flush=True)
        return _read_json(reply.content)

    try:
        for finding, sources, source_user in prepared:
            evidence = chat(f"source:{finding.finding_id}", SOURCE_SYSTEM, source_user)
            reasoning_user = _user_json(
                {
                    "candidate": {
                        "id": finding.finding_id,
                        "type": finding.type,
                        "statement": finding.statement,
                        "remediation": finding.remediation,
                    },
                    "rule": _rule_brief(rules, config["crime_id"], finding),
                    "source_check": evidence,
                    "key_excerpts": sources,
                }
            )
            judgment = chat(f"reason:{finding.finding_id}", REASON_SYSTEM, reasoning_user)
            decisions.append(
                {
                    "id": finding.finding_id,
                    "type": finding.type,
                    "rule_ref": finding.rule_ref,
                    "statement": finding.statement,
                    "selected_source_ids": [item["material_id"] for item in sources],
                    "source_check": evidence,
                    "reason_check": judgment,
                }
            )
        dedup = chat(
            "dedup",
            DEDUP_SYSTEM,
            _user_json(
                {
                    "issues": [
                        {
                            "id": item["id"],
                            "type": item["type"],
                            "rule_ref": item["rule_ref"],
                            "statement": item["statement"][:500],
                            "reason_check": item["reason_check"],
                        }
                        for item in decisions
                    ]
                }
            ),
        )
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
    result = {
        "purpose": "preregistered issue-scoped model pilot; no production findings changed",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "case": args.case,
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "report_sha256": config["report_sha256"],
        "input_sha256": config["input_sha256"],
        "selected_finding_ids": [finding.finding_id for finding in findings],
        "call_cap": None,
        "max_prompt_chars": None,
        "calls": calls,
        "elapsed_s": round(time.monotonic() - started, 2),
        "decisions": decisions,
        "dedup": dedup,
        "error": error,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("report:", args.output, "error:", error, flush=True)
    if error:
        raise SystemExit(error)


if __name__ == "__main__":
    main()
