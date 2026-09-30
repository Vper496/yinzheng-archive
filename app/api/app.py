"""印证 · Web API — FastAPI + SSE（P0.5，契约 docs/contracts/api-contract.md v0.1）。

前端"阅卷工作台"唯一数据源。Mock 三通：无 Key 自动 Mock、POST runs 传 mock=true
单次强制、YINZHENG_FORCE_MOCK=1 全局强制——Mock 与真实共用同一端点结构（契约核心）。

启动：python -m app.api（默认 127.0.0.1:8000，环境变量 YINZHENG_HOST/PORT 可改）。
鉴权：YINZHENG_API_TOKEN 设置后通用 API 须带 Bearer；BLIND 会话始终另需会话口令，
全体会话列表仅在配置全局口令时开放给管理员。
事件流为单进程内存态（RunStore）——决赛演示单机部署，多 worker 不在本阶段范围。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated

import yaml
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..config import export_disclosure, llm_ready
from ..documents import indictment
from ..ingest.parser import parse_docx
from ..orchestrator import RunOutcome, load_rules, review_iter
from ..schemas import PipelineEvent
from ..timeline import extractor as timeline
from .runstore import RunStore

ROOT = Path(__file__).resolve().parents[2]
_rules_cache: dict | None = None


def rules_cache() -> dict:
    global _rules_cache
    if _rules_cache is None:
        _rules_cache = yaml.safe_load(_rules_path().read_text(encoding="utf-8"))
    return _rules_cache


def _known_crime_ids() -> set[str]:
    """规则表可读时的犯罪类型集合；规则表不可读（如隔离数据目录）则不拦截。"""
    try:
        return set(rules_cache().keys())
    except Exception:
        return set()


CASE_IDS = ("A", "B", "C")
"""正式案例三值（契约 §1.1 规则 1 冻结集）。

