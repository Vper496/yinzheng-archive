"""印证 · 盲测一键通道（D24 盲测命名空间 CaseId=BLIND）。

用法：
    python blindtest.py <卷宗目录> <crime_id> [--batch 批次名] [--mock] [--chunked]

一条命令走完：解析卷宗 → 落 data/cases/BLIND/ → 跑完整案审流水线（五阶段）→
出盲测报告 data/cases/BLIND/blindtest_report_<批次>.md。

隔离纪律（D24）：盲测卷宗一律落 BLIND 命名空间，与正式案例 A/B/C 数据空间隔离；
报告文件名携带批次，同一目录可回流多次盲测而互不覆盖。

如实口径：报告正文显著标注数据来源（合成/委托方提供）与"结论需人工复核"，
检出率与陷阱表现按本轮实跑数字写，不做任何美化。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.ingest.parser import parse_docx  # noqa: E402
from app.orchestrator import load_rules, review_iter  # noqa: E402
from app.schemas import PipelineEvent  # noqa: E402

ROOT = Path(__file__).resolve().parent
CASE_ID = "BLIND"  # Material.case_id（D24 盲测命名空间）


def _data_dir() -> Path:
    """数据根目录。与 API 同源：YINZHENG_DATA 可指向隔离目录（测试/演示用）。"""
    env = os.environ.get("YINZHENG_DATA", "data")
    path = Path(env)
    return path if path.is_absolute() else ROOT / path


def _session_dir(sid: str) -> Path:
    """一次盲测 = 一个会话目录（与 API 的 /sessions 同一布局，互不覆盖）。

    data/cases/BLIND/sessions/<sid>/ —— 两个批次同时跑不会互相挤掉。
    """
    return _data_dir() / "cases" / CASE_ID / "sessions" / _slug(sid)


def _rules_path() -> Path:
    """规则表路径。YINZHENG_RULES 优先（与 API 同源），否则取数据目录内标准表。"""
    env = os.environ.get("YINZHENG_RULES")
    return Path(env) if env else _data_dir() / "standards" / "element_rules.yaml"


def _slug(text: str) -> str:
    """会话/批次名 → 目录与文件名安全串。"""
    cleaned = re.sub(r"[^\w\u4e00-\u9fa5-]+", "-", text.strip()).strip("-")
    return cleaned or f"batch-{datetime.now():%Y%m%d%H%M}"


def ingest_dossier(dossier: Path, crime_id: str, batch: str) -> tuple[list[dict], list[dict], dict]:
    """解析卷宗目录下全部 docx（按文件名排序定 doc_seq），落该批次的会话目录。"""
    docs = sorted(p for p in dossier.glob("*.docx") if not p.name.startswith("~$"))
    if not docs:
        raise SystemExit(f"卷宗目录内未找到 docx：{dossier}")
    sid = uuid.uuid4().hex[:12]
    session_dir = _session_dir(sid)
    session_dir.mkdir(parents=True, exist_ok=True)
    materials, previews = [], []
    for doc_seq, src in enumerate(docs, 1):
        target = session_dir / src.name
        target.write_bytes(src.read_bytes())  # 卷宗原件留档进会话目录
        mats = parse_docx(str(target), CASE_ID, doc_seq, session_id=sid)
        for m in mats:
            # source_file 指向会话目录内的真实位置（契约 §1.1 规则 4 要求
            # data/cases/{case_id}/ 前缀，此处比裸 BLIND/ 更精确）
            fixed = m.model_dump(mode="json")
            fixed["source_file"] = f"data/cases/{CASE_ID}/sessions/{sid}/{target.name}"
            materials.append(type(m)(**fixed))
        previews.append(
            {
                "file": src.name,
                "doc_type": mats[0].doc_type if mats else None,
                "segments": len(mats),
            }
        )
    (session_dir / "materials.json").write_text(
        json.dumps([m.model_dump(mode="json") for m in materials], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    meta = {
        "session_id": sid,
        "case_id": CASE_ID,
        "crime_id": crime_id,
        "label": batch,
        "anonymous": True,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "source_dir": str(dossier),
        "source_files": [p.name for p in docs],
    }
    (session_dir / "case_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return [m.model_dump(mode="json") for m in materials], previews, meta


def run_pipeline(materials: list[dict], crime_id: str, mock: bool, rules: dict | None = None):
    """跑完整流水线，收集事件与收尾产物。rules 未传则按标准表路径加载。"""
    if rules is None:
        rules = load_rules(_rules_path())
    events, outcome = [], None
    t0 = time.time()
    for item in review_iter(materials, rules, crime_id, CASE_ID, mock=mock):
        if isinstance(item, PipelineEvent):
            events.append(item)
        else:
            outcome = item
    return outcome, events, time.time() - t0


def _stage_events(events: list[PipelineEvent], stage: str) -> list[PipelineEvent]:
    return [e for e in events if e.stage == stage]


_CN_NUM = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九"}
_VERDICT_MARK = {
    "covered": "🟢 已覆盖",
    "partial": "🟡 部分覆盖",
    "missing": "🔴 未覆盖",
    "not_applicable": "⚪ 无需考察",
    "disputed": "🔵 存在争议",
}


def _element_labels(rules: dict, crime_id: str) -> dict[str, str]:
    """要件号 → 「要件号（要件说明）」，让非技术人员也读得懂闭合度表。"""
    out: dict[str, str] = {}
    for e in rules.get(crime_id, {}).get("elements", []):
        eid, desc = e.get("element_id", ""), (e.get("desc") or "").strip()
        out[eid] = (
            f"{eid}（{desc[:18]}…）" if len(desc) > 18 else (f"{eid}（{desc}）" if desc else eid)
        )
    return out


def render_report(
    batch: str,
    meta: dict,
    previews: list,
    outcome,
    events: list,
    elapsed: float,
    mock: bool,
    rules: dict | None = None,
) -> str:
    """生成盲测报告（Markdown）。数字全部来自本轮实跑，不做修饰。"""
    findings = outcome.findings
    record = outcome.record
    crime_id = meta.get("crime_id", "")
    elm_label = _element_labels(rules or {}, crime_id)
    by_type: dict[str, list] = {"gap": [], "conflict": [], "procedure": []}
    for f in findings:
        by_type.setdefault(f.type, []).append(f)

    verified = sum(1 for f in findings for c in f.citations if c.is_verified)
    total_cites = sum(len(f.citations) for f in findings)
    closure = outcome.closure or {}
    corr = outcome.corroboration or []
    review_basis = {}
    for e in _stage_events(events, "auditor"):
        if e.event_type == "stage_started" and e.payload.get("review_basis"):
            review_basis = e.payload["review_basis"]

    lines = [
        f"# 印证 · 盲测报告（批次：{batch}）",
        "",
        f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
        f"- 匿名会话：`{meta.get('session_id', '—')}`（落 `data/cases/{CASE_ID}/sessions/`，"
        "与正式案例 A/B/C 数据空间隔离，D24）",
        f"- 罪名规则表：`{crime_id}`",
        f"- 卷宗来源：{meta.get('source_dir', '—')}（{len(previews)} 份文书 / {sum(p['segments'] for p in previews)} 段材料）",
        f"- 运行模式：{'Mock 复放（无模型调用）' if mock else '真实大模型'} ｜ 耗时 {elapsed:.0f}s",
        "",
        "> **数据与结论声明**：本报告由「印证」系统自动产出，线索与结论**必须经办案人员"
        "复核**后方可使用。卷宗若为合成或委托方提供，其真实性由提供方负责；系统只做"
        "条文与材料间的机械核对，不代表任何法律意见。",
        "",
        "## 一、卷宗解析结果",
        "",
        "| 文书 | 类型 | 段数 |",
        "|---|---|---|",
    ]
    lines += [f"| {p['file']} | {p['doc_type']} | {p['segments']} |" for p in previews]

    lines += [
        "",
        "## 二、要件覆盖看板",
        "",
        "本案犯罪构成要件的证据覆盖情况（🔴 缺失 / 🟡 部分 / 🟢 已覆盖 / ⚪ 无需考察 / 🔵 存在争议）：",
        "",
        "| 要件 | 覆盖 | 说明 |",
        "|---|---|---|",
    ]
    for cv in outcome.coverage:
        eid = cv.get("element_id", "")
        note = (cv.get("note") or "").replace("\n", " ")
        lines.append(
            f"| {elm_label.get(eid, eid)} | {_VERDICT_MARK.get(cv.get('verdict', ''), cv.get('verdict', ''))} "
            f"| {note[:70]}{'…' if len(note) > 70 else ''} |"
        )
    if not outcome.coverage:
        lines.append("| （本轮未产出覆盖判定） | — | — |")

    lines += [
        "",
        "## 三、结论总览",
        "",
        f"放行 {len(findings)} 条 ｜ 拦截 {record.intercepted} 条（幻觉护栏）｜ "
        f"引注溯源 {verified}/{total_cites}",
        "",
        "| 类型 | 口径 | 条数 |",
        "|---|---|---|",
        f"| `gap` | 要件证据缺口 | {len(by_type['gap'])} |",
        f"| `conflict` | 材料间事实冲突 | {len(by_type['conflict'])} |",
        f"| `procedure` | 取证程序瑕疵 | {len(by_type['procedure'])} |",
        "",
    ]
    if review_basis:
        types = "、".join(review_basis.get("evidence_types", []))
        lines += [
            f"分类审查依据（八大法定证据）：{types}（{review_basis.get('context_chars', 0)} 字符已随行复核）",
            "",
        ]

    if closure:
        partial = [
            b.replace("(partial)", "")
            for b in closure.get("broken_elements") or []
            if b.endswith("(partial)")
        ]
        missing = [
            b.replace("(missing)", "")
            for b in closure.get("broken_elements") or []
            if b.endswith("(missing)")
        ]
        lines += [
            "## 四、证据链闭合度",
            "",
            f"- 闭合度评分：**{closure.get('closure_score')}**（{closure.get('closure_level')}）",
            f"- 参与要件：{closure.get('total_elements')} 个",
            f"- 部分闭合要件：{'、'.join(elm_label.get(e, e) for e in partial) or '无'}",
            f"- 完全缺失要件：{'、'.join(elm_label.get(e, e) for e in missing) or '无'}",
            f"- 正向印证对：{len(corr)} 组"
            f"（强跨类 {sum(1 for p in corr if p.get('strength') == 'strong')} 组，"
            "跨类=客观证据×言词证据，证明力高于同类互证）",
            "",
        ]

    titles = {"gap": "要件证据缺口", "conflict": "材料间事实冲突", "procedure": "取证程序瑕疵"}
    for idx, ftype in enumerate(("gap", "conflict", "procedure"), start=5):
        lines += [f"## {_CN_NUM.get(idx, idx)}、{titles[ftype]}（{len(by_type[ftype])} 条）", ""]
        if not by_type[ftype]:
            lines += ["（本轮未检出）", ""]
            continue
        for i, f in enumerate(by_type[ftype], 1):
            lines += [
                f"### {i}. [{f.severity}] {f.statement}",
                "",
                f"- 规则依据：`{f.rule_ref}`",
                f"- 整改方向：{f.remediation}",
            ]
            for c in f.citations:
                loc = c.locator or {}
                lines += [
                    f"- 原文（{c.material_id}，定位 {loc.get('path', '—')} "
                    f"score={loc.get('score', '—')}）：「{c.quoted_text}」"
                ]
            lines += [""]

    if corr:
        lines += [
            "## 七、正向印证关系（证据间相互支撑）",
            "",
            "| 要件 | 材料 A | 材料 B | 强度 | 共享实体 |",
            "|---|---|---|---|---|",
        ]
        for p in corr[:30]:
            ents = "、".join(p.get("shared_entities", [])[:3])
            lines += [
                f"| {elm_label.get(p.get('element_id'), p.get('element_id'))} | {p.get('material_a')} | "
                f"{p.get('material_b')} | {p.get('strength')} | {ents} |"
            ]
        lines += [""]

    lines += [
        "## 八、审计与可复核性",
        "",
        f"- 结论集 SHA-256：`{record.conclusions_sha256}`",
        f"- 模型路由：{record.models}",
        f"- 提示词版本：{record.prompt_versions}",
        f"- 检索日志：{len(outcome.search_logs)} 条（逐要件真实 BM25 检索落账）",
        "",
        "> 事件流全量留档于同目录 `blindtest_run_<批次>.json`，可逐事件复演各阶段"
        "（builder → auditor → reconciler → adjudicator → corroboration → jev）。",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="印证 · 盲测一键通道（D24 BLIND 命名空间）")
    ap.add_argument("dossier", help="盲测卷宗目录（内含 docx）")
    ap.add_argument("crime_id", help="罪名规则表 id，如 crime266")
    ap.add_argument("--batch", default="", help="批次名（进报告文件名与元数据）")
    ap.add_argument("--mock", action="store_true", help="强制 Mock 复放（不调模型）")
    args = ap.parse_args()

    dossier = Path(args.dossier)
    if not dossier.is_dir():
        raise SystemExit(f"卷宗目录不存在：{dossier}")
    batch = _slug(args.batch or f"{dossier.name}-{datetime.now():%Y%m%d}")

    print(f"[1/4] 解析卷宗：{dossier}")
    materials, previews, meta = ingest_dossier(dossier, args.crime_id, batch)
    sid = meta["session_id"]
    print(
        f"      {len(previews)} 份文书 / {len(materials)} 段材料 "
        f"→ 会话 {sid}（data/cases/{CASE_ID}/sessions/{sid}/）"
    )

    print(f"[2/4] 跑完整案审流水线（{'Mock' if args.mock else '真实模型'}）…")
    rules = load_rules(_rules_path())
    outcome, events, elapsed = run_pipeline(materials, args.crime_id, args.mock, rules=rules)
    stages = sorted({e.stage for e in events})
    print(f"      {len(events)} 个事件，覆盖阶段：{', '.join(stages)}（{elapsed:.0f}s）")

    print("[3/4] 落档原始运行结果…")
    run_path = _session_dir(sid) / f"blindtest_run_{sid}.json"
    run_path.write_text(
        json.dumps(
            {
                "session_id": sid,
                "batch": batch,
                "meta": meta,
                "mock": args.mock,
                "elapsed_s": round(elapsed, 1),
                "findings": [f.model_dump(mode="json") for f in outcome.findings],
                "coverage": outcome.coverage,
                "closure": outcome.closure,
                "corroboration": outcome.corroboration,
                "events": [e.model_dump(mode="json") for e in events],
                "audit": outcome.record.model_dump(mode="json"),
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )

    print("[4/4] 生成盲测报告…")
    report = render_report(batch, meta, previews, outcome, events, elapsed, args.mock, rules=rules)
    report_path = _session_dir(sid) / f"blindtest_report_{sid}.md"
    report_path.write_text(report, encoding="utf-8")

    counts = {"gap": 0, "conflict": 0, "procedure": 0}
    for f in outcome.findings:
        counts[f.type] = counts.get(f.type, 0) + 1
    closure = outcome.closure or {}
    print(
        f"\n批次「{batch}」完成：放行 {len(outcome.findings)} 条"
        f"（缺口 {counts['gap']} / 冲突 {counts['conflict']} / 程序 {counts['procedure']}）"
        f"，拦截 {outcome.record.intercepted} 条，"
        f"链闭合度 {closure.get('closure_score', '—')}"
    )
    print(f"报告：{report_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
