"""Command-line entry point for one explicitly scoped case-review run."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from .config import export_disclosure, model_readiness
from .orchestrator import RunOutcome, load_materials, load_rules, review_iter
from .schemas import SEVERITY_ZH, TYPE_ZH, PipelineEvent


def _load_fixture(path: str | None) -> dict[str, Any] | None:
    if path is None:
        return None
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("fixture_must_be_object")
    builder_payload = raw.get("builder", {})
    if not isinstance(builder_payload, dict):
        raise ValueError("fixture_builder_must_be_object")
    return {"builder": builder_payload}


def _print_finding(index: int, finding: Any) -> None:
    print(
        f"{index}. 【{TYPE_ZH[finding.type]}·{SEVERITY_ZH[finding.severity]}】"
        f"{finding.statement}（{finding.finding_id}；{finding.rule_ref}）"
    )
    for citation in finding.citations:
        locator = citation.locator or {}
        position = locator.get("seq", "位置待核")
        print(
            f"     ↳ 来源 {citation.material_id} / 段 {position}"
            f" [{citation.state}]：{citation.quoted_text}"
        )
    if finding.remediation:
        print(f"     ↳ 后续核查方向：{finding.remediation}")


def _print_outcome(outcome: RunOutcome, *, mock: bool) -> None:
    print("=" * 64)
    print(f"印证案审 ｜ 案例 {outcome.case_id} ｜ 罪名 {outcome.crime_id}")
    print("=" * 64)
    print(f"运行：{outcome.run_id} ｜ 模式：{'Mock' if mock else '真实模型'}")
    print(f"流程状态：{outcome.completion_status} ｜ 结论的法律人工审查：待审")
    print("阶段状态：" + json.dumps(outcome.stage_statuses, ensure_ascii=False, sort_keys=True))

    print("\n最终结论候选：")
    if not outcome.findings:
        print("（无已确认的结论候选）")
    for index, finding in enumerate(outcome.findings, 1):
        _print_finding(index, finding)

    print("\n要件覆盖汇总（程序结果仍需人工核验）：")
    for item in outcome.coverage:
        print(
            f"- {item.get('element_id', '未知要件')}: "
            f"coverage_state={item.get('coverage_state', 'unverified')}；"
            f"verdict={item.get('verdict') or '未核验'}；"
            f"人工审批={item.get('human_approval', {}).get('status', 'pending')}"
        )
        if item.get("note"):
            print(f"  {item['note']}")

    print("\n待核事项：")
    if not outcome.pending_review:
        print("（无单列待核事项；仍需人工审批整份结果）")
    for item in outcome.pending_review:
        print(
            f"- {item.get('candidate_id', '未编号')} ｜ "
            f"{item.get('reason', item.get('verdict', '待核'))}"
        )

    print(
        f"\n待核材料关联：{len(outcome.corroboration)} 组；"
        "关联分数与闭合度不构成事实证明。"
    )
    print("链路计算摘要：" + json.dumps(outcome.closure, ensure_ascii=False, sort_keys=True))

    print("\n本次记录的模型调用（已去除凭证）：")
    print(json.dumps(outcome.model_observations, ensure_ascii=False, indent=2))
    audit_summary = {
        "run_id": outcome.run_id,
        "case_id": outcome.case_id,
        "crime_id": outcome.crime_id,
        "completion_status": outcome.completion_status,
        "stage_statuses": outcome.stage_statuses,
        "finding_count": len(outcome.findings),
        "pending_count": len(outcome.pending_review),
        "intercepted": outcome.record.intercepted,
        "models": outcome.record.models,
        "prompt_versions": outcome.record.prompt_versions,
        "conclusions_sha256": outcome.record.conclusions_sha256,
        "snapshot_sha256": outcome.result_snapshot.get("snapshot_sha256", ""),
        "result_catalog": outcome.result_snapshot.get("result_catalog", {}),
    }
    print("\n审计摘要：" + json.dumps(audit_summary, ensure_ascii=False, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser(prog="印证案审")
    ap.add_argument("case", help="卷宗 JSON 路径")
    ap.add_argument("--crime-id", required=True, help="规则表中的明确罪名 ID，例如 crime224")
    ap.add_argument("--rules", default="data/standards/element_rules.yaml")
    ap.add_argument("--fixture", default=None, help="Builder Mock fixture JSON（测试/演示用）")
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--mock", action="store_true", help="显式使用 Mock 模式")
    modes.add_argument("--real", action="store_true", help="要求真实模型模式，缺少 Key 时拒绝")
    args = ap.parse_args()

    fixture = _load_fixture(args.fixture)
    readiness = model_readiness()
    forced_mock = os.environ.get("YINZHENG_FORCE_MOCK") == "1"
    if args.real and forced_mock:
        ap.error("YINZHENG_FORCE_MOCK=1，当前配置拒绝真实模式")
    if args.real and not readiness["review_ready_for_real"]:
        ap.error("真实案审需要已配置 Builder 与 Auditor 的 API Key")
    if args.real and fixture is not None:
        ap.error("真实模式不能同时使用 Mock fixture")
    mock = bool(
        args.mock
        or fixture is not None
        or forced_mock
        or (not args.real and not readiness["review_ready_for_real"])
    )

    materials = load_materials(args.case)
    if not isinstance(materials, list) or not materials:
        ap.error("卷宗 JSON 必须包含非空材料列表")
    case_id = materials[0].get("case_id", "")
    if not isinstance(case_id, str) or not case_id.strip():
        ap.error("首条材料必须提供 case_id")
    rules = load_rules(args.rules)

    outcome: RunOutcome | None = None
    for item in review_iter(
        materials,
        rules,
        args.crime_id,
        case_id,
        fixture=fixture,
        mock=mock,
    ):
        if isinstance(item, PipelineEvent):
            print(f"[{item.stage:>14}] {item.message}")
        elif isinstance(item, RunOutcome):
            outcome = item
    if outcome is None:
        raise RuntimeError("review_iter_ended_without_outcome")

    _print_outcome(outcome, mock=mock)
    print("\n模型 Key 配置就绪状态（不代表厂商连通性）：")
    print(json.dumps(readiness, ensure_ascii=False, indent=2, sort_keys=True))
    print("\n模型路由与 AI 使用披露：")
    print(json.dumps(export_disclosure(), ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
