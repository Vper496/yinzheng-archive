"""印证 · API 层测试（P0.5）——全程 mock=true 强制，绝不触发真实 LLM 调用。

覆盖契约核心：只读资源（案例/材料/规则）、案审运行三段式（POST 起跑 →
SSE 事件流 → 结论落取）、Mock 复放与如实空、错误码 {detail, code}、
docx 上传入库（YINZHENG_DATA 指向临时目录，不触碰仓库数据）。
"""

from __future__ import annotations

import hashlib
import importlib
import json
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.api.app import create_app  # noqa: E402
from app.api.runstore import RunExecutor, RunStore  # noqa: E402

API_MODULE = importlib.import_module("app.api.app")
ROOT = Path(__file__).resolve().parents[1]


def test_run_without_frozen_sources_never_uses_mutable_case_files(monkeypatch):
    from app.api.app import _materials_for_run
    from app.api.runstore import RunState

    def mutable_read(*_args):
        raise AssertionError("old run must not read replacement case sources")

    monkeypatch.setattr(API_MODULE, "_load_case_materials", mutable_read)
    monkeypatch.setattr(API_MODULE, "_load_session_materials", mutable_read)
    state = RunState("old-run", "A", True, "crime224", None)
    assert _materials_for_run(state, "old-run") is None


def _client() -> TestClient:
    return TestClient(create_app())


def test_health_and_mock_flag():
    with _client() as c:
        body = c.get("/api/v1/health").json()
        assert body["status"] == "ok"
        assert isinstance(body["mock"], bool) and "models" in body
        readiness = body["model_readiness"]
        assert readiness["review_required_roles"] == ["builder", "auditor"]
        assert readiness["document_required_role"] == "document"
        assert readiness["reachability"] == "not_checked"
        flag = c.get("/api/v1/mock/enabled").json()
        assert isinstance(flag["mock"], bool)


def test_explicit_real_mode_fails_closed_when_required_roles_are_unconfigured(monkeypatch):
    monkeypatch.setattr(
        API_MODULE,
        "llm_ready",
        lambda: {"builder": False, "auditor": False, "document": False, "adjudicator": False},
    )
    monkeypatch.delenv("YINZHENG_FORCE_MOCK", raising=False)
    with _client() as c:
        response = c.post("/api/v1/cases/A/runs", json={"mock": False})
    assert response.status_code == 503
    assert response.json()["code"] == "model_not_ready"
    assert "run_id" not in response.json()


def test_review_readiness_does_not_require_the_document_role(monkeypatch):
    monkeypatch.setattr(
        API_MODULE,
        "llm_ready",
        lambda: {"builder": True, "auditor": True, "document": False, "adjudicator": False},
    )
    with _client() as client:
        readiness = client.get("/api/v1/health").json()["model_readiness"]
    assert readiness["review_ready_for_real"] is True
    assert readiness["document_ready"] is False


def test_runstore_retains_active_runs_and_recovers_with_real_event_sequences(tmp_path):
    database = tmp_path / "runs.sqlite3"
    materials = [{"material_id": "BLIND-sid123-1-1", "text": "原文快照"}]
    store = RunStore(database, max_runs=0, max_events=2)
    state = store.create(
        "BLIND-sid123-run1",
        "BLIND",
        True,
        crime_id="crime266",
        session_id="sid123",
        materials=materials,
    )
    assert store.get(state.run_id) is state  # max_runs applies only to terminal history
    for seq in (1, 2, 3):
        assert store.push_event(state.run_id, {"seq": seq, "event_type": "stage_started"})
    assert [event["seq"] for event in state.events] == [2, 3]

    recovered = RunStore(database, max_runs=0, max_events=2)
    recovered.start_execution()
    restored = recovered.get(state.run_id)
    assert restored is not None
    assert restored.status == "interrupted"
    assert restored.crime_id == "crime266" and restored.session_id == "sid123"
    assert restored.materials == materials
    assert [event["seq"] for event in restored.events] == [2, 3]


