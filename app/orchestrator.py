"""印证 · 案审编排流水线（受 LangGraph 启发的轻量状态机，P1 可平滑升级）— 刘政地盘。

检索日志前置 → Builder（引用日志id）→ Locator 定位（claim→verified）→
Auditor（拦截）→ Adjudicator（完整性门/去重/排序）→ 审计记录。
全程发射 PipelineEvent，供前端"多智能体协作可视化"。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from .agents import builder
from .agents.adjudicator import Adjudicator
from .agents.auditor import Auditor
from .audit import make_record
from .config import MODEL_ROUTES
from .evidence.locator import Locator
from .knowledge import BM25Index
from .schemas import AuditRecord, PipelineEvent, SearchLog

AUDITOR_PROMPT_VERSION = "auditor-v0.4"


@dataclass
class RunOutcome:
    """一次案审的最终产物（review_iter 的收尾产出）。"""
    findings: list
    coverage: list
    record: AuditRecord
    search_logs: list[SearchLog]


def load_materials(path: str | Path) -> list[dict]:
    """加载契约 §1 段落级 Material 列表。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_rules(path: str | Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def review_iter(materials: list[dict], rules: dict, crime_id: str, case_id: str,
                fixture: dict | None = None, mock: bool = False, run_id: str | None = None):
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
        q = f"{e.get('element_id','')} {e.get('desc','')} {crime_name}"
        hits = mat_index.search(q, k=5)
        element_logs[e["element_id"]] = locator.log_search(
            q, [{"material_id": mid, "score": score} for mid, score in hits])
        if not hits:
            yield PipelineEvent(seq=seq, stage="builder", event_type="stage_started",
                                payload={"element_id": e["element_id"], "query": q,
                                         "zero_hit": True},
                                message=f"要件 {e.get('element_id')} 检索零命中（真实 BM25 结果）：{q[:24]}…")
            seq += 1

    def remap(ids: list[str]) -> list[str]:
        """fixture 占位符（L:elmN）→ 真实日志 id；真实模式直接透传。"""
        return [element_logs.get(i.replace("L:", ""), i) for i in ids]

    # Stage 1 · Builder（引用日志 id）
    findings, coverage, b_events, b_meta = builder.build(
        materials, rules, crime_id, run_id, list(element_logs.values()),
        fixture=fixture, mock=mock)
    for e in b_events:
        yield PipelineEvent(seq=seq, stage=e["stage"], event_type=e["event_type"],
                            payload=e.get("payload", {}), message=e["message"])
        seq += 1
    # 覆盖判定的日志占位符重映射
    for cv in coverage:
        cv["search_log_ids"] = remap(cv.get("search_log_ids", []))
    for f in findings:
        f.search_log_ids = remap(f.search_log_ids)

    # Stage 2 · Locator 定位：claim → verified（conflict/procedure 类）
    for f in findings:
        if f.type == "gap":
            continue
        verified_cits = []
        for cit in f.citations:
            v = locator.locate(cit.quoted_text, prefer_material=cit.material_id)
            verified_cits.append(v if v else cit)   # 定位失败保留 claim 态 → Auditor 拦
        f.citations = verified_cits

    # Stage 3 · Auditor（拦截）
    yield PipelineEvent(seq=seq, stage="auditor", event_type="stage_started",
                        message="Auditor 幻觉护栏复核：引用定位与日志对账")
    seq += 1
    auditor = Auditor(rules, crime_id, locator.search_logs)
    passed, intercepted, a_events = auditor.review(findings)
    for e in a_events:
        e.seq = seq          # 子模块内部 seq 重编为全局递增（SSE Last-Event-ID 语义要求）
        yield e
        seq += 1

    # Stage 4 · Adjudicator（完整性门/去重/排序）
    yield PipelineEvent(seq=seq, stage="adjudicator", event_type="stage_started",
                        message="Adjudicator 裁决：完整性门 / 去重 / 严重度排序")
    seq += 1
    adj = Adjudicator(rules, crime_id, locator.search_logs)
    final, j_events, _esc = adj.adjudicate(passed, coverage)
    for e in j_events:
        e.seq = seq
        yield e
        seq += 1
    for i, f in enumerate(final, 1):
        f.finding_id = f"F-{case_id}-{i:02d}"

    # Stage 5 · 审计记录
    models = {"builder": f"{b_meta['provider']}/{b_meta['model']}",
              "auditor": f"{MODEL_ROUTES['auditor'].provider}/{MODEL_ROUTES['auditor'].model}"}
    record = make_record(
        case_id=case_id, models=models,
        prompt_versions={"builder": b_meta["prompt_version"], "auditor": AUDITOR_PROMPT_VERSION},
        conclusions=final, intercepted=intercepted, escalation_count=0,
        search_logs=locator.search_logs,
    )
    yield RunOutcome(findings=final, coverage=coverage, record=record,
                     search_logs=locator.search_logs)


def review(materials: list[dict], rules: dict, crime_id: str, case_id: str,
           fixture: dict | None = None, mock: bool = False):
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
