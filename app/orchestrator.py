"""印证 · 案审编排流水线（受 LangGraph 启发的轻量状态机，P1 可平滑升级）— 刘政地盘。

检索日志前置 → Builder（引用日志id）→ Locator 定位（claim→verified）→
Auditor（拦截）→ Adjudicator（完整性门/去重/排序）→ 审计记录。
全程发射 PipelineEvent，供前端"多智能体协作可视化"。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .agents import builder, functional_builder, reconciler, scoped_review, semantic_audit
from .agents.adjudicator import Adjudicator
from .agents.auditor import Auditor
from .audit import make_record
from .corroboration import chain_closure_score, find_corroboration_pairs
from .evidence.locator import Locator
from .knowledge import BM25Index
from .schemas import AuditRecord, PipelineEvent, SearchLog


def AUDITOR_BASIS(auditor: Auditor, materials: list[dict]) -> dict:
    """Auditor stage_started 载荷：本轮按哪些法定证据类型的审查要点复核。

    D27 分类审查层的可见入口——前端据此展示"审了什么"，不再依赖模块内私有状态。
    """
    return {
        "review_basis": {
            "evidence_types": auditor.evidence_types(materials),
            "context_chars": len(auditor.review_context),
        }
    }


@dataclass
class RunOutcome:
    """一次案审的最终产物（review_iter 的收尾产出）。"""

    findings: list
    coverage: list
    record: AuditRecord
    search_logs: list[SearchLog]
    corroboration: list = field(default_factory=list)  # 正向印证对（D28）
    closure: dict = field(default_factory=dict)  # 证据链闭合度（D28）
    pending_review: list = field(default_factory=list)  # 收窄建议；尚未形成已确认结论


def load_materials(path: str | Path) -> list[dict]:
    """加载契约 §1 段落级 Material 列表。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_rules(path: str | Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def review_iter(
    materials: list[dict],
    rules: dict,
    crime_id: str,
    case_id: str,
    fixture: dict | None = None,
    mock: bool = False,
    run_id: str | None = None,
    scoped_review_enabled: bool = False,
    functional_builder_enabled: bool = False,
):
    """生成器版案审（P0.5）：逐个 yield PipelineEvent，最后 yield RunOutcome。

    CLI 的 review() 与 API 的 SSE 事件流共用本流水线——单实现不分叉；
    事件边产生边吐，前端"多智能体协作可视化"因此是真流不是回放。
    mock=True 强制 Mock（演示/联调），与 Key 是否就绪无关。
    run_id 由调用方预生成时可传入（API 侧需要先建 RunStore 再起跑）。
    """
    if run_id is None:
        run_id = f"{case_id}-{int(datetime_now_ts())}"
    seq = 0

    # Stage 0 · 检索日志前置：逐要件真实检索（P0-2——BM25 真分数入日志，替掉骨架版全 0.0 假检索）
    locator = Locator(materials, run_id)
    mat_index = BM25Index([(m["material_id"], m["text"]) for m in materials])
    crime_name = rules.get(crime_id, {}).get("crime_name", crime_id)
    element_logs: dict[str, str] = {}
    for e in rules.get(crime_id, {}).get("elements", []):
        q = f"{e.get('element_id', '')} {e.get('desc', '')} {crime_name}"
        hits = mat_index.search(q, k=5)
        element_logs[e["element_id"]] = locator.log_search(
            q, [{"material_id": mid, "score": score} for mid, score in hits]
        )
        if not hits:
            yield PipelineEvent(
                seq=seq,
                stage="builder",
                event_type="stage_started",
                payload={"element_id": e["element_id"], "query": q, "zero_hit": True},
                message=f"要件 {e.get('element_id')} 检索零命中（真实 BM25 结果）：{q[:24]}…",
            )
            seq += 1

    def remap(ids: list[str]) -> list[str]:
        """fixture 占位符（L:elmN）→ 真实日志 id；真实模式直接透传。"""
        return [element_logs.get(i.replace("L:", ""), i) for i in ids]

    def locate_one(f):
        """conflict/procedure 类：claim 态引用 → verified（定位失败保留 claim → Auditor 拦）。"""
        if f.type == "gap":
            return
        verified = []
        for cit in f.citations:
            v = locator.locate(cit.quoted_text, prefer_material=cit.material_id)
            verified.append(v if v else cit)
        f.citations = verified

    if mock:
        # ---- Mock 路径（原样：fixture 复放，整包批处理）----
        findings, coverage, b_events, b_meta = builder.build(
            materials,
            rules,
            crime_id,
            run_id,
            list(element_logs.values()),
            fixture=fixture,
            mock=mock,
        )
        for e in b_events:
            yield PipelineEvent(
                seq=seq,
                stage=e["stage"],
                event_type=e["event_type"],
                payload=e.get("payload", {}),
                message=e["message"],
            )
            seq += 1
        for cv in coverage:
            cv["search_log_ids"] = remap(cv.get("search_log_ids", []))
        for f in findings:
            f.search_log_ids = remap(f.search_log_ids)
        for f in findings:
            locate_one(f)
        # Stage 2/3 · Locator + Auditor 批量（原逻辑）
        auditor = Auditor(rules, crime_id, locator.search_logs, materials=materials)
        yield PipelineEvent(
            seq=seq,
            stage="auditor",
            event_type="stage_started",
            payload=AUDITOR_BASIS(auditor, materials),
            message="Auditor 幻觉护栏复核：引用定位与日志对账"
            f"（分类审查依据 {len(auditor.review_context)} 字符）",
        )
        seq += 1
        passed, intercepted, a_events = auditor.review(findings)
        for e in a_events:
            e.seq = seq  # 子模块内部 seq 重编为全局递增（SSE Last-Event-ID 语义要求）
            yield e
            seq += 1
    else:
        # ---- 真实路径 ----
        auditor = Auditor(rules, crime_id, locator.search_logs, materials=materials)
        passed: list = []
        intercepted = 0
        audited_stmts: set[str] = set()

        def audit_one(f):
            """单条候选即到即审（返回事件计数由调用方累计）。"""
            nonlocal intercepted, seq
            locate_one(f)
            sub_passed, sub_inter, sub_events = auditor.review([f])
            if sub_events:
                e = sub_events[0]  # 单条调用只取 finding 事件（尾部 summary 不在此发）
                e.seq = seq
                yield_out = e
            else:
                yield_out = None
            passed.extend(sub_passed)
            intercepted += sub_inter
            audited_stmts.add(f.statement)
            return sub_passed, yield_out

        if functional_builder_enabled or len(materials) > builder.AUTO_CHUNK_THRESHOLD:
            # ---- 大卷宗：分块 map-reduce（B 席夜间队列，批处理路径）----
            yield PipelineEvent(
                seq=seq,
                stage="builder",
                event_type="stage_started",
                payload={
                    "chunked": not functional_builder_enabled,
                    "functional": functional_builder_enabled,
                    "chunks": (len(materials) + builder.CHUNK_SIZE - 1) // builder.CHUNK_SIZE,
                },
                message=(
                    "GLM 按功能抽取：文书事实 / 跨文书差异 / 程序 / 要件 / 汇总"
                    if functional_builder_enabled
                    else f"大卷宗分块抽取（{len(materials)} 段材料，map-reduce）"
                ),
            )
            seq += 1
            yield PipelineEvent(
                seq=seq,
                stage="auditor",
                event_type="stage_started",
                payload=AUDITOR_BASIS(auditor, materials),
                message="Auditor 幻觉护栏复核：引用定位与日志对账",
            )
            seq += 1
            build_fn = (
                functional_builder.build if functional_builder_enabled else builder.build_chunked
            )
            findings, coverage, b_events, b_meta = build_fn(
                materials, rules, crime_id, run_id, list(element_logs.values())
            )
            for e in b_events:
                yield PipelineEvent(
                    seq=seq,
                    stage=e["stage"],
                    event_type=e["event_type"],
                    payload=e.get("payload", {}),
                    message=e["message"],
                )
                seq += 1
            for cv in coverage:
                cv["search_log_ids"] = remap(cv.get("search_log_ids", []))
            for f in findings:
                f.search_log_ids = remap(f.search_log_ids)
            for f in findings:
                _, ev = audit_one(f)
                if ev is not None:
                    yield ev
                    seq += 1
        else:
            # ---- 中小卷宗：D22 真流式，候选即出即审 ----
            # Builder 流式抽取 → 每吐完一条候选：builder_progress + 立即定位 + 立即审计放行/拦截，
            # 事件随模型生成实时外发（30s+ 的生成期持续有产出，不再憋包爆发）。
            yield PipelineEvent(
                seq=seq,
                stage="builder",
                event_type="stage_started",
                payload={"streaming": True},
                message="Builder 流式抽取开始（真实大模型，候选即出即审）",
            )
            seq += 1
            yield PipelineEvent(
                seq=seq,
                stage="auditor",
                event_type="stage_started",
                payload=AUDITOR_BASIS(auditor, materials),
                message="Auditor 随行复核：候选即出即审（引用定位与日志对账）",
            )
            seq += 1
            gen = builder.build_stream(
                materials, rules, crime_id, run_id, list(element_logs.values())
            )
            while True:
                try:
                    kind, raw, n = next(gen)
                except StopIteration as st:
                    findings, coverage, b_events, b_meta = st.value
                    break
                if kind == "reset":
                    continue  # 已审结论保留（Adjudicator 去重兜底）
                # candidate：转 Finding → 日志重映射 → builder_progress → 即到即审
                f = builder.to_finding(raw)
                f.search_log_ids = remap(f.search_log_ids)
                yield PipelineEvent(
                    seq=seq,
                    stage="builder",
                    event_type="builder_progress",
                    payload={"candidates": n, "type": f.type, "statement_head": f.statement[:24]},
                    message=f"流式抽取：第 {n} 条候选生成（[{f.type}] {f.statement[:24]}…）",
                )
                seq += 1
                _, ev = audit_one(f)
                if ev is not None:
                    yield ev
                    seq += 1
            # builder 收尾（权威全量解析的事件）+ 覆盖重映射 + 流中漏审候选补审
            for e in b_events:
                yield PipelineEvent(
                    seq=seq,
                    stage=e["stage"],
                    event_type=e["event_type"],
                    payload=e.get("payload", {}),
                    message=e["message"],
                )
                seq += 1
            for cv in coverage:
                cv["search_log_ids"] = remap(cv.get("search_log_ids", []))
            for f in findings:
                f.search_log_ids = remap(f.search_log_ids)
            for f in findings:
                if f.statement in audited_stmts:
                    continue
                _, ev = audit_one(f)
                if ev is not None:
                    yield ev
                    seq += 1
        yield PipelineEvent(
            seq=seq,
            stage="auditor",
            event_type="stage_completed",
            payload={"released": len(passed), "intercepted": intercepted},
            message=f"复核完成：放行 {len(passed)} 条，拦截 {intercepted} 条",
        )
        seq += 1

        # Stage 1.5 · 确定性核对器（B 席架构升级：清单交代码，候选同门禁）
        yield PipelineEvent(
            seq=seq,
            stage="reconciler",
            event_type="stage_started",
            payload={"checks": len(reconciler.ALL_CHECKS)},
            message="确定性核对器：金额勾稽/校验值/提取人数/冻结期限/词表缺口",
        )
        seq += 1
        recon_candidates = reconciler.run(
            materials, existing=passed, rules=rules, crime_id=crime_id
        )
        recon_passed = 0
        for rc in recon_candidates:
            rf = builder.to_finding(rc)
            # gap 候选 grounding：核对器无检索动作，挂该要件的真实检索日志（D19 账本存在性）
            if not rf.search_log_ids and rf.type == "gap" and rf.rule_ref.startswith("R-"):
                elm = rf.rule_ref.rsplit("-", 1)[-1]
                if elm in element_logs:
                    rf.search_log_ids = [element_logs[elm]]
            locate_one(rf)
            sub_passed, sub_inter, sub_events = auditor.review([rf])
            if sub_events:
                e = sub_events[0]
                e.seq = seq
                yield e
                seq += 1
            passed.extend(sub_passed)
            intercepted += sub_inter
            recon_passed += len(sub_passed)
        yield PipelineEvent(
            seq=seq,
            stage="reconciler",
            event_type="stage_completed",
            payload={"candidates": len(recon_candidates), "passed": recon_passed},
            message=f"核对完成：产出 {len(recon_candidates)} 条确定性候选，{recon_passed} 条通过门禁",
        )
        seq += 1

    # The structural Auditor checks provenance, not whether a cited paragraph
    # supports the proposed conclusion. Review the surviving cited candidates
    # in batches once, after both Builder and Reconciler have contributed.
    semantic_result = None
    if not mock and not scoped_review_enabled:
        yield PipelineEvent(
            seq=seq,
            stage="auditor",
            event_type="stage_started",
            payload={"mode": "semantic", "candidates": len(passed)},
            message="独立内容复核：逐条核对引文是否支撑结论",
        )
        seq += 1
        semantic_result = semantic_audit.review(passed, materials, rules, crime_id)
        if semantic_result.performed:
            passed = semantic_result.findings
            intercepted += len(semantic_result.rejected)
            for finding, reason in semantic_result.rejected:
                yield PipelineEvent(
                    seq=seq,
                    stage="auditor",
                    event_type="finding_intercepted",
                    payload={
                        "reason": "semantic_unsupported",
                        "type": finding.type,
                        "statement_head": finding.statement[:40],
                        "detail": reason,
                    },
                    message=f"内容复核拦截 [{finding.type}] {finding.statement[:24]}…：{reason}",
                )
                seq += 1
        yield PipelineEvent(
            seq=seq,
            stage="auditor",
            event_type="stage_completed",
            payload={
                "mode": "semantic",
                "performed": semantic_result.performed,
                "rejected": len(semantic_result.rejected),
                "uncertain": [
                    {"statement_head": finding.statement[:40], "reason": reason}
                    for finding, reason in semantic_result.uncertain
                ],
                "engine": (
                    f"{semantic_result.provider}/{semantic_result.model}"
                    if semantic_result.performed
                    else "unavailable"
                ),
                "error": semantic_result.error,
            },
            message=(
                f"独立内容复核完成：拦截 {len(semantic_result.rejected)} 条，"
                f"待人工核对 {len(semantic_result.uncertain)} 条"
                if semantic_result.performed
                else "独立内容复核不可用：保留来源校验结果，未宣称完成语义审计"
            ),
        )
        seq += 1

    scoped_result = None
    if not mock and scoped_review_enabled and passed:
        yield PipelineEvent(
            seq=seq,
            stage="auditor",
            event_type="stage_started",
            payload={"mode": "scoped", "candidates": len(passed)},
            message="分层复核：逐条核对材料、结论和重复争点",
        )
        seq += 1
        scoped_result = scoped_review.review(passed, materials, rules, crime_id)
        passed = scoped_result.findings
        if scoped_result.performed:
            intercepted += len(scoped_result.rejected)
            for finding, reason in scoped_result.rejected:
                yield PipelineEvent(
                    seq=seq,
                    stage="auditor",
                    event_type="finding_intercepted",
                    payload={
                        "reason": "scoped_review",
                        "type": finding.type,
                        "statement_head": finding.statement[:40],
                        "detail": reason,
                    },
                    message=f"分层复核转待核或去重 [{finding.type}] {finding.statement[:24]}…",
                )
                seq += 1
        yield PipelineEvent(
            seq=seq,
            stage="auditor",
            event_type="stage_completed",
            payload={
                "mode": "scoped",
                "performed": scoped_result.performed,
                "confirmed": len(scoped_result.findings),
                "pending": len(scoped_result.pending),
                "duplicate_groups": scoped_result.duplicate_groups,
                "calls": scoped_result.calls,
                "error": scoped_result.error,
            },
            message=(
                f"分层复核完成：确认 {len(scoped_result.findings)} 条，"
                f"待人工核验 {len(scoped_result.pending)} 条"
                if scoped_result.performed
                else (
                    f"分层复核不可用：{len(scoped_result.pending)} 条未经复核候选"
                    "转待人工处理，已记录错误"
                )
            ),
        )
        seq += 1

    # Stage 4 · Adjudicator（完整性门/去重/排序）
    yield PipelineEvent(
        seq=seq,
        stage="adjudicator",
        event_type="stage_started",
        message="Adjudicator 裁决：完整性门 / 去重 / 严重度排序",
    )
    seq += 1
    # Stage 4 · Adjudicator（完整性门/金额豁免否决/去重/排序）
    from .agents.reconciler import amount_exemptions

    adj = Adjudicator(
        rules, crime_id, locator.search_logs, amount_exemptions=amount_exemptions(materials)
    )
    final, j_events, _esc = adj.adjudicate(passed, coverage)
    for e in j_events:
        e.seq = seq
        yield e
        seq += 1
    for i, f in enumerate(final, 1):
        f.finding_id = f"F-{case_id}-{i:02d}"

    # Stage 4.2 · 正向印证 + 链闭合度（D28）——从"只查矛盾"到"也看相互支撑"。
    # 此前 corroboration 模块只有测试在调、不在运行链路上（与 #1 同类缺陷），
    # 现由流水线直出：印证对 + 闭合度随事件流外发，并进 RunOutcome 与 API 详情。
    element_evidence_map = {
        cv.get("element_id"): cv.get("linked_material_ids") or []
        for cv in coverage
        if cv.get("linked_material_ids")
    }
    corr_pairs = find_corroboration_pairs(materials, element_evidence_map)
    strong_pairs = sum(1 for p in corr_pairs if p.strength == "strong")
    closure = chain_closure_score(coverage, corr_pairs)
    yield PipelineEvent(
        seq=seq,
        stage="corroboration",
        event_type="stage_started",
        payload={"elements_with_evidence": len(element_evidence_map)},
        message=f"正向印证建模：{len(element_evidence_map)} 个要件的关联证据两两比对"
        "（跨类印证 / 同类互证）",
    )
    seq += 1
    yield PipelineEvent(
        seq=seq,
        stage="corroboration",
        event_type="stage_completed",
        payload={"pairs": len(corr_pairs), "strong_pairs": strong_pairs, **closure},
        message=(
            f"印证完成：{len(corr_pairs)} 组印证对（强跨类 {strong_pairs} 组），"
            f"链闭合度 {closure['closure_score']}（{closure['closure_level']}）"
        ),
    )
    seq += 1

    # Stage 4.5 · Jev 判断门（System 1 二意见：覆盖复核/严重度评分/升级门）。
    # 仅真实模式（Mock=零成本纪律）；并行调用、异常不阻断；结果记录进事件流，不改结论本体。
    if not mock:
        yield PipelineEvent(
            seq=seq,
            stage="jev",
            event_type="stage_started",
            message="Jev 判断门：覆盖二意见 / 严重度评分 / 升级门（System 1 并行）",
        )
        seq += 1
        try:
            from concurrent.futures import ThreadPoolExecutor

            from .jev import JevGates

            gates = JevGates()
            elm_desc = {
                e.get("element_id"): e.get("desc", "")
                for e in rules.get(crime_id, {}).get("elements", [])
            }
            crime_ctx = rules.get(crime_id, {}).get("crime_name", crime_id)

            def _jev_evt(slot, target, model_v, gr):
                agree = gr.choice == model_v
                payload = {
                    "slot": slot,
                    "target": target,
                    "model": model_v,
                    "jev": gr.choice,
                    "confidence": round(gr.confidence, 2),
                    "engine": gr.engine,
                    "degraded": gr.degraded,
                }
                msg = (
                    f"Jev {'一致' if agree else '不一致'}：{target} "
                    f"模型={model_v} / Jev={gr.choice}（conf {gr.confidence:.2f}）"
                )
                return payload, agree, msg

            escalations: list[tuple[str, str]] = []
            esc_count = 0
            # Jev 是不改写结论的二意见。大卷宗候选异常增多时限制
            # 每轮判断调用，优先复核有引文的矛盾/程序问题。
            severity_targets = sorted(final, key=lambda f: f.type == "gap")[:12]
            with ThreadPoolExecutor(max_workers=6) as pool:
                cov_jobs = {
                    cv["element_id"]: pool.submit(
                        gates.coverage_verdict,
                        elm_desc.get(cv["element_id"], cv["element_id"]),
                        (cv.get("note") or "")[:400],
                    )
                    for cv in coverage
                }
                sev_jobs = {
                    f.finding_id: pool.submit(gates.severity_score, f.statement, crime_ctx)
                    for f in severity_targets
                }
                for cv in coverage:
                    gr = cov_jobs[cv["element_id"]].result()
                    if gr.degraded:
                        yield PipelineEvent(
                            seq=seq,
                            stage="jev",
                            event_type="jev_degraded",
                            payload={
                                "slot": "coverage",
                                "reason": gr.degrade_reason,
                                "engine": gr.engine,
                            },
                            message=f"Jev 不可用已降级 LLM（覆盖插槽）：{gr.degrade_reason[:40]}",
                        )
                        seq += 1
                    payload, agree, msg = _jev_evt(
                        "coverage", cv["element_id"], cv.get("verdict", ""), gr
                    )
                    yield PipelineEvent(
                        seq=seq, stage="jev", event_type="jev_review", payload=payload, message=msg
                    )
                    seq += 1
                    if not agree:
                        escalations.append(
                            (
                                f"覆盖判定{cv['element_id']}：模型={cv.get('verdict')}"
                                f" vs Jev={gr.choice}",
                                f"coverage:{cv['element_id']}",
                            )
                        )
                for f in severity_targets:
                    gr = sev_jobs[f.finding_id].result()
                    if gr.degraded:
                        yield PipelineEvent(
                            seq=seq,
                            stage="jev",
                            event_type="jev_degraded",
                            payload={
                                "slot": "severity",
                                "reason": gr.degrade_reason,
                                "engine": gr.engine,
                            },
                            message=f"Jev 不可用已降级 LLM（严重度插槽）：{gr.degrade_reason[:40]}",
                        )
                        seq += 1
                    payload, agree, msg = _jev_evt("severity", f.finding_id, f.severity, gr)
                    yield PipelineEvent(
                        seq=seq, stage="jev", event_type="jev_review", payload=payload, message=msg
                    )
                    seq += 1
                    if not agree:
                        escalations.append(
                            (
                                f"严重度{f.finding_id}：模型={f.severity} vs Jev={gr.choice}",
                                f"severity:{f.finding_id}",
                            )
                        )
                # 升级门：对二意见不一致项判是否送旗舰复审（封顶 5 条防长尾）
                for label, target in escalations[:5]:
                    gr = gates.escalate(label, crime_ctx)
                    if gr.choice == "escalate":
                        esc_count += 1
                    yield PipelineEvent(
                        seq=seq,
                        stage="jev",
                        event_type="jev_review",
                        payload={
                            "slot": "escalate",
                            "target": target,
                            "jev": gr.choice,
                            "confidence": round(gr.confidence, 2),
                            "engine": gr.engine,
                            "degraded": gr.degraded,
                        },
                        message=(
                            f"升级门：{target} → "
                            + ("建议升级旗舰复审" if gr.choice == "escalate" else "维持现状")
                            + f"（conf {gr.confidence:.2f}）"
                        ),
                    )
                    seq += 1
            yield PipelineEvent(
                seq=seq,
                stage="jev",
                event_type="stage_completed",
                payload={
                    "coverage_slots": len(coverage),
                    "severity_slots": len(severity_targets),
                    "severity_total": len(final),
                    "escalations": esc_count,
                },
                message=(
                    f"判断门完成：覆盖 {len(coverage)} 项 / 严重度 "
                    f"{len(severity_targets)}/{len(final)} 条复核，"
                    f"升级建议 {esc_count} 条"
                ),
            )
            seq += 1
        except Exception as e:  # 判断门异常不阻断案审主流程
            yield PipelineEvent(
                seq=seq,
                stage="jev",
                event_type="stage_completed",
                payload={"error": str(e)[:80]},
                message=f"判断门异常已跳过（不影响结论）：{type(e).__name__}",
            )
            seq += 1

    # Stage 5 · 审计记录
    auditor_model = (
        f"{scoped_result.provider}/{scoped_result.model}"
        if scoped_result and scoped_result.performed
        else (
            f"{semantic_result.provider}/{semantic_result.model}"
            if semantic_result and semantic_result.performed
            else "python/structural-only"
        )
    )
    models = {
        "builder": f"{b_meta['provider']}/{b_meta['model']}",
        "auditor": auditor_model,
    }
    record = make_record(
        case_id=case_id,
        models=models,
        prompt_versions={
            "builder": b_meta["prompt_version"],
            "auditor": (
                scoped_result.prompt_version
                if scoped_result and scoped_result.performed
                else (
                    semantic_result.prompt_version
                    if semantic_result and semantic_result.performed
                    else "none"
                )
            ),
        },
        conclusions=final,
        intercepted=intercepted,
        escalation_count=0,
        search_logs=locator.search_logs,
    )
    yield RunOutcome(
        findings=final,
        coverage=coverage,
        record=record,
        search_logs=locator.search_logs,
        corroboration=[p.to_dict() for p in corr_pairs],
        closure=closure,
        pending_review=(scoped_result.pending if scoped_result else []),
    )


def review(
    materials: list[dict],
    rules: dict,
    crime_id: str,
    case_id: str,
    fixture: dict | None = None,
    mock: bool = False,
):
    """执行一次完整案审（收集版）。返回 (findings, coverage, events, audit_record, search_logs)。

    与 API/SSE 共用 review_iter 单实现，本函数仅收集事件供 CLI/测试一次性取用。
    """
    events: list[PipelineEvent] = []
    outcome: RunOutcome | None = None
    for item in review_iter(materials, rules, crime_id, case_id, fixture=fixture, mock=mock):
        if isinstance(item, PipelineEvent):
            events.append(item)
        else:
            outcome = item
    assert outcome is not None, "review_iter 必然产出 RunOutcome"
    return outcome.findings, outcome.coverage, events, outcome.record, outcome.search_logs


def datetime_now_ts() -> float:
    from time import time

    return time()
