"""盲测一键通道测试（D24 BLIND 命名空间）。

覆盖：卷宗目录 → BLIND 命名空间落盘（隔离于 A/B/C）→ 流水线跑通 →
报告含全部必备章节与实跑数字 → 批次名进文件名（同目录多次盲测不互相覆盖）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import blindtest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SRC_DOCX = ROOT / "data" / "cases" / "A" / "docx" / "01_受案登记表.docx"


@pytest.fixture
def blind_env(tmp_path, monkeypatch):
    """隔离数据目录：盲测产物落 tmp，仓库数据零触碰。"""
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RULES", str(ROOT / "data" / "standards" / "element_rules.yaml"))
    dossier = tmp_path / "卷宗"
    dossier.mkdir()
    (dossier / SRC_DOCX.name).write_bytes(SRC_DOCX.read_bytes())
    return tmp_path, dossier


def test_ingest_lands_in_blind_namespace_and_isolated(blind_env):
    tmp_path, dossier = blind_env
    materials, previews, meta = blindtest.ingest_dossier(dossier, "crime224", "2026-10-05-蒋老师")

    sid = meta["session_id"]
    session_dir = tmp_path / "cases" / "BLIND" / "sessions" / sid
    assert (session_dir / "materials.json").exists()
    assert meta["label"] == "2026-10-05-蒋老师" and meta["anonymous"] is True
    assert meta["crime_id"] == "crime224"
    assert all(m["case_id"] == "BLIND" for m in materials)
    assert all(m["material_id"].startswith(f"BLIND-{sid}-") for m in materials)
    assert all(
        m["source_file"] == f"data/cases/BLIND/sessions/{sid}/{SRC_DOCX.name}" for m in materials
    )
    assert (session_dir / SRC_DOCX.name).exists()  # 卷宗原件留档进会话目录
    assert previews and previews[0]["segments"] >= 1
    # 隔离：正式案例目录一份都没动
    assert not (tmp_path / "cases" / "A").exists()


def test_two_batches_do_not_overwrite_each_other(blind_env):
    """两次盲测各成会话、互不覆盖——与 API /sessions 同一布局（共享槽的老毛病）。"""
    tmp_path, dossier = blind_env
    _, _, m1 = blindtest.ingest_dossier(dossier, "crime224", "第一批")
    _, _, m2 = blindtest.ingest_dossier(dossier, "crime224", "第二批")
    assert m1["session_id"] != m2["session_id"]
    root = tmp_path / "cases" / "BLIND" / "sessions"
    assert (root / m1["session_id"] / "materials.json").exists()
    assert (root / m2["session_id"] / "materials.json").exists()


def test_report_contains_required_sections(blind_env):
    tmp_path, dossier = blind_env
    materials, previews, meta = blindtest.ingest_dossier(dossier, "crime224", "冒烟")
    rules = blindtest.load_rules(blindtest._rules_path())
    outcome, events, elapsed = blindtest.run_pipeline(materials, "crime224", mock=True, rules=rules)
    report = blindtest.render_report(
        "冒烟", meta, previews, outcome, events, elapsed, True, rules=rules
    )

    # 必备章节：声明 / 解析 / 覆盖看板 / 总览 / 闭合度 / 三类结论 / 审计可复核
    for section in (
        "数据与结论声明",
        "卷宗解析结果",
        "要件覆盖看板",
        "结论总览",
        "证据链闭合度",
        "要件证据缺口",
        "材料间事实冲突",
        "取证程序瑕疵",
        "审计与可复核性",
    ):
        assert section in report, f"报告缺少章节：{section}"
    # 章节编号全用中文数字，不得中阿混用（交付件观感）
    import re as _re

    assert not _re.search(r"^## \d+、", report, _re.M)
    assert "## 四、证据链闭合度" in report
    # 实跑数字与隔离口径在场
    assert "data/cases/BLIND/" in report
    assert outcome.record.conclusions_sha256[:16] in report
    assert "拦截" in report and "引注溯源" in report
    # 没有复放数据的卷宗：Mock 如实空，报告必须如实写 0 而不是编结论
    assert f"放行 {len(outcome.findings)} 条" in report
    assert "必须经办案人员" in report  # 人工复核声明不可省


def test_coverage_board_renders_element_labels_and_five_states():
    """要件覆盖看板：要件号带中文说明（非技术人员读得懂）+ 五态标注齐全。"""
    from types import SimpleNamespace

    rules = {
        "crime224": {
            "elements": [
                {"element_id": "elm1", "desc": "主体身份与刑事责任能力"},
                {"element_id": "elm2", "desc": "虚构事实隐瞒真相骗取财物"},
            ]
        }
    }
    outcome = SimpleNamespace(
        findings=[],
        coverage=[
            {"element_id": "elm1", "verdict": "partial", "note": "仅有自报年龄，缺户籍证明"},
            {"element_id": "elm2", "verdict": "not_applicable", "note": "本案无需考察"},
            {"element_id": "elm3", "verdict": "disputed", "note": "学理有争议"},
        ],
        closure={
            "closure_score": 0.5,
            "closure_level": "部分闭合",
            "total_elements": 3,
            "broken_elements": ["elm1(partial)", "elm2(missing)"],
        },
        corroboration=[],
        search_logs=[],
        record=SimpleNamespace(
            conclusions_sha256="a" * 64, intercepted=0, models={}, prompt_versions={}
        ),
    )
    report = blindtest.render_report(
        "看板", {"crime_id": "crime224"}, [], outcome, [], 1.0, True, rules=rules
    )

    assert "elm1（主体身份与刑事责任能力）" in report  # 要件号带说明
    assert "🟡 部分覆盖" in report and "⚪ 无需考察" in report and "🔵 存在争议" in report
    assert "部分闭合要件：elm1（主体身份与刑事责任能力）" in report
    assert "完全缺失要件：elm2" in report  # partial 与 missing 分开表述


def test_session_name_keeps_reports_apart(blind_env):
    """批次名进会话目录与文件名——多次盲测回流互不覆盖。"""
    tmp_path, dossier = blind_env
    materials, previews, meta = blindtest.ingest_dossier(dossier, "crime224", "批次一")
    outcome, events, elapsed = blindtest.run_pipeline(materials, "crime224", mock=True)
    session_dir = tmp_path / "cases" / "BLIND" / "sessions" / meta["session_id"]
    for batch in ("批次一", "批次二"):
        (session_dir / f"blindtest_report_{batch}.md").write_text(
            blindtest.render_report(batch, meta, previews, outcome, events, elapsed, True),
            encoding="utf-8",
        )
    assert (session_dir / "blindtest_report_批次一.md").exists()
    assert (session_dir / "blindtest_report_批次二.md").exists()

    # 原始结果留档可复演：事件流完整在册
    run = json.loads(json.dumps({"events": [e.model_dump(mode="json") for e in events]}))
    stages = {e["stage"] for e in run["events"]}
    assert {"builder", "auditor", "adjudicator", "corroboration"} <= stages


def test_slug_makes_batch_filename_safe():
    assert blindtest._slug("蒋老师 盲测/第一批") == "蒋老师-盲测-第一批"
    assert blindtest._slug("   ").startswith("batch-")
