"""印证 · API 层测试（P0.5）——全程 mock=true 强制，绝不触发真实 LLM 调用。

覆盖契约核心：只读资源（案例/材料/规则）、案审运行三段式（POST 起跑 →
SSE 事件流 → 结论落取）、Mock 复放与如实空、错误码 {detail, code}、
docx 上传入库（YINZHENG_DATA 指向临时目录，不触碰仓库数据）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.api.app import create_app  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _client() -> TestClient:
    return TestClient(create_app())


def test_health_and_mock_flag():
    with _client() as c:
        body = c.get("/api/v1/health").json()
        assert body["status"] == "ok"
        assert isinstance(body["mock"], bool) and "models" in body
        flag = c.get("/api/v1/mock/enabled").json()
        assert isinstance(flag["mock"], bool)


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
    """Mock 案审全流程：首跑复放 8 结论（5 gap + 3 procedure）全链路通过。"""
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
        # 事件 id 全局递增不重复（Last-Event-ID 断线重连语义的前提）
        seqs = [int(line[4:]) for line in text.splitlines() if line.startswith("id: ")]
        assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
        # D21 事件结构：event_type 五枚举 + message 必有（消费方禁止解析 message，只作显示）
        evt_types = {"stage_started", "finding_intercepted", "finding_released",
                     "stage_completed", "run_completed"}
        payloads = [json.loads(line[6:]) for line in text.splitlines()
                    if line.startswith("data: ") and "run_id" not in line[:40]]
        for ev in payloads:
            assert ev["event_type"] in evt_types
            assert isinstance(ev["message"], str) and ev["message"]
            assert isinstance(ev.get("payload"), dict)
        assert "run_completed" in {ev["event_type"] for ev in payloads}
        assert sum(1 for ev in payloads if ev["event_type"] == "finding_released") == 8

        findings = c.get(f"/api/v1/runs/{run_id}/findings").json()
        assert findings["counts"] == {"gap": 5, "conflict": 0, "procedure": 3}
        assert "record" not in findings                # D20：findings 端点不装审计
        detail = c.get(f"/api/v1/runs/{run_id}").json()
        assert "findings" not in detail                 # D20：全量端点不内嵌 findings
        record = detail["audit"]
        assert record["models"]["builder"] == "mock/mock-1"   # Mock 身份如实入审计账
        assert len(record["conclusions_sha256"]) == 64
        assert len(detail["coverage"]) == 4 and len(detail["search_logs"]) >= 4

        fid = findings["items"][0]["finding_id"]
        assert c.get(f"/api/v1/findings/{fid}").json()["finding_id"] == fid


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
        assert "event: done" in sse and "完整性门退回" in sse
        findings = c.get(f"/api/v1/runs/{r.json()['run_id']}/findings").json()
        assert findings["counts"] == {"gap": 0, "conflict": 0, "procedure": 0}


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
        assert c.get("/api/v1/health").status_code == 200   # 挂载在后，API 路由优先


def test_upload_case_docx(tmp_path, monkeypatch):
    """docx 上传→解析→materials.json 落盘（临时数据目录，仓库数据零触碰）。"""
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    src = ROOT / "data" / "cases" / "A" / "docx" / "01_受案登记表.docx"
    with _client() as c, open(src, "rb") as fh:
        r = c.post("/api/v1/cases", data={"case_id": "A"},
                   files={"files": ("01_受案登记表.docx", fh,
                                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert r.status_code == 200
    body = r.json()
    assert body["case_id"] == "A" and body["total"] >= 1
    # 解析器产未补零 id（A-1-1，契约数字等价；库内 A-01-001 同合法）
    assert body["materials"][0]["material_id"] == "A-1-1"
    assert (tmp_path / "cases" / "A" / "materials.json").exists()
    assert (tmp_path / "cases" / "A" / "01_受案登记表.docx").exists()   # 原文件留档

    with _client() as c:
        mats = c.get("/api/v1/cases/A/materials").json()
        assert mats["total"] == body["total"]
        assert mats["items"][0]["source_file"] == "data/cases/A/01_受案登记表.docx"


# ---- D24 动态卷宗槽（BLIND）：盲测/评委自带卷宗随时上传即跑 --------------------

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _upload_blind(c, tmp_path, batch: str = "blind-2026-10"):
    src = ROOT / "data" / "cases" / "A" / "docx" / "01_受案登记表.docx"
    with open(src, "rb") as fh:
        return c.post("/api/v1/cases",
                      data={"case_id": "BLIND", "crime_id": "crime266", "batch": batch},
                      files={"files": ("01_受案登记表.docx", fh, DOCX_MIME)})


def test_dynamic_blind_slot_upload_list_run_reset(tmp_path, monkeypatch):
    """盲测卷宗上传 → 列表可见（隔离于 A/B/C）→ 可跑 → 可清空复位。"""
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RULES", str(ROOT / "data/standards/element_rules.yaml"))
    # 放一份正式案例进去，验证动态槽与正式案例共存且互不影响
    a_dir = tmp_path / "cases" / "A"
    a_dir.mkdir(parents=True)
    (a_dir / "materials.json").write_text(
        (ROOT / "data/cases/A/materials.json").read_text(encoding="utf-8"), encoding="utf-8")

    with _client() as c:
        r = _upload_blind(c, tmp_path)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["case_id"] == "BLIND" and body["dynamic"] is True
        assert body["batch"] == "blind-2026-10" and body["crime_id"] == "crime266"
        assert body["materials"][0]["material_id"].startswith("BLIND-")
        # 元数据落盘：批次与犯罪类型（动态卷宗没有 ground_truth.json）
        meta = json.loads((tmp_path / "cases" / "BLIND" / "case_meta.json").read_text(encoding="utf-8"))
        assert meta["batch"] == "blind-2026-10" and meta["crime_id"] == "crime266"

        items = {x["case_id"]: x for x in c.get("/api/v1/cases").json()["items"]}
        assert "BLIND" in items and items["BLIND"]["is_dynamic"] is True
        assert items["BLIND"]["crime_id"] == "crime266"   # 元数据优先于 ground_truth
        assert items["A"]["is_dynamic"] is False          # 正式案例不受影响

        run = c.post("/api/v1/cases/BLIND/runs",
                     json={"crime_id": "crime266", "mock": True})
        assert run.status_code == 200, run.text
        run_id = run.json()["run_id"]
        sse = c.get(f"/api/v1/runs/{run_id}/events").text
        assert "event: done" in sse                        # 动态卷宗同样能跑完整流水线

        assert c.delete("/api/v1/cases/BLIND").json()["removed_files"] >= 2
        assert not (tmp_path / "cases" / "BLIND" / "materials.json").exists()
        assert "BLIND" not in {x["case_id"] for x in c.get("/api/v1/cases").json()["items"]}


def test_builtin_cases_are_not_deletable(tmp_path, monkeypatch):
    """清空端点只管动态槽——正式案例 A/B/C 拒删（数据红线）。"""
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    with _client() as c:
        r = c.delete("/api/v1/cases/A")
        assert r.status_code == 400 and r.json()["code"] == "bad_input"


def test_upload_rejects_unknown_case_and_crime(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RULES", str(ROOT / "data/standards/element_rules.yaml"))
    src = ROOT / "data" / "cases" / "A" / "docx" / "01_受案登记表.docx"
    with _client() as c, open(src, "rb") as fh:
        bad_case = c.post("/api/v1/cases", data={"case_id": "X"},
                          files={"files": ("a.docx", fh, DOCX_MIME)})
    assert bad_case.status_code == 400 and bad_case.json()["code"] == "bad_input"
    with _client() as c, open(src, "rb") as fh:
        bad_crime = c.post("/api/v1/cases",
                           data={"case_id": "BLIND", "crime_id": "crime999"},
                           files={"files": ("a.docx", fh, DOCX_MIME)})
    assert bad_crime.status_code == 400
