"""印证 · Web API — FastAPI + SSE（P0.5，契约 docs/contracts/api-contract.md v0.1）。

前端"阅卷工作台"唯一数据源。Mock 三通：无 Key 自动 Mock、POST runs 传 mock=true
单次强制、YINZHENG_FORCE_MOCK=1 全局强制——Mock 与真实共用同一端点结构（契约核心）。

启动：python -m app.api（默认 127.0.0.1:8000，环境变量 YINZHENG_HOST/PORT 可改）。
鉴权：YINZHENG_API_TOKEN 设置后通用 API 须带 Bearer；BLIND 会话始终另需会话口令，
全体会话列表仅在配置全局口令时开放给管理员。
运行状态和事件落标准库 SQLite（默认 `data/runs.sqlite3`）；真实与演示各一个案审 worker，
每种模式队列再收 4 个运行。部署必须使用一个 ASGI worker；多进程任务协调不在本阶段范围。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import threading
import unicodedata
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

import yaml
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from ..cancellation import ReviewCancelled, cancellation_scope, check_cancelled
from ..config import export_disclosure, llm_ready
from ..documents import indictment
from ..ingest.parser import parse_document, stable_source_key
from ..ingest.extra_formats import SUPPORTED_SUFFIXES, file_report
from ..ingest.pdf import PdfInputError
from ..orchestrator import RunOutcome, load_rules, review_iter
from ..schemas import DocType, Material, PipelineEvent
from ..timeline import extractor as timeline
from .runstore import (
    INTERRUPTED_MESSAGE,
    CheckpointPersistenceError,
    RunExecutor,
    RunState,
    RunStore,
)

ROOT = Path(__file__).resolve().parents[2]
REVIEW_REQUIRED_ROLES = ("builder", "auditor")
DOCUMENT_ROLE = "document"
MAX_UPLOAD_FILES = 20
MAX_UPLOAD_FILE_BYTES = 10 * 1024 * 1024
MAX_UPLOAD_TOTAL_BYTES = 25 * 1024 * 1024
MAX_PARSED_TEXT_CHARS = 1_000_000
RUN_FAILURE_MESSAGE = "案审运行失败；请联系管理员并提供 run_id。"
DOCUMENT_FAILURE_MESSAGE = "文书生成失败；敏感细节已省略，请联系管理员并提供 run_id。"
_STORE_REGISTRY: dict[Path, RunStore] = {}
_STORE_REGISTRY_LOCK = threading.Lock()
_PROCESS_EXECUTOR = RunExecutor()
_MOCK_EXECUTOR = RunExecutor()
_DOCUMENT_MODEL_SEMAPHORE = threading.BoundedSemaphore(1)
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


class MaterialTypeUpdate(BaseModel):
    filename: str
    doc_type: DocType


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


def _run_store_path() -> Path:
    configured = os.environ.get("YINZHENG_RUNS_DB")
    if not configured:
        return _data_dir() / "runs.sqlite3"
    path = Path(configured)
    return path if path.is_absolute() else ROOT / path


def _shared_run_store() -> RunStore:
    """Reuse one store per resolved database path inside this process."""
    path = _run_store_path().resolve()
    with _STORE_REGISTRY_LOCK:
        store = _STORE_REGISTRY.get(path)
        if store is None:
            store = RunStore(path)
            _STORE_REGISTRY[path] = store
        return store


async def _receive_uploads(files: list[UploadFile]) -> list[tuple[str, bytes]]:
    """Read a bounded batch and sort names before assigning stable source numbers."""
    if not files:
        raise ApiError(400, "bad_input", "至少上传一个卷宗文件")
    if len(files) > MAX_UPLOAD_FILES:
        raise ApiError(413, "upload_limit", f"单次最多上传 {MAX_UPLOAD_FILES} 个文件")

    named: list[tuple[str, UploadFile]] = []
    seen_names: set[str] = set()
    for upload in files:
        original = (upload.filename or "").replace("\\", "/")
        name = unicodedata.normalize("NFC", Path(original).name)
        if not name or name in {".", ".."}:
            raise ApiError(400, "bad_input", "上传文件名无效")
        if Path(name).suffix.lower() not in SUPPORTED_SUFFIXES:
            raise ApiError(
                415,
                "unsupported_file",
                f"“{name}”暂不支持，请使用Word、PDF、扫描图片、文本或Excel文件",
            )
        key = unicodedata.normalize("NFKC", name).casefold()
        if key in seen_names:
            raise ApiError(400, "bad_input", "上传批次中存在重复文件名")
        seen_names.add(key)
        named.append((name, upload))

    named.sort(key=lambda item: stable_source_key(item[0]))
    batch: list[tuple[str, bytes]] = []
    total_bytes = 0
    for name, upload in named:
        try:
            content = await upload.read(MAX_UPLOAD_FILE_BYTES + 1)
        finally:
            await upload.close()
        if len(content) > MAX_UPLOAD_FILE_BYTES:
            raise ApiError(413, "upload_limit", "单个文件超过 10 MiB 上传上限")
        total_bytes += len(content)
        if total_bytes > MAX_UPLOAD_TOTAL_BYTES:
            raise ApiError(413, "upload_limit", "单次上传总量超过 25 MiB 上限")
        batch.append((name, content))
    return batch


def _parse_upload_batch(
    batch: list[tuple[str, bytes]],
    case_id: str,
    staging_dir: Path,
    *,
    session_id: str | None = None,
) -> tuple[list[Material], list[dict[str, Any]], list[str]]:
    materials: list[Material] = []
    previews: list[dict[str, Any]] = []
    text_chars = 0
    names: list[str] = []
    for doc_seq, (name, content) in enumerate(batch, 1):
        names.append(name)
        source = staging_dir / name
        source.write_bytes(content)
        try:
            parsed = parse_document(str(source), case_id, doc_seq, session_id=session_id)
        except PdfInputError as exc:
            raise ApiError(422, "parse_failed", f"“{name}”：{exc}") from exc
        except Exception as exc:
            raise ApiError(
                422, "parse_failed", f"“{name}”无法读取，请检查是否损坏、加密或文件内容与扩展名不符"
            ) from exc
        if not parsed:
            raise ApiError(
                422,
                "parse_failed",
                f"“{name}”没有读到文字，请检查是否为空文件；扫描材料请换用清晰的PDF或图片",
            )
        text_chars += sum(len(material.text) for material in parsed)
        if text_chars > MAX_PARSED_TEXT_CHARS:
            raise ApiError(
                413,
                "parsed_text_limit",
                f"解析后的总文本超过 {MAX_PARSED_TEXT_CHARS:,} 字符上限",
            )
        for material in parsed:
            if session_id:
                # source_file is an auditable project-relative source path, not a temp path.
                data = material.model_dump(mode="json")
                data["source_file"] = f"data/cases/{SESSION_CASE_ID}/sessions/{session_id}/{name}"
                material = type(material)(**data)
            materials.append(material)
            previews.append(
                {
                    "material_id": material.material_id,
                    "doc_type": material.doc_type,
                    "seq": material.seq,
                    "page": material.page,
                    "text_origin": (material.meta or {}).get("text_origin", "docx_text"),
                    "source_file": name,
                    "source_region": (material.meta or {}).get("source_region"),
                    "requires_original_check": (material.meta or {}).get(
                        "requires_original_check", False
                    ),
                    "preview": material.text[:50],
                }
            )
    return materials, previews, names


def _upload_file_reports(names: list[str], materials: list[Material]) -> list[dict]:
    return [
        file_report(name, [m for m in materials if Path(m.source_file).name == name])
        for name in names
    ]


def _validate_material_snapshot(materials: list[dict[str, Any]]) -> None:
    if not materials:
        raise ApiError(422, "parse_failed", "卷宗解析后没有可审查的文本材料")
    text_chars = sum(len(str(material.get("text", ""))) for material in materials)
    if text_chars > MAX_PARSED_TEXT_CHARS:
        raise ApiError(
            413,
            "parsed_text_limit",
            f"解析后的总文本超过 {MAX_PARSED_TEXT_CHARS:,} 字符上限",
        )


def _write_json_atomic(path: Path, value: object) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _rules_path() -> Path:
    env = os.environ.get("YINZHENG_RULES")
    return Path(env) if env else _data_dir() / "standards" / "element_rules.yaml"


def _mock_enabled() -> bool:
    """默认演示模式：全局强制 > 任一实际角色未配置时自动 Mock。"""
    if os.environ.get("YINZHENG_FORCE_MOCK") == "1":
        return True
    configured = llm_ready()
    return not all(configured.get(role, False) for role in REVIEW_REQUIRED_ROLES)


def _model_readiness() -> dict[str, Any]:
    """Report configuration only; reachability is intentionally never probed here."""
    configured = llm_ready()
    required = {role: bool(configured.get(role, False)) for role in REVIEW_REQUIRED_ROLES}
    return {
        "review_required_roles": list(REVIEW_REQUIRED_ROLES),
        "review_configured": required,
        "review_ready_for_real": all(required.values()),
        "document_required_role": DOCUMENT_ROLE,
        "document_ready": bool(configured.get(DOCUMENT_ROLE, False)),
        "reachability": "not_checked",
    }


def _require_configured_roles(roles: tuple[str, ...]) -> None:
    configured = llm_ready()
    missing = [role for role in roles if not configured.get(role, False)]
    if missing:
        raise ApiError(
            503,
            "model_not_ready",
            "真实模式所需模型角色未配置：" + "、".join(missing),
        )


def _resolve_mock(requested: bool | None) -> bool:
    """Explicit real requests fail closed; only the documented default may auto-Mock."""
    if requested is True:
        return True
    if requested is False:
        if os.environ.get("YINZHENG_FORCE_MOCK") == "1":
            raise ApiError(503, "mock_forced", "服务当前被配置为全局 Mock，无法执行真实模式")
        _require_configured_roles(REVIEW_REQUIRED_ROLES)
        return False
    return _mock_enabled()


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
        raise ApiError(500, "internal", "会话元数据损坏；敏感细节已省略。") from e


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


def _materials_for_run(state: RunState, run_id: str) -> list[dict[str, Any]] | None:
    """只用本次运行冻结的原文，旧记录不得替换为后来上传的卷宗。"""
    if state.case_id == SESSION_CASE_ID and not state.session_id:
        raise ApiError(404, "not_found", f"运行 {run_id} 不存在")
    if state.materials:
        return state.materials
    return None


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
    run_store = getattr(request.app.state, "run_store", None)
    state = run_store.get(run_id) if run_store else None
    if state and state.case_id == SESSION_CASE_ID and not state.session_id:
        raise ApiError(404, "not_found", f"运行 {run_id} 不存在")
    sid = state.session_id if state else None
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
    """The bounded executor consumes review_iter and stores only sanitized failures."""

    def checkpoint_callback(payload: dict[str, Any]) -> None:
        try:
            saved = store.save_checkpoint(run_id, payload)
        except Exception as exc:
            try:
                store.record_checkpoint_error(run_id, type(exc).__name__)
            except Exception:
                pass
            raise CheckpointPersistenceError("checkpoint persistence failed") from None
        if not saved:
            raise CheckpointPersistenceError("checkpoint persistence failed")

    if store.cancellation_requested(run_id):
        return
    store.set_execution_status(run_id, "running")
    try:
        with cancellation_scope(lambda: store.cancellation_requested(run_id)):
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
                checkpoint_callback=checkpoint_callback,
            ):
                check_cancelled()
                if isinstance(item, PipelineEvent):
                    store.push_event(run_id, item.model_dump(mode="json"))
                else:
                    outcome_crime_id = getattr(item, "crime_id", crime_id)
                    result_snapshot = getattr(item, "result_snapshot", None)
                    if (
                        outcome_crime_id != crime_id
                        or not isinstance(result_snapshot, dict)
                        or result_snapshot.get("crime_id") != crime_id
                    ):
                        raise ValueError("final snapshot is missing the immutable run crime id")
                    store.finish(
                        run_id,
                        {
                            "findings": [f.model_dump(mode="json") for f in item.findings],
                            "coverage": item.coverage,
                            "corroboration": item.corroboration,
                            "closure": item.closure,
                            "pending_review": item.pending_review,
                            "crime_id": outcome_crime_id,
                            "result_snapshot": result_snapshot,
                            "fact_registry": getattr(item, "fact_registry", None),
                            "completion_status": getattr(item, "completion_status", "incomplete"),
                            "stage_statuses": getattr(item, "stage_statuses", {}),
                            "retrieval_hints": getattr(item, "retrieval_hints", []),
                            "model_observations": getattr(item, "model_observations", []),
                            "record": item.record.model_dump(mode="json"),
                            "search_logs": [
                                log.model_dump(mode="json") for log in item.search_logs
                            ],
                        },
                    )
    except ReviewCancelled:
        store.set_execution_status(run_id, "cancelled")
    except Exception:  # provider / parser exceptions can contain prompts, raw facts or credentials
        if store.cancellation_requested(run_id):
            store.set_execution_status(run_id, "cancelled")
        else:
            store.fail(run_id, RUN_FAILURE_MESSAGE)


def create_app() -> FastAPI:
    store = _shared_run_store()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        store.start_execution()
        yield

    app = FastAPI(
        lifespan=lifespan,
        title="印证 · 刑事证据链智能案审",
        version="0.5.0",
        description="Mock 与真实模式共用同一契约（docs/contracts/api-contract.md）",
    )
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
    )
    executor = _PROCESS_EXECUTOR
    document_semaphore = _DOCUMENT_MODEL_SEMAPHORE
    app.state.run_store = store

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
            "model_readiness": _model_readiness(),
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

    @app.post("/api/v1/cases", dependencies=[Depends(_admin_auth)])
    async def upload_case(
        case_id: Annotated[str, Form()], files: Annotated[list[UploadFile], File()]
    ) -> dict:
        """正式案例 A/B/C 的 DOCX/PDF 上传（更新内置卷宗）。

        动态/匿名上传走 `POST /sessions`——不占用正式案例命名空间。
        """
        if case_id not in CASE_IDS:
            raise ApiError(400, "bad_input", f"case_id 须为 A/B/C，收到：{case_id}")
        case_dir = _data_dir() / "cases" / case_id
        case_dir.mkdir(parents=True, exist_ok=True)
        batch = await _receive_uploads(files)
        staging_dir = case_dir / f".upload-{uuid.uuid4().hex}"
        staging_dir.mkdir(parents=False, exist_ok=False)
        try:
            all_materials, previews, names = await run_in_threadpool(
                _parse_upload_batch, batch, case_id, staging_dir
            )
            _validate_material_snapshot(
                [material.model_dump(mode="json") for material in all_materials]
            )
            for name in names:
                (staging_dir / name).replace(case_dir / name)
            _write_json_atomic(
                case_dir / "materials.json",
                [material.model_dump(mode="json") for material in all_materials],
            )
        except ApiError:
            raise
        except Exception as e:
            raise ApiError(422, "parse_failed", "卷宗解析失败；敏感细节已省略。") from e
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
        return {
            "case_id": case_id,
            "materials": previews,
            "total": len(all_materials),
            "files": _upload_file_reports(names, all_materials),
        }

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
        try:
            batch = await _receive_uploads(files)
            all_materials, previews, names = await run_in_threadpool(
                _parse_upload_batch, batch, SESSION_CASE_ID, session_dir, session_id=sid
            )
            _validate_material_snapshot(
                [material.model_dump(mode="json") for material in all_materials]
            )
            _write_json_atomic(
                session_dir / "materials.json",
                [material.model_dump(mode="json") for material in all_materials],
            )
            meta = {
                "session_id": sid,
                "case_id": SESSION_CASE_ID,
                "crime_id": crime_id,
                "label": label,
                "anonymous": True,
                "session_token_sha256": hashlib.sha256(session_token.encode("utf-8")).hexdigest(),
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "source_files": names,
            }
            _write_json_atomic(session_dir / "case_meta.json", meta)
        except ApiError:
            shutil.rmtree(session_dir, ignore_errors=True)
            raise
        except Exception as e:
            shutil.rmtree(session_dir, ignore_errors=True)
            raise ApiError(422, "parse_failed", "卷宗解析失败；敏感细节已省略。") from e
        return {
            "session_id": sid,
            "case_id": SESSION_CASE_ID,
            "crime_id": crime_id,
            "session_token": session_token,
            "label": label,
            "materials": previews,
            "total": len(all_materials),
            "files": _upload_file_reports(names, all_materials),
        }

    @app.get("/api/v1/sessions", dependencies=[Depends(_admin_auth)])
    def list_sessions() -> dict:
        items = _all_sessions()
        return {"items": items, "total": len(items)}

    @app.put("/api/v1/sessions/{sid}/file-type", dependencies=[Depends(_auth)])
    def update_file_type(sid: str, req: MaterialTypeUpdate, request: Request) -> dict:
        _authorize_session(sid, request.headers.get("x-session-token"))
        materials = [Material.model_validate(m) for m in _load_session_materials(sid)]
        selected = [m for m in materials if Path(m.source_file).name == req.filename]
        if not selected:
            raise ApiError(404, "not_found", "该卷宗中没有这个文件")
        from ..ingest.parser import _extract_meta

        for m in selected:
            m.doc_type = req.doc_type
            m.meta = m.meta or {}
            m.meta.pop("speaker", None)
            m.meta.update(_extract_meta(m.text, req.doc_type) or {})
            m.meta["doc_type_basis"] = "用户指定"
            m.meta["parse_warnings"] = [
                w for w in m.meta.get("parse_warnings", []) if not w.startswith("未确定文书类型")
            ]
        # 已启动案审使用自己的冻结快照；更正只影响之后的新案审。
        _write_json_atomic(
            _session_dir(sid) / "materials.json", [m.model_dump(mode="json") for m in materials]
        )
        return {"file": file_report(req.filename, selected)}

    @app.get("/api/v1/sessions/{sid}", dependencies=[Depends(_auth)])
    def session_detail(sid: str, request: Request) -> dict:
        meta = _authorize_session(sid, request.headers.get("x-session-token"))
        mats = _load_session_materials(sid)
        runs = [s.run_id for s in store.latest_first() if s.session_id == sid]
        return {"session": _public_session_meta(meta), "material_count": len(mats), "run_ids": runs}

    @app.delete("/api/v1/sessions/{sid}", dependencies=[Depends(_auth)])
    def delete_session(sid: str, request: Request) -> dict:
        """清空该会话（只影响自己那一个会话；正式案例与其它会话不受影响）。"""
        _authorize_session(sid, request.headers.get("x-session-token"))
        session_dir = _session_dir(sid)
        if not session_dir.exists():
            raise ApiError(404, "not_found", f"会话 {sid} 不存在")
        if any(
            run.session_id == sid and run.status in {"queued", "running", "cancelling"}
            for run in store.latest_first()
        ):
            raise ApiError(409, "run_in_progress", "会话存在运行中的案审，暂不能删除来源材料")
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
        if case_id not in CASE_IDS:
            raise ApiError(404, "not_found", f"案例 {case_id} 不存在")
        materials = _load_case_materials(case_id)
        if materials is None:
            raise ApiError(404, "not_found", f"案例 {case_id} 不存在")
        _validate_material_snapshot(materials)
        crime_id = req.crime_id or _case_crime_id(case_id)
        rules_all = load_rules(_rules_path())
        if crime_id not in rules_all:
            raise ApiError(400, "bad_input", f"规则表 {crime_id} 不存在")
        mock = _resolve_mock(req.mock)

        fixture = None
        if mock:
            fixture_path = _data_dir() / "cases" / case_id / "mock_reply.json"
            if fixture_path.exists():  # 真实首跑输出固化复放（L:elmN 占位自动重映射）
                fixture = {"builder": json.loads(fixture_path.read_text(encoding="utf-8"))}

        run_id = f"{case_id}-{uuid.uuid4().hex[:8]}"
        store.create(run_id, case_id, mock, crime_id=crime_id, materials=materials)
        store.set_execution_status(run_id, "queued")
        if not (_MOCK_EXECUTOR if mock else executor).submit(
            _run_worker,
            (store, run_id, case_id, materials, rules_all, crime_id, fixture, mock),
        ):
            store.discard_unsubmitted(run_id)
            raise ApiError(429, "run_queue_full", "案审队列已满，请稍后重试")
        return {
            "run_id": run_id,
            "mock": mock,
            "mode": "mock" if mock else "real",
            "case_id": case_id,
            "crime_id": crime_id,
        }

    @app.post("/api/v1/sessions/{sid}/runs", dependencies=[Depends(_auth)])
    def start_session_run(sid: str, request: Request, req: RunRequest | None = None) -> dict:
        """在匿名会话里起跑（卷宗取该会话自己的材料，不碰正式案例）。"""
        meta = _authorize_session(sid, request.headers.get("x-session-token"))
        materials = _load_session_materials(sid)
        _validate_material_snapshot(materials)
        rules_all = load_rules(_rules_path())
        crime_id = req.crime_id if req and req.crime_id else meta.get("crime_id", "crime224")
        if crime_id not in rules_all:
            raise ApiError(400, "bad_input", f"规则表 {crime_id} 不存在")
        mock = _resolve_mock(req.mock if req else None)

        run_id = f"{SESSION_CASE_ID}-{sid}-{uuid.uuid4().hex[:12]}"
        store.create(
            run_id,
            SESSION_CASE_ID,
            mock,
            crime_id=crime_id,
            session_id=sid,
            materials=materials,
        )
        store.set_execution_status(run_id, "queued")
        if not (_MOCK_EXECUTOR if mock else executor).submit(
            _run_worker,
            (store, run_id, SESSION_CASE_ID, materials, rules_all, crime_id, None, mock),
        ):
            store.discard_unsubmitted(run_id)
            raise ApiError(429, "run_queue_full", "案审队列已满，请稍后重试")
        return {
            "run_id": run_id,
            "mock": mock,
            "mode": "mock" if mock else "real",
            "session_id": sid,
            "case_id": SESSION_CASE_ID,
            "crime_id": crime_id,
        }

    def run_management(state: RunState) -> dict:
        active = [
            r for r in store.latest_first()[::-1] if r.mock == state.mock and r.status == "queued"
        ]
        stage = state.events[-1].get("stage") if state.events else None
        return {
            "run_id": state.run_id,
            "case_id": state.case_id,
            "crime_id": state.crime_id,
            "mock": state.mock,
            "status": state.status,
            "execution_status": state.status,
            "created_at": state.created_at,
            "updated_at": state.updated_at,
            "started_at": state.started_at,
            "current_stage": stage,
            "queue_position": active.index(state) + 1 if state in active else 0,
        }

    @app.get("/api/v1/runs", dependencies=[Depends(_auth)])
    def list_runs(
        request: Request, case_id: str | None = None, session_id: str | None = None, limit: int = 50
    ) -> dict:
        if session_id:
            _authorize_session(session_id, request.headers.get("x-session-token"))
        elif case_id == SESSION_CASE_ID:
            raise ApiError(400, "bad_input", "查看上传卷宗运行需要提供 session_id 与会话口令。")
        selected = [
            r
            for r in store.latest_first()
            if (
                r.session_id == session_id
                if session_id
                else r.session_id is None and r.case_id != SESSION_CASE_ID
            )
            and (case_id is None or r.case_id == case_id)
        ]
        return {"items": [run_management(r) for r in selected[: max(1, min(limit, 100))]]}

    @app.post("/api/v1/runs/{run_id}/cancel", dependencies=[Depends(_auth)])
    def cancel_run(run_id: str, request: Request) -> dict:
        _authorize_run_access(request, run_id)
        state = store.get(run_id)
        if state is None:
            raise ApiError(404, "not_found", f"运行 {run_id} 不存在")
        store.request_cancel(run_id)
        if state.status == "cancelled":
            (_MOCK_EXECUTOR if state.mock else executor).cancel_pending(run_id)
        return {
            **run_management(state),
            "detail": "正在等待当前模型请求返回后停止。"
            if state.status == "cancelling"
            else "运行已结束。",
        }

    @app.get("/api/v1/runs/{run_id}/events", dependencies=[Depends(_auth)])
    async def run_events(run_id: str, request: Request) -> StreamingResponse:
        _authorize_run_access(request, run_id)
        state = store.get(run_id)
        if state is None:
            raise ApiError(404, "not_found", f"运行 {run_id} 不存在")

        async def stream():
            last = request.headers.get("last-event-id", "")  # EventSource 断线自动重发
            cursor = int(last) if last.isdigit() else 0
            while True:
                events, first_seq, latest_seq, status, error, result = state.event_window()
                if first_seq is not None and cursor < first_seq - 1:
                    gap = {
                        "run_id": run_id,
                        "after_seq": cursor,
                        "oldest_available_seq": first_seq,
                        "latest_available_seq": latest_seq,
                        "resync_url": f"/api/v1/runs/{run_id}",
                    }
                    yield (
                        f"id: {first_seq - 1}\nevent: gap\n"
                        f"data: {json.dumps(gap, ensure_ascii=False)}\n\n"
                    )
                    cursor = first_seq - 1
                elif cursor > latest_seq:
                    gap = {
                        "run_id": run_id,
                        "after_seq": cursor,
                        "oldest_available_seq": first_seq,
                        "latest_available_seq": latest_seq,
                        "resync_url": f"/api/v1/runs/{run_id}",
                    }
                    yield (
                        f"id: {latest_seq}\nevent: gap\n"
                        f"data: {json.dumps(gap, ensure_ascii=False)}\n\n"
                    )
                    cursor = latest_seq

                for ev in events:
                    seq = int(ev["seq"])
                    if seq <= cursor:
                        continue
                    if seq > cursor + 1:
                        gap = {
                            "run_id": run_id,
                            "after_seq": cursor,
                            "next_available_seq": seq,
                            "oldest_available_seq": first_seq,
                            "latest_available_seq": latest_seq,
                            "resync_url": f"/api/v1/runs/{run_id}",
                        }
                        yield (
                            f"id: {seq - 1}\nevent: gap\n"
                            f"data: {json.dumps(gap, ensure_ascii=False)}\n\n"
                        )
                        cursor = seq - 1
                    yield (
                        f"id: {seq}\nevent: pipeline\n"
                        f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                    )
                    cursor = seq
                if status == "done":
                    rec = (result or {}).get("record", {})
                    summary = {
                        "run_id": run_id,
                        "status": "done",
                        "completion_status": (result or {}).get("completion_status", "incomplete"),
                        "finding_count": rec.get("finding_count", 0),
                        "intercepted": rec.get("intercepted", 0),
                        "conclusions_sha256": rec.get("conclusions_sha256", ""),
                    }
                    yield (
                        f"id: {latest_seq}\nevent: done\n"
                        f"data: {json.dumps(summary, ensure_ascii=False)}\n\n"
                    )
                    return
                if status in {"error", "interrupted", "cancelled"}:
                    payload = {"run_id": run_id, "status": status, "detail": error}
                    yield (
                        f"id: {latest_seq}\nevent: error\n"
                        f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                    )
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
        if state.status in {"queued", "running", "cancelling"}:
            raise ApiError(409, "run_in_progress", "运行未结束（先消费 SSE 事件流）")
        if state.status == "error":
            raise ApiError(500, "internal", RUN_FAILURE_MESSAGE)
        if state.status == "cancelled":
            raise ApiError(409, "run_cancelled", "本次运行已取消，未完成审查。")
        if state.status == "interrupted":
            raise ApiError(409, "run_interrupted", state.error or INTERRUPTED_MESSAGE)
        if state.status != "done" or state.result is None:
            raise ApiError(500, "internal", "运行终态数据不可用；请联系管理员并提供 run_id。")
        return state.result

    @app.get("/api/v1/runs/{run_id}", dependencies=[Depends(_auth)])
    def run_detail(run_id: str, request: Request) -> dict:
        """Show an incomplete checkpoint or the final result without conflating the two."""
        _authorize_run_access(request, run_id)
        state = store.get(run_id)
        if state is None:
            raise ApiError(404, "not_found", f"运行 {run_id} 不存在")
        _events, status, _error, _stored_result = state.snapshot()
        checkpoint, checkpoint_status, checkpoint_error_type = state.checkpoint_snapshot()
        if status != "done":
            checkpoint_stages = (
                checkpoint.get("stage_statuses", {}) if isinstance(checkpoint, dict) else {}
            )
            return {
                **run_management(state),
                "completion_status": "incomplete",
                "stage_statuses": checkpoint_stages,
                "checkpoint": checkpoint,
                "checkpoint_status": checkpoint_status,
                "checkpoint_error_type": checkpoint_error_type or None,
            }
        result = _finished_result(run_id)
        return {
            **run_management(state),
            "completion_status": result.get("completion_status", "incomplete"),
            "stage_statuses": result.get("stage_statuses", {}),
            "result_snapshot": result.get("result_snapshot"),
            "fact_registry": result.get("fact_registry"),
            "checkpoint": checkpoint,
            "checkpoint_status": checkpoint_status,
            "checkpoint_error_type": checkpoint_error_type or None,
            "coverage": result["coverage"],
            "audit": result["record"],
            "closure": result.get("closure", {}),
            "corroboration": result.get("corroboration", []),
            "pending_review": result.get("pending_review", []),
            "retrieval_hints": result.get("retrieval_hints", []),
            "model_observations": result.get("model_observations", []),
            "search_logs": result["search_logs"],
        }

    @app.get("/api/v1/runs/{run_id}/materials", dependencies=[Depends(_auth)])
    def run_materials(run_id: str, request: Request) -> dict:
        """Expose this run's frozen source text for consistent result/source viewing."""
        _authorize_run_access(request, run_id)
        state = store.get(run_id)
        if state is None:
            raise ApiError(404, "not_found", f"运行 {run_id} 不存在")
        materials = _materials_for_run(state, run_id)
        if not materials:
            raise ApiError(409, "run_source_snapshot_unavailable", "本次运行缺少冻结来源文本。")
        return {
            "run_id": run_id,
            "case_id": state.case_id,
            "crime_id": state.crime_id,
            "items": materials,
        }

    @app.get("/api/v1/runs/{run_id}/corroboration", dependencies=[Depends(_auth)])
    def run_corroboration(run_id: str, request: Request) -> dict:
        """返回候选材料关联与描述性要件状态计数；不认定支持关系或证明链闭合。"""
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
            "completion_status": result.get("completion_status", "incomplete"),
            "stage_statuses": result.get("stage_statuses", {}),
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
                e["significance_basis"] = "material_associated_with_conflict_finding"
                e["conflict_association_status"] = "material_link_only"
        return {"run_id": run_id, "case_id": state.case_id, "events": events}

    @app.get("/api/v1/findings/{finding_id}", dependencies=[Depends(_auth)])
    def one_finding(finding_id: str, request: Request) -> dict:
        matches = []
        for state in store.latest_first():
            if state.result:
                for f in state.result["findings"]:
                    if f["finding_id"] == finding_id:
                        try:
                            _authorize_run_access(request, state.run_id)
                        except ApiError:
                            # An inaccessible historical collision must not mask an
                            # authorized match or reveal which session owns it.
                            continue
                        matches.append(f)
        if not matches:
            raise ApiError(404, "not_found", f"结论 {finding_id} 不存在")
        if len(matches) > 1:
            raise ApiError(
                409,
                "ambiguous_finding",
                "该结论 ID 在多个可访问运行中重复，请使用运行范围内的结论地址。",
            )
        return matches[0]

    @app.get("/api/v1/runs/{run_id}/findings/{finding_id}", dependencies=[Depends(_auth)])
    def one_run_finding(run_id: str, finding_id: str, request: Request) -> dict:
        """Fetch a finding only within its run; BLIND access uses that run's session token."""
        _authorize_run_access(request, run_id)
        result = _finished_result(run_id)
        for finding in result["findings"]:
            if finding["finding_id"] == finding_id:
                return finding
        raise ApiError(404, "not_found", f"结论 {finding_id} 不存在于运行 {run_id}")

    # ---- 文书生成：严格绑定同一运行快照，并始终以初稿资格返回 ----
    _documents: dict[str, dict] = {}  # document_id → 产物（内存态；重启后按404处理）
    _documents_lock = threading.Lock()
    max_document_history = 500

    def _crime_of(state, snapshot: dict) -> tuple[str, str]:
        crime = snapshot.get("rule_context")
        if (
            not isinstance(crime, dict)
            or crime.get("crime_id") != state.crime_id
            or crime.get("source") != "run_input_rules"
            or not isinstance(crime.get("crime_name"), str)
            or not crime["crime_name"].strip()
            or not isinstance(crime.get("law_ref"), str)
        ):
            raise ApiError(
                409,
                "run_rule_snapshot_unavailable",
                "本次运行缺少匹配的冻结罪名与法条参数，不能用当前规则替代。",
            )
        return crime["crime_name"], crime["law_ref"]

    @app.post("/api/v1/runs/{run_id}/document", dependencies=[Depends(_auth)])
    def gen_document(run_id: str, request: Request, req: DocumentRequest | None = None) -> dict:
        _authorize_run_access(request, run_id)
        state = store.get(run_id)
        if state is None:
            raise ApiError(404, "not_found", f"运行 {run_id} 不存在")
        _events, status, _err, result = state.snapshot()
        if status != "done" or result is None:
            raise ApiError(
                409,
                "run_not_documentable",
                "案审尚无终态结果；请先取得本次运行的完整快照。",
            )
        if not state.materials:
            raise ApiError(
                409,
                "run_source_snapshot_unavailable",
                "本次运行没有可恢复的冻结卷宗文本，不能用当前案卷替代。",
            )
        result_snapshot = result.get("result_snapshot")
        if (
            not isinstance(result_snapshot, dict)
            or result_snapshot.get("crime_id") != state.crime_id
        ):
            raise ApiError(
                409,
                "run_context_unavailable",
                "本次运行的最终快照缺少匹配的有效罪名，不能生成文书。",
            )
        doc_type = (req.doc_type if req else None) or "起诉意见书"
        if doc_type != "起诉意见书":
            raise ApiError(400, "bad_input", f"暂不支持 {doc_type}（当前：起诉意见书）")
        case_id = state.case_id
        materials = _materials_for_run(state, run_id)
        if not materials:
            raise ApiError(409, "run_source_snapshot_unavailable", "本次运行的冻结卷宗文本不可用。")
        crime_name, law_ref = _crime_of(state, result_snapshot)
        mock = state.mock
        if not mock:
            _require_configured_roles(("document",))
        fixture = None
        if mock:
            fx_path = _data_dir() / "cases" / case_id / "mock_document.json"
            if fx_path.exists():
                fixture = json.loads(fx_path.read_text(encoding="utf-8"))
        if not document_semaphore.acquire(blocking=False):
            raise ApiError(429, "document_busy", "当前已有文书生成任务，请稍后重试")
        review_context = {
            "run_id": run_id,
            "case_id": case_id,
            "crime_id": state.crime_id,
            "completion_status": result.get("completion_status", "incomplete"),
            "stage_statuses": result.get("stage_statuses", {}),
            "pending_review": result.get("pending_review", []),
            "retrieval_hints": result.get("retrieval_hints", []),
            "model_observations": result.get("model_observations", []),
            "result_snapshot": result_snapshot,
        }
        try:
            content_md, meta = indictment.generate(
                case_id,
                crime_name,
                law_ref,
                materials,
                fixture=fixture,
                mock=mock,
                review_context=review_context,
                fact_registry=result.get("fact_registry"),
                run_id=run_id,
            )
        except Exception as e:
            raise ApiError(502, "document_generation_failed", DOCUMENT_FAILURE_MESSAGE) from e
        finally:
            document_semaphore.release()
        document_id = f"D-{case_id}-{uuid.uuid4().hex[:12]}"
        artifact = {
            "document_id": document_id,
            "run_id": run_id,
            "case_id": case_id,
            "crime_id": state.crime_id,
            "doc_type": doc_type,
            "content_md": content_md,
            "meta": meta,
        }
        with _documents_lock:
            _documents[document_id] = artifact
            while len(_documents) > max_document_history:
                _documents.pop(next(iter(_documents)))
        return {
            "document_id": document_id,
            "doc_type": doc_type,
            "anchor_stats": meta["anchor_stats"],
            "status": meta.get("status", "unverified_draft"),
            "completion_status": meta.get("completion_status", "incomplete"),
            "source_bound": meta.get("source_bound", False),
            "blocked_clauses": meta.get("blocked_clauses", []),
            "human_approval_status": meta.get("human_approval_status", "pending"),
            "mock": bool(meta.get("mock", mock)),
            "draft_qualification": meta.get(
                "draft_qualification", meta.get("draft_status", "unverified_draft")
            ),
            "run_id": run_id,
            "crime_id": state.crime_id,
        }

    @app.get("/api/v1/documents/{document_id}", dependencies=[Depends(_auth)])
    def get_document(document_id: str, request: Request) -> dict:
        with _documents_lock:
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