def test_runstore_persists_identity_bound_checkpoints_and_error_class(tmp_path):
    database = tmp_path / "runs.sqlite3"
    store = RunStore(database)
    state = store.create("A-checkpoint", "A", True, crime_id="crime266")
    checkpoint = {
        "schema_version": "pipeline.checkpoint.v1",
        "run_id": state.run_id,
        "case_id": state.case_id,
        "crime_id": state.crime_id,
        "phase": "builder",
        "status": "partial",
        "payload": {},
        "stage_statuses": {"builder": "partial"},
    }
    assert store.save_checkpoint(state.run_id, checkpoint)
    wrong_case = {**checkpoint, "case_id": "B"}
    assert not store.save_checkpoint(state.run_id, wrong_case)
    assert state.checkpoint_status == "error"
    assert state.checkpoint_error_type == "ValueError"
    assert state.checkpoint == checkpoint  # Keep the last valid payload only.

    restarted_store = RunStore(database)
    restarted_store.start_execution()
    recovered = restarted_store.get(state.run_id)
    assert recovered is not None and recovered.status == "interrupted"
    assert recovered.checkpoint == checkpoint
    assert recovered.checkpoint_status == "error"
    assert recovered.checkpoint_error_type == "ValueError"


def test_run_detail_exposes_checkpoint_as_incomplete_not_final(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_RUNS_DB", str(tmp_path / "runs.sqlite3"))
    app = create_app()
    store = app.state.run_store
    store.start_execution()
    state = store.create("A-incomplete", "A", True, crime_id="crime224")
    checkpoint = {
        "schema_version": "pipeline.checkpoint.v1",
        "run_id": state.run_id,
        "case_id": state.case_id,
        "crime_id": state.crime_id,
        "phase": "builder",
        "status": "partial",
        "payload": {},
        "stage_statuses": {"builder": "partial"},
    }
    assert store.save_checkpoint(state.run_id, checkpoint)

    with TestClient(app) as client:
        response = client.get(f"/api/v1/runs/{state.run_id}")
    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "running" and body["completion_status"] == "incomplete"
    assert body["checkpoint"] == checkpoint
    assert body["stage_statuses"] == {"builder": "partial"}
    assert "coverage" not in body and "result_snapshot" not in body


def test_run_material_endpoint_uses_frozen_text_and_fails_without_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_RUNS_DB", str(tmp_path / "runs.sqlite3"))
    monkeypatch.delenv("YINZHENG_API_TOKEN", raising=False)
    app = create_app()
    materials = [{"material_id": "A-1-1", "text": "本轮冻结原文", "seq": 1}]
    state = app.state.run_store.create(
        "A-source-run", "A", True, crime_id="crime224", materials=materials
    )
    missing = app.state.run_store.create("A-old-source-run", "A", True, crime_id="crime224")

    def forbidden_mutable_load(*args):
        raise AssertionError("run source viewing must not read mutable case materials")

    monkeypatch.setattr(API_MODULE, "_load_case_materials", forbidden_mutable_load)
    with TestClient(app) as client:
        response = client.get(f"/api/v1/runs/{state.run_id}/materials")
        unavailable = client.get(f"/api/v1/runs/{missing.run_id}/materials")
    assert response.status_code == 200
    assert response.json()["items"] == materials
    assert response.json()["run_id"] == state.run_id
    assert unavailable.status_code == 409
    assert unavailable.json()["code"] == "run_source_snapshot_unavailable"


def test_legacy_blind_run_without_session_binding_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RUNS_DB", str(tmp_path / "runs.sqlite3"))
    app = create_app()
    store = app.state.run_store
    state = store.create(
        "BLIND-legacy-run", "BLIND", True, crime_id="crime224", materials=[{"text": "x"}]
    )
    store.finish(state.run_id, {"findings": [], "coverage": [], "record": {}, "search_logs": []})

    with TestClient(app) as client:
        details = client.get(f"/api/v1/runs/{state.run_id}")
        sources = client.get(f"/api/v1/runs/{state.run_id}/materials")
        document = client.post(f"/api/v1/runs/{state.run_id}/document")
    assert details.status_code == 404
    assert sources.status_code == 404
    assert document.status_code == 404


def test_document_parameters_use_frozen_rules_and_reject_missing_rules(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_RUNS_DB", str(tmp_path / "runs.sqlite3"))
    monkeypatch.delenv("YINZHENG_API_TOKEN", raising=False)
    app = create_app()
    store = app.state.run_store
    captured = []

    def generate(_case, crime_name, law_ref, _materials, **_kwargs):
        captured.append((crime_name, law_ref))
        return "冻结规则素材草稿", {
            "anchor_stats": {"total": 0, "verified": 0, "stripped": 0},
            "mock": True,
        }

    monkeypatch.setattr(API_MODULE.indictment, "generate", generate)
    for run_id, frozen_rule in (
        (
            "A-frozen-rule",
            {
                "crime_id": "crime224",
                "crime_name": "本轮罪名标签",
                "law_ref": "本轮法条参数",
                "source": "run_input_rules",
                "legal_review": "unverified",
            },
        ),
        ("A-no-frozen-rule", None),
    ):
        state = store.create(
            run_id,
            "A",
            True,
            crime_id="crime224",
            materials=[{"material_id": "A-1-1", "text": "本轮冻结文本", "seq": 1}],
        )
        snapshot = {"crime_id": state.crime_id}
        if frozen_rule is not None:
            snapshot["rule_context"] = frozen_rule
        store.finish(run_id, {"result_snapshot": snapshot, "findings": []})
        assert store.get(run_id).status == "done"
        assert store.get(run_id).result["result_snapshot"] == snapshot
    with TestClient(app) as client:
        response = client.post("/api/v1/runs/A-frozen-rule/document")
        unavailable = client.post("/api/v1/runs/A-no-frozen-rule/document")
    assert response.status_code == 200
    assert captured == [("本轮罪名标签", "本轮法条参数")]
    assert unavailable.status_code == 409
    assert unavailable.json()["code"] == "run_rule_snapshot_unavailable"


def test_app_factory_reuses_active_store_for_the_same_database(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_RUNS_DB", str(tmp_path / "runs.sqlite3"))
    first = create_app()
    state = first.state.run_store.create(
        "A-shared-run", "A", True, crime_id="crime224", materials=[{"text": "x"}]
    )
    second = create_app()
    assert second.state.run_store is first.state.run_store
    assert second.state.run_store.get(state.run_id).status == "running"


def test_run_sse_reports_a_retained_event_gap(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_RUNS_DB", str(tmp_path / "runs.sqlite3"))
    app = create_app()
    store = app.state.run_store
    store.max_events = 2
    state = store.create("A-gap-run", "A", True, crime_id="crime224", materials=[{"text": "x"}])
    for seq in (1, 2, 3):
        store.push_event(state.run_id, {"seq": seq, "event_type": "stage_started"})
    store.finish(state.run_id, {"record": {}, "completion_status": "incomplete"})

    with TestClient(app) as client:
        response = client.get(f"/api/v1/runs/{state.run_id}/events", headers={"Last-Event-ID": "0"})
    assert response.status_code == 200
    assert "event: gap" in response.text
    assert 'oldest_available_seq": 2' in response.text
    assert "id: 2\nevent: pipeline" in response.text
    assert "id: 3\nevent: pipeline" in response.text
    assert "event: done" in response.text


def test_run_executor_bounds_inflight_jobs():
    executor = RunExecutor(max_workers=1, queue_capacity=0)
    started = threading.Event()
    release = threading.Event()

    def block() -> None:
        started.set()
        release.wait(timeout=2)

    assert executor.submit(block, ())
    assert started.wait(timeout=1)
    assert not executor.submit(lambda: None, ())
    release.set()


def test_finding_routes_handle_historical_id_collisions(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_RUNS_DB", str(tmp_path / "runs.sqlite3"))
    app = create_app()
    store = app.state.run_store
    for run_id, label in (("A-history-one", "first"), ("A-history-two", "second")):
        store.create(run_id, "A", True, crime_id="crime224")
        store.finish(run_id, {"findings": [{"finding_id": "F-A-1", "label": label}]})

    with TestClient(app) as client:
        ambiguous = client.get("/api/v1/findings/F-A-1")
        scoped = client.get("/api/v1/runs/A-history-two/findings/F-A-1")
    assert ambiguous.status_code == 409
    assert ambiguous.json()["code"] == "ambiguous_finding"
    assert scoped.status_code == 200 and scoped.json()["label"] == "second"


def test_finding_lookup_skips_inaccessible_run_collisions(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RUNS_DB", str(tmp_path / "runs.sqlite3"))
    sid, token = "sid123", "session-capability-token"
    session_dir = tmp_path / "cases" / "BLIND" / "sessions" / sid
    session_dir.mkdir(parents=True)
    (session_dir / "case_meta.json").write_text(
        json.dumps({"session_token_sha256": hashlib.sha256(token.encode()).hexdigest()}),
        encoding="utf-8",
    )

    app = create_app()
    store = app.state.run_store
    allowed = store.create(
        f"BLIND-{sid}-allowed", "BLIND", True, crime_id="crime224", session_id=sid
    )
    store.finish(
        allowed.run_id,
        {"findings": [{"finding_id": "F-BLIND-1", "label": "allowed"}]},
    )
    hidden = store.create(
        "BLIND-other-hidden", "BLIND", True, crime_id="crime224", session_id="other1"
    )
    store.finish(
        hidden.run_id,
        {"findings": [{"finding_id": "F-BLIND-1", "label": "hidden"}]},
    )

    with TestClient(app) as client:
        headers = {"X-Session-Token": token}
        global_match = client.get("/api/v1/findings/F-BLIND-1", headers=headers)
        scoped_match = client.get(
            f"/api/v1/runs/{allowed.run_id}/findings/F-BLIND-1", headers=headers
        )
        hidden_without_capability = client.get("/api/v1/findings/F-BLIND-1")
        wrong_session = client.get(
            f"/api/v1/runs/{allowed.run_id}/findings/F-BLIND-1",
            headers={"X-Session-Token": "wrong"},
        )
    assert global_match.status_code == 200 and global_match.json()["label"] == "allowed"
    assert scoped_match.status_code == 200 and scoped_match.json()["label"] == "allowed"
    assert hidden_without_capability.status_code == 404
    assert wrong_session.status_code == 401


def test_cases_and_materials_and_rules():
    with _client() as c:
        cases = c.get("/api/v1/cases").json()
        assert {x["case_id"] for x in cases["items"]} == {"A", "B", "C"}
        counts = {x["case_id"]: x["material_count"] for x in cases["items"]}
        assert counts == {"A": 14, "B": 14, "C": 13}

        mats = c.get("/api/v1/cases/A/materials?limit=5").json()
        assert mats["total"] == 14 and len(mats["items"]) == 5
        one = c.get("/api/v1/materials/A-01-001").json()
        assert one["material_id"] == "A-01-001" and one["text"]
        assert c.get("/api/v1/materials/A-99-001").status_code == 404
        assert c.get("/api/v1/cases/X/materials").status_code == 404

        rules = c.get("/api/v1/rules/crime224").json()
        assert rules["crime_name"] == "合同诈骗罪" and rules["elements"]
        assert c.get("/api/v1/rules/crime999").status_code == 404


def test_mock_run_sse_findings():
    """Mock 复放可结束运输链路，但候选未经语义复核，不能变成确认结论。"""
    with _client() as c:
        r = c.post("/api/v1/cases/A/runs", json={"mock": True})
        assert r.status_code == 200
        run_id = r.json()["run_id"]
        assert r.json()["mock"] is True

        sse = c.get(f"/api/v1/runs/{run_id}/events")
        assert sse.status_code == 200
        assert sse.headers["content-type"].startswith("text/event-stream")
        text = sse.text
        assert "event: pipeline" in text and "event: done" in text
        # done 运输帧沿用最后游标；业务事件自身的 seq 仍全局递增不重复。
        seqs = [int(line[4:]) for line in text.splitlines() if line.startswith("id: ")]
        assert seqs == sorted(seqs)
        # D21 事件结构：event_type 五枚举 + message 必有（消费方禁止解析 message，只作显示）
        evt_types = {
            "stage_started",
            "finding_intercepted",
            "finding_released",
            "stage_completed",
            "run_completed",
            "builder_progress",
            "jev_review",
            "jev_degraded",
        }
        data = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
        payloads = [item for item in data if "event_type" in item]
        pipeline_seqs = [item["seq"] for item in payloads]
        assert pipeline_seqs == sorted(set(pipeline_seqs))
        for ev in payloads:
            assert ev["event_type"] in evt_types
            assert isinstance(ev["message"], str) and ev["message"]
            assert isinstance(ev.get("payload"), dict)
        assert "run_completed" in {ev["event_type"] for ev in payloads}
        findings = c.get(f"/api/v1/runs/{run_id}/findings").json()
        assert findings["counts"] == {"gap": 0, "conflict": 0, "procedure": 0}
        assert findings["items"] == []
        assert findings["pending_review"]
        assert all(item["verdict"] == "unverified" for item in findings["pending_review"])
        assert "record" not in findings  # D20：findings 端点不装审计
        detail = c.get(f"/api/v1/runs/{run_id}").json()
        assert "findings" not in detail  # D20：全量端点不内嵌 findings
        record = detail["audit"]
        assert record["models"]["builder"] == "mock/mock-1"  # Mock 身份如实入审计账
        assert len(record["conclusions_sha256"]) == 64
        assert len(detail["coverage"]) == 4 and len(detail["search_logs"]) >= 4
        assert detail["completion_status"] != "complete"
        assert all(item["verdict"] is None for item in detail["coverage"])


def test_mock_run_without_fixture_honest_empty(tmp_path, monkeypatch):
    """无复放数据的案例：Mock 返回空 → 完整性门退回、0 结论、SSE 仍正常收尾（如实空）。
    B/C 已配固化件——临时数据目录隔离出「有材料无固化件」形态再验。"""
    case_dir = tmp_path / "cases" / "B"
    case_dir.mkdir(parents=True)
    mats = json.loads((ROOT / "data/cases/B/materials.json").read_text(encoding="utf-8"))
    (case_dir / "materials.json").write_text(json.dumps(mats, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RULES", str(ROOT / "data/standards/element_rules.yaml"))
    with _client() as c:
        r = c.post("/api/v1/cases/B/runs", json={"mock": True})
        sse = c.get(f"/api/v1/runs/{r.json()['run_id']}/events").text
        assert "event: done" in sse
        findings = c.get(f"/api/v1/runs/{r.json()['run_id']}/findings").json()
        assert findings["counts"] == {"gap": 0, "conflict": 0, "procedure": 0}
        detail = c.get(f"/api/v1/runs/{r.json()['run_id']}").json()
        assert detail["completion_status"] != "complete"


def test_run_errors():
    with _client() as c:
        resp = c.get("/api/v1/runs/none-x/events")
        assert resp.status_code == 404 and resp.json()["code"] == "not_found"
        r = c.post("/api/v1/cases/A/runs", json={"mock": True, "crime_id": "crime999"})
        assert r.status_code == 400 and r.json()["code"] == "bad_input"
        r = c.post("/api/v1/cases/X/runs", json={"mock": True})
        assert r.status_code == 404


def test_document_real_and_timeline_501():
    """文书已实现（2026-09-24）：未完成案审的 run 生成文书 → 400 引导；
    不存在的 document_id → 404；时间线仍 501。"""
    with _client() as c:
        # 先起跑一个 mock run 等完成
        r = c.post("/api/v1/cases/A/runs", json={"mock": True})
        run_id = r.json()["run_id"]
        import time

        for _ in range(50):
            d = c.get(f"/api/v1/runs/{run_id}").json()
            if d.get("mock") is not None and "coverage" in d:
                break
            time.sleep(0.1)
        gen = c.post(f"/api/v1/runs/{run_id}/document")
        assert gen.status_code == 200, gen.text
        body = gen.json()
        assert body["document_id"].startswith("D-A-") and "anchor_stats" in body
        got = c.get(f"/api/v1/documents/{body['document_id']}")
        assert got.status_code == 200
        doc = got.json()
        assert doc["doc_type"] == "起诉意见书" and "起诉意见书" in doc["content_md"]
        # 引注明细段在场（锚点验证链路输出）
        assert "引注明细" in doc["content_md"]
        assert doc["meta"]["completion_status"] == "incomplete"
        assert doc["meta"]["human_approval_status"] == "pending"
        assert doc["meta"]["mock"] is True
        # 未知文书 404 / 未完成 run 400 / 时间线仍 501
        assert c.get("/api/v1/documents/x").status_code == 404
        assert c.post("/api/v1/runs/nonexistent/document").status_code == 404
        tl = c.get("/api/v1/cases/A/timeline")
        assert tl.status_code == 501 and tl.json()["code"] == "not_implemented"


def test_static_web_mounted():
    """web/ 存在时同源挂载（W-1 前端）——根路径出工作台页面，API 路由不受影响。"""
    with _client() as c:
        r = c.get("/")
        assert r.status_code == 200
        assert "印证" in r.text and "app.js" in r.text
        assert c.get("/app.js").status_code == 200
        assert c.get("/api/v1/health").status_code == 200  # 挂载在后，API 路由优先


def test_upload_case_docx(tmp_path, monkeypatch):
    """docx 上传→解析→materials.json 落盘（临时数据目录，仓库数据零触碰）。"""
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_API_TOKEN", "test-admin-token")
    src = ROOT / "data" / "cases" / "A" / "docx" / "01_受案登记表.docx"
    with _client() as c, open(src, "rb") as fh:
        r = c.post(
            "/api/v1/cases",
            data={"case_id": "A"},
            files={
                "files": (
                    "01_受案登记表.docx",
                    fh,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            headers={"Authorization": "Bearer test-admin-token"},
        )
    assert r.status_code == 200
    body = r.json()
    assert body["case_id"] == "A" and body["total"] >= 1
    # 解析器产未补零 id（A-1-1，契约数字等价；库内 A-01-001 同合法）
    assert body["materials"][0]["material_id"] == "A-1-1"
    assert (tmp_path / "cases" / "A" / "materials.json").exists()
    assert (tmp_path / "cases" / "A" / "01_受案登记表.docx").exists()  # 原文件留档

    with _client() as c:
        mats = c.get(
            "/api/v1/cases/A/materials",
            headers={"Authorization": "Bearer test-admin-token"},
        ).json()
        assert mats["total"] == body["total"]
        assert mats["items"][0]["source_file"] == "data/cases/A/01_受案登记表.docx"


# ---- 匿名会话（动态案例）：上传即得独立会话，互不覆盖 ------------------------

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def test_session_upload_count_limit_rejects_the_batch_before_parse(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RULES", str(ROOT / "data/standards/element_rules.yaml"))
    files = [("files", (f"{index:02d}.docx", b"small", DOCX_MIME)) for index in range(21)]
    with _client() as client:
        response = client.post("/api/v1/sessions", files=files)
    assert response.status_code == 413
    assert response.json()["code"] == "upload_limit"
    sessions = tmp_path / "cases" / "BLIND" / "sessions"
    assert not sessions.exists() or list(sessions.iterdir()) == []


def _docx(name: str) -> bytes:
    return (ROOT / "data" / "cases" / "A" / "docx" / name).read_bytes()


def _new_session(
    c,
    files: list[tuple[str, bytes]],
    label: str = "",
    crime_id: str = "crime224",
    headers: dict | None = None,
):
    return c.post(
        "/api/v1/sessions",
        data={"crime_id": crime_id, "label": label},
        files=[("files", (n, b, DOCX_MIME)) for n, b in files],
        headers=headers,
    )


def test_anonymous_sessions_are_isolated(tmp_path, monkeypatch):
    """两个上传者各得一个会话：材料互不覆盖、各跑各的、可各自清空。

    这条正是"共享槽"退了的地方——此前甲上传 1 段、乙再上传，甲的材料会被整份覆盖。
    """
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RULES", str(ROOT / "data/standards/element_rules.yaml"))
    monkeypatch.delenv("YINZHENG_API_TOKEN", raising=False)

    with _client() as c:
        # 甲：一份文书；乙：另一份 —— 匿名，不需要知道任何案例名
        a = _new_session(c, [("01_受案登记表.docx", _docx("01_受案登记表.docx"))], label="评委甲")
        b = _new_session(c, [("02_讯问笔录1.docx", _docx("02_讯问笔录1.docx"))], label="评委乙")
        assert a.status_code == 200 and b.status_code == 200
        sa, sb = a.json()["session_id"], b.json()["session_id"]
        ta, tb = a.json()["session_token"], b.json()["session_token"]
        ha, hb = {"X-Session-Token": ta}, {"X-Session-Token": tb}
        assert sa != sb
        assert ta != tb and len(ta) >= 40
        assert a.json()["case_id"] == "BLIND" and a.json()["total"] == 1
        assert b.json()["total"] == 3

        # 会话 ID 不是口令：无口令/错口令都不能读到对方的卷宗元数据。
        assert c.get(f"/api/v1/sessions/{sa}").status_code == 401
        assert c.get(f"/api/v1/sessions/{sa}", headers=hb).status_code == 401
        da_response = c.get(f"/api/v1/sessions/{sa}", headers=ha)
        db_response = c.get(f"/api/v1/sessions/{sb}", headers=hb)
        assert "session_token_sha256" not in da_response.json()["session"]
        da, db = da_response.json(), db_response.json()
        assert da["material_count"] == 1 and db["material_count"] == 3
        assert da["session"]["label"] == "评委甲" and da["session"]["anonymous"] is True
        # 材料落在会话自己的目录，source_file 指向真实位置
        body_a = json.loads(
            (tmp_path / "cases" / "BLIND" / "sessions" / sa / "materials.json").read_text(
                encoding="utf-8"
            )
        )
        assert body_a[0]["source_file"] == f"data/cases/BLIND/sessions/{sa}/01_受案登记表.docx"
        assert body_a[0]["case_id"] == "BLIND" and da["material_count"] == 1
        ids_a = {m["material_id"] for m in body_a}
        ids_b = {
            m["material_id"]
            for m in json.loads(
                (tmp_path / "cases" / "BLIND" / "sessions" / sb / "materials.json").read_text(
                    encoding="utf-8"
                )
            )
        }
        assert ids_a.isdisjoint(ids_b)
        assert all(mid.startswith(f"BLIND-{sa}-") for mid in ids_a)
        assert c.get(f"/api/v1/materials/{next(iter(ids_a))}").status_code == 401
        assert c.get(f"/api/v1/materials/{next(iter(ids_a))}", headers=hb).status_code == 401
        assert c.get(f"/api/v1/materials/{next(iter(ids_a))}", headers=ha).status_code == 200

        # 未配置管理口令时不公开全体会话列表；正式案例仍冻结为 A/B/C。
        assert c.get("/api/v1/sessions").status_code == 401
        case_ids = {x["case_id"] for x in c.get("/api/v1/cases").json()["items"]}
        assert "BLIND" not in case_ids and not (case_ids & {sa, sb})

        # 会话跑自己的卷宗（Mock 如实空也走完整链路）
        assert c.post(f"/api/v1/sessions/{sa}/runs", json={"mock": True}).status_code == 401
        run = c.post(f"/api/v1/sessions/{sa}/runs", json={"mock": True}, headers=ha)
        assert run.status_code == 200
        rid = run.json()["run_id"]
        assert run.json()["session_id"] == sa and run.json()["case_id"] == "BLIND"
        assert c.get(f"/api/v1/runs/{rid}/events").status_code == 401
        assert c.get(f"/api/v1/runs/{rid}/events", headers=hb).status_code == 401
        sse_response = c.get(f"/api/v1/runs/{rid}/events", headers=ha)
        assert sse_response.status_code == 200
        sse = sse_response.text
        assert "event: done" in sse
        assert c.get(f"/api/v1/runs/{rid}").status_code == 401
        assert c.get(f"/api/v1/runs/{rid}", headers=hb).status_code == 401
        assert c.get(f"/api/v1/runs/{rid}", headers=ha).status_code == 200
        assert c.get(f"/api/v1/runs/{rid}/findings", headers=ha).status_code == 200
        assert c.get(f"/api/v1/runs/{rid}/corroboration", headers=ha).status_code == 200
        assert c.get(f"/api/v1/runs/{rid}/timeline", headers=ha).status_code == 200
        assert c.post(f"/api/v1/runs/{rid}/document").status_code == 401
        generated = c.post(f"/api/v1/runs/{rid}/document", headers=ha)
        assert generated.status_code == 200, generated.text
        document_id = generated.json()["document_id"]
        assert c.get(f"/api/v1/documents/{document_id}", headers=hb).status_code == 401
        assert c.get(f"/api/v1/documents/{document_id}", headers=ha).status_code == 200
        assert rid in c.get(f"/api/v1/sessions/{sa}", headers=ha).json()["run_ids"]
        assert c.get(f"/api/v1/sessions/{sb}", headers=hb).json()["run_ids"] == []

        # 只清空甲：乙与正式案例都在
        assert c.delete(f"/api/v1/sessions/{sa}", headers=hb).status_code == 401
        assert c.delete(f"/api/v1/sessions/{sa}", headers=ha).json()["removed_files"] >= 2
        assert c.get(f"/api/v1/sessions/{sa}", headers=ha).status_code == 404
        assert c.get(f"/api/v1/sessions/{sb}", headers=hb).json()["material_count"] == 3


def test_session_listing_requires_admin_and_never_exposes_capability(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RULES", str(ROOT / "data/standards/element_rules.yaml"))
    monkeypatch.setenv("YINZHENG_API_TOKEN", "admin-secret")
    admin = {"Authorization": "Bearer admin-secret"}
    with _client() as c:
        created = _new_session(
            c,
            [("01_受案登记表.docx", _docx("01_受案登记表.docx"))],
            label="管理员测试",
            headers=admin,
        )
        assert created.status_code == 200
        sid = created.json()["session_id"]
        assert "session_token" in created.json()
        assert c.get("/api/v1/sessions").status_code == 401
        listed = c.get("/api/v1/sessions", headers=admin)
        assert listed.status_code == 200 and listed.json()["total"] == 1
        assert "session_token_sha256" not in listed.json()["items"][0]
        stored = json.loads(
            (tmp_path / "cases" / "BLIND" / "sessions" / sid / "case_meta.json").read_text(
                encoding="utf-8"
            )
        )
        assert stored["session_token_sha256"]


def test_session_rejects_bad_sid_and_crime(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RULES", str(ROOT / "data/standards/element_rules.yaml"))
    monkeypatch.delenv("YINZHENG_API_TOKEN", raising=False)
    with _client() as c:
        assert c.get("/api/v1/sessions/../etc").status_code in (400, 404)
        assert c.get("/api/v1/sessions/deadbeef").status_code == 404
        assert c.delete("/api/v1/sessions/deadbeef").status_code == 404
        assert c.get("/api/v1/sessions/nope").status_code == 400  # 过短/非法 ID 直接拒
        bad = _new_session(
            c, [("01_受案登记表.docx", _docx("01_受案登记表.docx"))], crime_id="crime999"
        )
        assert bad.status_code == 400 and bad.json()["code"] == "bad_input"


def test_case_namespace_stays_frozen_to_three(tmp_path, monkeypatch):
    """动态上传不再占用正式案例命名空间：/cases 仍只认 A/B/C，且没有删除端点。"""
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_API_TOKEN", "namespace-admin")
    src = ROOT / "data" / "cases" / "A" / "docx" / "01_受案登记表.docx"
    with _client() as c, open(src, "rb") as fh:
        r = c.post(
            "/api/v1/cases",
            data={"case_id": "BLIND"},
            files={"files": ("a.docx", fh, DOCX_MIME)},
            headers={"Authorization": "Bearer namespace-admin"},
        )
    assert r.status_code == 400 and r.json()["code"] == "bad_input"
    with _client() as c:
        assert (
            c.delete(
                "/api/v1/cases/A", headers={"Authorization": "Bearer namespace-admin"}
            ).status_code
            == 405
        )  # 端点不存在，永久拒删


def test_rules_list_endpoint_for_frontend(tmp_path, monkeypatch):
    """罪名清单端点（前端罪名下拉动态化）：加罪名只改 YAML，前端零改动。"""
    monkeypatch.setenv("YINZHENG_RULES", str(ROOT / "data/standards/element_rules.yaml"))
    with _client() as c:
        body = c.get("/api/v1/rules").json()
        ids = {x["crime_id"] for x in body["items"]}
        assert {"crime224", "crime266", "crime176"} <= ids
        assert body["total"] == len(body["items"]) >= 9
        one = next(x for x in body["items"] if x["crime_id"] == "crime224")
        assert one["crime_name"] == "合同诈骗罪" and one["element_count"] >= 4