动态上传的卷宗**不进正式案例命名空间**——走匿名会话（见 /sessions 端点组）：
每个会话独立落盘 data/cases/BLIND/sessions/<sid>/，互不覆盖；
Material.case_id 取盲测命名空间 BLIND（D24），会话隔离体现在目录与运行上。
"""


class RunRequest(BaseModel):
    """POST /cases/{id}/runs 请求体。mock=None 随全局（有 Key 真实/无 Key Mock）。"""

    # 动态卷宗上传时已在 case_meta.json 记录罪名；省略时继承卷宗罪名。
    crime_id: str | None = None
    mock: bool | None = None


class DocumentRequest(BaseModel):
    """POST /runs/{id}/document 请求体。doc_type 当前仅起诉意见书。"""

    doc_type: str = "起诉意见书"


class ApiError(HTTPException):
    """契约错误体 {detail, code}：400 bad_input / 401 unauthorized / 404 not_found /
    415 unsupported_file / 422 parse_failed / 501 not_implemented / 500 internal。"""

    def __init__(self, status_code: int, code: str, detail: str):
        super().__init__(status_code=status_code, detail=detail)
        self.code = code


def _data_dir() -> Path:
    env = os.environ.get("YINZHENG_DATA", "data")
    return Path(env) if Path(env).is_absolute() else ROOT / env


def _rules_path() -> Path:
    env = os.environ.get("YINZHENG_RULES")
    return Path(env) if env else _data_dir() / "standards" / "element_rules.yaml"


def _mock_enabled() -> bool:
    """Mock 生效判定：全局强制 > Key 缺失自动降级。"""
    if os.environ.get("YINZHENG_FORCE_MOCK") == "1":
        return True
    return not llm_ready()["builder"]


def _load_case_materials(case_id: str) -> list[dict] | None:
    path = _data_dir() / "cases" / case_id / "materials.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _case_meta(case_id: str) -> dict:
    """卷宗元数据（犯罪类型等）。正式案例仍以 ground_truth.json 为准，元数据只做补充。"""
    path = _data_dir() / "cases" / case_id / "case_meta.json"
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    return {}


def _case_crime_id(case_id: str) -> str:
    """犯罪类型解析顺序：case_meta.json > ground_truth.json > crime224 兜底。"""
    meta_crime = _case_meta(case_id).get("crime_id")
    if meta_crime:
        return meta_crime
    gt = _data_dir() / "cases" / case_id / "ground_truth.json"
    if gt.exists():
        return json.loads(gt.read_text(encoding="utf-8")).get("crime_id", "crime224")
    return "crime224"


# ---- 匿名会话（动态案例）------------------------------------------------------
# 需求口径：动态案例「匿名会话」——上传者无需命名案例、无需登录，上传即得一个
# 自己的会话；各会话的卷宗与运行相互隔离。
# 为什么不是"一个共享槽"：此前把动态卷宗都塞进 data/cases/BLIND/materials.json，
# 两个上传者会互相覆盖（实证：甲上传 1 段材料，乙再上传后甲的材料消失、
# case_meta 只剩乙）。会话化后每个上传落自己的目录，互不可见。

SESSION_CASE_ID = "BLIND"  # Material.case_id 取值（D24 盲测命名空间）
_SID_RE = re.compile(r"[A-Za-z0-9]{6,32}")
_run_sources: dict[str, str] = {}  # run_id → 会话 side（timeline 等按运行取材料用）


def _sessions_root() -> Path:
    return _data_dir() / "cases" / SESSION_CASE_ID / "sessions"


def _safe_sid(sid: str) -> str:
    """会话 ID 只允许字母数字——它是目录名的一部分，必须防路径穿越。"""
    if not sid or not _SID_RE.fullmatch(sid):
        raise ApiError(400, "bad_input", f"会话 ID 非法：{sid!r}")
    return sid


def _session_dir(sid: str) -> Path:
    return _sessions_root() / _safe_sid(sid)


def _session_meta(sid: str) -> dict:
    path = _session_dir(sid) / "case_meta.json"
    if not path.exists():
        raise ApiError(404, "not_found", f"会话 {sid} 不存在")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ApiError(500, "internal", f"会话元数据损坏：{e}") from e


def _public_session_meta(meta: dict) -> dict:
    """会话凭据只保存在服务端；列表/详情永不回传口令摘要。"""
    return {key: value for key, value in meta.items() if key != "session_token_sha256"}


def _authorize_session(sid: str, supplied_token: str | None) -> dict:
    """验证会话能力口令；sid 是定位符，不能单独充当访问凭据。"""
    meta = _session_meta(sid)
    expected = meta.get("session_token_sha256")
    actual = hashlib.sha256(supplied_token.encode("utf-8")).hexdigest() if supplied_token else ""
    if not expected or not hmac.compare_digest(str(expected), actual):
        raise ApiError(401, "unauthorized", "缺少或无效的会话口令（X-Session-Token）")
    return meta


def _load_session_materials(sid: str) -> list[dict]:
    path = _session_dir(sid) / "materials.json"
    if not path.exists():
        raise ApiError(404, "not_found", f"会话 {sid} 无卷宗材料")
    return json.loads(path.read_text(encoding="utf-8"))


def _all_sessions() -> list[dict]:
    """管理端会话列表（新→旧）；调用方必须先通过全局管理口令。"""
    root = _sessions_root()
    if not root.exists():
        return []
    items = []
    for d in root.iterdir():
        if d.is_dir() and (d / "case_meta.json").exists():
            try:
                meta = json.loads((d / "case_meta.json").read_text(encoding="utf-8"))
                items.append(_public_session_meta(meta))
            except (OSError, ValueError):
                continue
    items.sort(key=lambda m: m.get("created_at", ""), reverse=True)
    return items


def _materials_for_run(state, run_id: str) -> list[dict] | None:
    """按运行取卷宗材料：会话运行取会话目录，正式案例取案例目录。"""
    sid = _run_sources.get(run_id)
    if sid:
        return _load_session_materials(sid)
    return _load_case_materials(state.case_id)


def _auth(request: Request) -> None:
    token = os.environ.get("YINZHENG_API_TOKEN")
    if token and request.headers.get("authorization") != f"Bearer {token}":
        raise ApiError(401, "unauthorized", "无效令牌（演示测试账号见交件文档）")


def _admin_auth(request: Request) -> None:
    """管理操作不允许在未配置全局口令时退化为公开访问。"""
    token = os.environ.get("YINZHENG_API_TOKEN")
    if not token or request.headers.get("authorization") != f"Bearer {token}":
        raise ApiError(401, "unauthorized", "管理接口需要配置并提供 YINZHENG_API_TOKEN")


def _authorize_run_access(request: Request, run_id: str) -> None:
    """正式案例沿用 API 鉴权；BLIND 会话运行还必须出示所属会话口令。"""
    sid = _run_sources.get(run_id)
    if sid:
        _authorize_session(sid, request.headers.get("x-session-token"))


def _run_worker(
    store: RunStore,
    run_id: str,
    case_id: str,
    materials: list[dict],
    rules: dict,
    crime_id: str,
    fixture: dict | None,
    mock: bool,
) -> None:
    """后台线程：消费 review_iter，事件逐条入仓，产物/异常收尾。"""
    try:
        item: PipelineEvent | RunOutcome
        for item in review_iter(
            materials,
            rules,
            crime_id,
            case_id,
            fixture=fixture,
            mock=mock,
            run_id=run_id,
            scoped_review_enabled=True,
            functional_builder_enabled=True,
        ):
            if isinstance(item, PipelineEvent):
                store.push_event(run_id, item.model_dump(mode="json"))
            else:
                store.finish(
                    run_id,
                    {
                        "findings": [f.model_dump(mode="json") for f in item.findings],
                        "coverage": item.coverage,
                        "corroboration": item.corroboration,
                        "closure": item.closure,
                        "pending_review": item.pending_review,
                        "record": item.record.model_dump(mode="json"),
                        "search_logs": [log.model_dump(mode="json") for log in item.search_logs],
                    },
                )
    except Exception as e:  # 流水线任何异常以 SSE error 事件送达，不静默
        store.fail(run_id, f"{type(e).__name__}: {e}")


def create_app() -> FastAPI:
    app = FastAPI(
        title="印证 · 刑事证据链智能案审",
        version="0.5.0",
        description="Mock 与真实模式共用同一契约（docs/contracts/api-contract.md）",
    )
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
    )
    store = RunStore()

    @app.exception_handler(ApiError)
    async def _api_error_handler(_req: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code, content={"detail": exc.detail, "code": exc.code}
        )

    # ---- 探针（不鉴权，运维/前端启动自检用）----
    @app.get("/api/v1/health")
    def health() -> dict:
        return {
            "status": "ok",
            "mock": _mock_enabled(),
            "models": llm_ready(),
            "disclosure": export_disclosure(),
        }

    @app.get("/api/v1/mock/enabled")
    def mock_enabled() -> dict:
        return {"mock": _mock_enabled()}

    # ---- 业务端点（鉴权可选）----
    @app.get("/api/v1/cases", dependencies=[Depends(_auth)])
    def list_cases() -> dict:
        cases = []
        for cid in CASE_IDS:
            mats = _load_case_materials(cid)
            if mats is None:
                continue
            doc_types: dict[str, int] = {}
            for m in mats:
                doc_types[m["doc_type"]] = doc_types.get(m["doc_type"], 0) + 1
            cases.append(
                {
                    "case_id": cid,
                    "crime_id": _case_crime_id(cid),
                    "material_count": len(mats),
                    "doc_types": doc_types,
                    "has_mock_fixture": (_data_dir() / "cases" / cid / "mock_reply.json").exists(),
                }
            )
        return {"items": cases, "total": len(cases)}

    @app.get("/api/v1/rules", dependencies=[Depends(_auth)])
    def list_rules() -> dict:
        """规则表罪名清单（前端罪名下拉动态化——加罪名只改 YAML，前端零改动）。"""
        all_rules = rules_cache()
        return {
            "items": [
                {
                    "crime_id": cid,
                    "crime_name": r.get("crime_name", cid),
                    "element_count": len(r.get("elements", [])),
                }
                for cid, r in all_rules.items()
            ],
            "total": len(all_rules),
        }

    @app.post("/api/v1/cases", dependencies=[Depends(_auth)])
    async def upload_case(
        case_id: Annotated[str, Form()], files: Annotated[list[UploadFile], File()]
    ) -> dict:
        """正式案例 A/B/C 的 docx 上传（更新内置卷宗）。

        动态/匿名上传走 `POST /sessions`——不占用正式案例命名空间。
        """
        if case_id not in CASE_IDS:
            raise ApiError(400, "bad_input", f"case_id 须为 A/B/C，收到：{case_id}")
        case_dir = _data_dir() / "cases" / case_id
        case_dir.mkdir(parents=True, exist_ok=True)
        all_materials = []
        previews = []
        try:
            for doc_seq, f in enumerate(files, 1):
                if not f.filename or not f.filename.lower().endswith(".docx"):
                    raise ApiError(
                        415,
                        "unsupported_file",
                        f"暂仅支持 docx（P0-3 解析器范围），收到：{f.filename}",
                    )
                target = case_dir / Path(f.filename).name  # 去路径分隔符，落 data/cases/{id}/ 下
                target.write_bytes(await f.read())
                mats = parse_docx(str(target), case_id, doc_seq)
                all_materials.extend(mats)
                previews.extend(
                    {
                        "material_id": m.material_id,
                        "doc_type": m.doc_type,
                        "seq": m.seq,
                        "preview": m.text[:50],
                    }
                    for m in mats
                )
            (case_dir / "materials.json").write_text(
                json.dumps(
                    [m.model_dump(mode="json") for m in all_materials], ensure_ascii=False, indent=2
                ),
                encoding="utf-8",
            )
        except ApiError:
            raise
        except Exception as e:
            raise ApiError(422, "parse_failed", f"卷宗解析失败：{e}") from e
        return {"case_id": case_id, "materials": previews, "total": len(all_materials)}

    # ---- 匿名会话（动态案例）----
    @app.post("/api/v1/sessions", dependencies=[Depends(_auth)])
    async def create_session(
        files: Annotated[list[UploadFile], File()],
        crime_id: Annotated[str, Form()] = "crime224",
        label: Annotated[str, Form()] = "",
    ) -> dict:
        """匿名会话：上传卷宗即得一个独立会话（无需登录、无需命名案例）。

        各会话落自己的目录 data/cases/BLIND/sessions/<sid>/，**互不覆盖、互不可见**；
        label 仅供上传者自己识别（如"蒋老师第一批"），留空即纯匿名。
        """
        known = _known_crime_ids()
        if known and crime_id not in known:
            raise ApiError(400, "bad_input", f"规则表 {crime_id} 不存在")
        sid = uuid.uuid4().hex[:12]
        session_token = secrets.token_urlsafe(32)
        session_dir = _session_dir(sid)
        session_dir.mkdir(parents=True, exist_ok=False)  # uuid 唯一，已存在即异常
        all_materials, previews = [], []
        try:
            for doc_seq, f in enumerate(files, 1):
                if not f.filename or not f.filename.lower().endswith(".docx"):
                    raise ApiError(
                        415,
                        "unsupported_file",
                        f"暂仅支持 docx（P0-3 解析器范围），收到：{f.filename}",
                    )
                target = session_dir / Path(f.filename).name
                target.write_bytes(await f.read())
                for m in parse_docx(str(target), SESSION_CASE_ID, doc_seq, session_id=sid):
                    # source_file 指向会话目录内的真实位置（契约 §1.1 规则 4 只要求
                    # data/cases/{case_id}/ 前缀，此处更精确）；重建 Material 走一次校验
                    fixed = m.model_dump(mode="json")
                    fixed["source_file"] = (
                        f"data/cases/{SESSION_CASE_ID}/sessions/{sid}/{target.name}"
                    )
                    m = type(m)(**fixed)
                    all_materials.append(m)
                    previews.append(
                        {
                            "material_id": m.material_id,
                            "doc_type": m.doc_type,
                            "seq": m.seq,
                            "preview": m.text[:50],
                        }
                    )
            (session_dir / "materials.json").write_text(
                json.dumps(
                    [m.model_dump(mode="json") for m in all_materials], ensure_ascii=False, indent=2
                ),
                encoding="utf-8",
            )
            meta = {
                "session_id": sid,
                "case_id": SESSION_CASE_ID,
                "crime_id": crime_id,
                "label": label,
                "anonymous": True,
                "session_token_sha256": hashlib.sha256(session_token.encode("utf-8")).hexdigest(),
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "source_files": [p.name for p in sorted(session_dir.glob("*.docx"))],
            }
            (session_dir / "case_meta.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except ApiError:
            raise
        except Exception as e:
            raise ApiError(422, "parse_failed", f"卷宗解析失败：{e}") from e
        return {
            "session_id": sid,
            "case_id": SESSION_CASE_ID,
            "crime_id": crime_id,
            "session_token": session_token,
            "label": label,
            "materials": previews,
            "total": len(all_materials),
        }

    @app.get("/api/v1/sessions", dependencies=[Depends(_admin_auth)])
    def list_sessions() -> dict:
        items = _all_sessions()
        return {"items": items, "total": len(items)}

    @app.get("/api/v1/sessions/{sid}", dependencies=[Depends(_auth)])
    def session_detail(sid: str, request: Request) -> dict:
        meta = _authorize_session(sid, request.headers.get("x-session-token"))
        mats = _load_session_materials(sid)
        runs = [s.run_id for s in store.latest_first() if _run_sources.get(s.run_id) == sid]
        return {"session": _public_session_meta(meta), "material_count": len(mats), "run_ids": runs}

    @app.delete("/api/v1/sessions/{sid}", dependencies=[Depends(_auth)])
    def delete_session(sid: str, request: Request) -> dict:
        """清空该会话（只影响自己那一个会话；正式案例与其它会话不受影响）。"""
        _authorize_session(sid, request.headers.get("x-session-token"))
        session_dir = _session_dir(sid)
        if not session_dir.exists():
            raise ApiError(404, "not_found", f"会话 {sid} 不存在")
        removed = 0
        for p in session_dir.iterdir():
            if p.is_file():
                p.unlink()
                removed += 1
        session_dir.rmdir()
        return {"session_id": sid, "removed_files": removed}

    @app.get("/api/v1/cases/{case_id}/materials", dependencies=[Depends(_auth)])
    def case_materials(case_id: str, offset: int = 0, limit: int = 100) -> dict:
        mats = _load_case_materials(case_id)
        if mats is None:
            raise ApiError(404, "not_found", f"案例 {case_id} 不存在（先上传或内置）")
        return {"items": mats[offset : offset + limit], "total": len(mats)}

    @app.get("/api/v1/materials/{material_id}", dependencies=[Depends(_auth)])
    def one_material(material_id: str, request: Request) -> dict:
        parts = material_id.split("-")
        prefix = parts[0]
        if prefix == SESSION_CASE_ID:
            if len(parts) != 4:
                raise ApiError(404, "not_found", f"材料 {material_id} 不存在")
            sid = parts[1]
            _authorize_session(sid, request.headers.get("x-session-token"))
            mats = _load_session_materials(sid)
            for m in mats:
                if m["material_id"] == material_id:
                    return m
            raise ApiError(404, "not_found", f"材料 {material_id} 不存在")
        mats = _load_case_materials(prefix)
        if mats is None:
            raise ApiError(404, "not_found", f"案例 {prefix} 不存在")
        for m in mats:
            if m["material_id"] == material_id:
                return m
        raise ApiError(404, "not_found", f"材料 {material_id} 不存在")

    @app.get("/api/v1/rules/{crime_id}", dependencies=[Depends(_auth)])
    def rules(crime_id: str) -> dict:
        all_rules = load_rules(_rules_path())
        if crime_id not in all_rules:
            raise ApiError(404, "not_found", f"规则表 {crime_id} 不存在")
        return all_rules[crime_id]

    @app.post("/api/v1/cases/{case_id}/runs", dependencies=[Depends(_auth)])
    def start_run(case_id: str, req: RunRequest) -> dict:
        materials = _load_case_materials(case_id)
        if materials is None:
            raise ApiError(404, "not_found", f"案例 {case_id} 不存在")
        crime_id = req.crime_id or _case_crime_id(case_id)
        rules_all = load_rules(_rules_path())
        if crime_id not in rules_all:
            raise ApiError(400, "bad_input", f"规则表 {crime_id} 不存在")
        mock = req.mock if req.mock is not None else _mock_enabled()

        fixture = None
        if mock:
            fixture_path = _data_dir() / "cases" / case_id / "mock_reply.json"
            if fixture_path.exists():  # 真实首跑输出固化复放（L:elmN 占位自动重映射）
                fixture = {"builder": json.loads(fixture_path.read_text(encoding="utf-8"))}

        run_id = f"{case_id}-{uuid.uuid4().hex[:8]}"
        store.create(run_id, case_id, mock)
        threading.Thread(
            target=_run_worker,
            args=(store, run_id, case_id, materials, rules_all, crime_id, fixture, mock),
            daemon=True,
            name=f"run-{run_id}",
        ).start()
        return {"run_id": run_id, "mock": mock, "case_id": case_id, "crime_id": crime_id}

    @app.post("/api/v1/sessions/{sid}/runs", dependencies=[Depends(_auth)])
    def start_session_run(sid: str, request: Request, req: RunRequest | None = None) -> dict:
        """在匿名会话里起跑（卷宗取该会话自己的材料，不碰正式案例）。"""
        meta = _authorize_session(sid, request.headers.get("x-session-token"))
        materials = _load_session_materials(sid)
        rules_all = load_rules(_rules_path())
        crime_id = req.crime_id if req and req.crime_id else meta.get("crime_id", "crime224")
        if crime_id not in rules_all:
            raise ApiError(400, "bad_input", f"规则表 {crime_id} 不存在")
        mock = req.mock if (req and req.mock is not None) else _mock_enabled()

        run_id = f"{SESSION_CASE_ID}-{sid[:6]}-{uuid.uuid4().hex[:6]}"
        store.create(run_id, SESSION_CASE_ID, mock)
        _run_sources[run_id] = sid
        threading.Thread(
            target=_run_worker,
            args=(store, run_id, SESSION_CASE_ID, materials, rules_all, crime_id, None, mock),
            daemon=True,
            name=f"run-{run_id}",
        ).start()
        return {
            "run_id": run_id,
            "mock": mock,
            "session_id": sid,
            "case_id": SESSION_CASE_ID,
            "crime_id": crime_id,
        }

    @app.get("/api/v1/runs/{run_id}/events", dependencies=[Depends(_auth)])
    async def run_events(run_id: str, request: Request) -> StreamingResponse:
        _authorize_run_access(request, run_id)
        state = store.get(run_id)
        if state is None:
            raise ApiError(404, "not_found", f"运行 {run_id} 不存在")

        async def stream():
            last = request.headers.get("last-event-id", "")  # EventSource 断线自动重发
            sent = int(last) + 1 if last.isdigit() else 0
            while True:
                events, status, error, _result = state.snapshot()
                while sent < len(events):
                    ev = events[sent]
                    yield (
                        f"id: {ev['seq']}\nevent: pipeline\n"
                        f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                    )
                    sent += 1
                if status == "done":
                    rec = (state.result or {}).get("record", {})
                    summary = {
                        "run_id": run_id,
                        "status": "done",
                        "finding_count": rec.get("finding_count", 0),
                        "intercepted": rec.get("intercepted", 0),
                        "conclusions_sha256": rec.get("conclusions_sha256", ""),
                    }
                    yield f"event: done\ndata: {json.dumps(summary, ensure_ascii=False)}\n\n"
                    return
                if status == "error":
                    payload = {"run_id": run_id, "status": "error", "detail": error}
                    yield f"event: error\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    return
                await asyncio.sleep(0.15)  # 事件稀疏，轮询间隔够用且实现极简

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _finished_result(run_id: str) -> dict:
        state = store.get(run_id)
        if state is None:
            raise ApiError(404, "not_found", f"运行 {run_id} 不存在")
        if state.status == "running":
            raise ApiError(409, "run_in_progress", "运行未结束（先消费 SSE 事件流）")
        if state.status == "error":
            raise ApiError(500, "internal", f"运行失败：{state.error}")
        return state.result or {}

    @app.get("/api/v1/runs/{run_id}", dependencies=[Depends(_auth)])
    def run_detail(run_id: str, request: Request) -> dict:
        """D20 裁定：全量结果=coverage+audit+search_logs，findings 不内嵌（专用端点拿）。"""
        _authorize_run_access(request, run_id)
        result = _finished_result(run_id)
        state = store.get(run_id)
        return {
            "run_id": run_id,
            "case_id": state.case_id,
            "mock": state.mock,
            "coverage": result["coverage"],
            "audit": result["record"],
            "closure": result.get("closure", {}),
            "corroboration": result.get("corroboration", []),
            "pending_review": result.get("pending_review", []),
            "search_logs": result["search_logs"],
        }

    @app.get("/api/v1/runs/{run_id}/corroboration", dependencies=[Depends(_auth)])
    def run_corroboration(run_id: str, request: Request) -> dict:
        """正向印证关系图数据源（D28）：证据间相互支撑的对 + 链闭合度。"""
        _authorize_run_access(request, run_id)
        result = _finished_result(run_id)
        return {
            "run_id": run_id,
            "closure": result.get("closure", {}),
            "items": result.get("corroboration", []),
        }

    @app.get("/api/v1/runs/{run_id}/findings", dependencies=[Depends(_auth)])
    def run_findings(run_id: str, request: Request) -> dict:
        _authorize_run_access(request, run_id)
        result = _finished_result(run_id)
        counts = {"gap": 0, "conflict": 0, "procedure": 0}
        for f in result["findings"]:
            counts[f["type"]] += 1
        return {
            "items": result["findings"],
            "counts": counts,
            "pending_review": result.get("pending_review", []),
        }

    @app.get("/api/v1/runs/{run_id}/timeline", dependencies=[Depends(_auth)])
    def run_timeline(run_id: str, request: Request) -> dict:
        """时间线视图数据源（chronology 范式，纯确定性抽取，零 LLM）。"""
        _authorize_run_access(request, run_id)
        result = _finished_result(run_id)
        state = store.get(run_id)
        materials = _materials_for_run(state, run_id)
        if not materials:
            raise ApiError(404, "not_found", f"运行 {run_id} 无关联材料")
        events = timeline.extract(materials)
        # 🔴 升级：结论（conflict）涉及的材料时间点反标关键
        red_mats = {
            c.get("material_id")
            for f in result["findings"]
            if f["type"] == "conflict"
            for c in f.get("citations", [])
        }
        for e in events:
            if e["material_id"] in red_mats:
                e["significance"] = "🔴"
        return {"run_id": run_id, "case_id": state.case_id, "events": events}

    @app.get("/api/v1/findings/{finding_id}", dependencies=[Depends(_auth)])
    def one_finding(finding_id: str, request: Request) -> dict:
        for state in store.latest_first():
            if state.result:
                for f in state.result["findings"]:
                    if f["finding_id"] == finding_id:
                        _authorize_run_access(request, state.run_id)
                        return f
        raise ApiError(404, "not_found", f"结论 {finding_id} 不存在")

    # ---- 文书生成（起诉意见书，与案审同构：模型起草 + 锚点 Locator 验证零幻觉放行）----
    _documents: dict[str, dict] = {}  # document_id → 产物（内存态，演示量级）
    _doc_seq = {"n": 0}

    def _crime_of(case_id: str, run_id: str | None = None) -> tuple[str, str]:
        gt = _data_dir() / "cases" / case_id / "ground_truth.json"
        crime_id = "crime224"
        sid = _run_sources.get(run_id or "")
        if sid:
            crime_id = _session_meta(sid).get("crime_id", crime_id)
        elif gt.exists():
            crime_id = json.loads(gt.read_text(encoding="utf-8")).get("crime_id", crime_id)
        crime = rules_cache().get(crime_id, {})
        return crime.get("crime_name", "合同诈骗"), crime.get("law_ref", "刑法第二百二十四条")

    @app.post("/api/v1/runs/{run_id}/document", dependencies=[Depends(_auth)])
    def gen_document(run_id: str, request: Request, req: DocumentRequest | None = None) -> dict:
        _authorize_run_access(request, run_id)
        state = store.get(run_id)
        if state is None:
            raise ApiError(404, "not_found", f"运行 {run_id} 不存在")
        _events, status, _err, result = state.snapshot()
        if result is None:
            raise ApiError(
                400,
                "bad_input",
                f"案审未完成（当前状态 {status}）——文书以已完成的结论为据，请先跑完一次案审",
            )
        doc_type = (req.doc_type if req else None) or "起诉意见书"
        if doc_type != "起诉意见书":
            raise ApiError(400, "bad_input", f"暂不支持 {doc_type}（当前：起诉意见书）")
        case_id = state.case_id
        materials = _materials_for_run(state, run_id)
        if not materials:
            raise ApiError(404, "not_found", f"运行 {run_id} 无关联材料")
        crime_name, law_ref = _crime_of(case_id, run_id)
        # 文书模式跟随案审 run：Mock 案审 → Mock 文书（零成本复演，锚点仍过 Locator 验证）
        mock = state.mock or _mock_enabled()
        fixture = None
        if mock:
            fx_path = _data_dir() / "cases" / case_id / "mock_document.json"
            if fx_path.exists():
                fixture = json.loads(fx_path.read_text(encoding="utf-8"))
        content_md, meta = indictment.generate(
            case_id, crime_name, law_ref, materials, fixture=fixture, mock=mock
        )
        _doc_seq["n"] += 1
        document_id = f"D-{case_id}-{_doc_seq['n']:04d}"
        _documents[document_id] = {
            "document_id": document_id,
            "run_id": run_id,
            "case_id": case_id,
            "doc_type": doc_type,
            "content_md": content_md,
            "meta": meta,
        }
        return {
            "document_id": document_id,
            "doc_type": doc_type,
            "anchor_stats": meta["anchor_stats"],
        }

    @app.get("/api/v1/documents/{document_id}", dependencies=[Depends(_auth)])
    def get_document(document_id: str, request: Request) -> dict:
        doc = _documents.get(document_id)
        if doc is None:
            raise ApiError(404, "not_found", f"文书 {document_id} 不存在")
        _authorize_run_access(request, doc["run_id"])
        return doc

    @app.get("/api/v1/cases/{case_id}/timeline", dependencies=[Depends(_auth)])
    def case_timeline(case_id: str) -> dict:
        raise ApiError(501, "not_implemented", "时间线组件在 P1 排期")

    # ---- 前端静态托管（web/ 存在则同源挂载，免 CORS；路由在前，挂载在后）----
    web_dir = ROOT / "web"
    if web_dir.exists():
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")

    return app


app = create_app()  # uvicorn app.api.app:app
