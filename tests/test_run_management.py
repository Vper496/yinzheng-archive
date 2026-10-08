import importlib
import threading
import pytest

from fastapi.testclient import TestClient

from app.api.runstore import RunExecutor, RunStore
from app.cancellation import ReviewCancelled, cancellation_scope, check_cancelled

api = importlib.import_module("app.api.app")


def test_observer_constructor_does_not_interrupt_live_owner(tmp_path):
    database = tmp_path / "runs.db"
    owner = RunStore(database)
    owner.start_execution()
    owner.create("live", "A", False)
    observer = RunStore(database)
    assert observer.get("live").status == "running"
    with pytest.raises(RuntimeError, match="已有执行服务"):
        observer.start_execution()
    assert RunStore(database).get("live").status == "running"
    assert owner.save_checkpoint(
        "live",
        {
            "schema_version": "pipeline.checkpoint.v1",
            "run_id": "live",
            "case_id": "A",
            "crime_id": "crime224",
        },
    )


def test_repeated_asgi_startup_with_same_owner_does_not_recover_live_work(tmp_path, monkeypatch):
    store = RunStore(tmp_path / "runs.db")
    monkeypatch.setattr(api, "_shared_run_store", lambda: store)
    with TestClient(api.create_app()):
        store.create("live", "A", False)
    with TestClient(api.create_app()):
        assert store.get("live").status == "running"


@pytest.mark.parametrize("stage", ["builder", "scoped"])
def test_stage_thread_propagates_cancel_and_waits_for_inflight_request(stage, monkeypatch):
    from app import orchestrator

    materials = [
        {
            "material_id": "A-1-1",
            "case_id": "A",
            "doc_type": "询问笔录",
            "title": "笔录",
            "source_file": "test.docx",
            "page": 0,
            "seq": 1,
            "text": "设备时间慢6分钟。",
        }
    ]
    rules = {"crime264": {"elements": [{"element_id": "elm2", "desc": "盗窃行为"}]}}
    entered, release, cancel, observed, finished = [threading.Event() for _ in range(5)]
    followup = threading.Event()

    def blocked_build(*args, **kwargs):
        kwargs["event_callback"](
            {
                "stage": "builder",
                "event_type": "review_progress",
                "message": "正在等待模型",
                "payload": {},
            }
        )
        entered.set()
        release.wait(3)
        check_cancelled()
        followup.set()
        return [], [], [], {}

    def blocked_scope(*args, **kwargs):
        kwargs["progress_callback"](
            {
                "stage": "auditor",
                "event_type": "review_progress",
                "message": "正在等待模型",
                "payload": {},
            }
        )
        entered.set()
        release.wait(3)
        check_cancelled()
        followup.set()
        raise AssertionError("cancelled scope continued")

    monkeypatch.setattr(
        orchestrator.functional_builder,
        "build",
        blocked_build if stage == "builder" else lambda *a, **k: ([], [], [], {}),
    )
    monkeypatch.setattr(orchestrator.reconciler, "run", lambda *a, **k: [])
    monkeypatch.setattr(orchestrator.scoped_review, "review", blocked_scope)

    def consume():
        try:
            with cancellation_scope(cancel.is_set):
                for item in orchestrator.review_iter(materials, rules, "crime264", "A", mock=False):
                    if getattr(item, "event_type", "") == "review_progress":
                        observed.set()
        except ReviewCancelled:
            finished.set()

    consumer = threading.Thread(target=consume)
    consumer.start()
    try:
        assert entered.wait(2)
        assert observed.wait(1), "progress must be visible before the request returns"
        cancel.set()
        assert not finished.wait(0.15), "terminal cancellation must wait for the request"
        release.set()
        consumer.join(2)
        assert finished.is_set()
        assert not followup.is_set(), "child must not send another paid request"
    finally:
        release.set()
        consumer.join(4)


def test_mock_lane_finishes_while_real_lane_is_blocked():
    real = RunExecutor(queue_capacity=1)
    mock = RunExecutor(queue_capacity=1)
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def blocked():
        entered.set()
        release.wait(2)

    assert real.submit(blocked, ())
    assert entered.wait(1)
    try:
        assert mock.submit(finished.set, ())
        assert finished.wait(1)
    finally:
        release.set()


def test_router_pool_cancel_stops_queued_decision_requests(monkeypatch):
    from app.jev.client import JevClient
    from app.jev.context_router import ContextRouter, RoutingPolicy

    entered, release, cancel, finished = [threading.Event() for _ in range(4)]
    calls = []

    def transport(*args):
        calls.append(args)
        entered.set()
        release.wait(2)
        check_cancelled()
        raise AssertionError("cancelled decision continued")

    router = ContextRouter(
        JevClient(batch_transport=transport),
        policy=RoutingPolicy(workers=1, full_context_max_items=0),
    )

    def consume():
        try:
            with cancellation_scope(cancel.is_set):
                router.prepare(
                    [{"task": "check fact"}],
                    [{"id": str(i), "content": "source"} for i in range(4)],
                )
        except ReviewCancelled:
            finished.set()

    worker = threading.Thread(target=consume)
    worker.start()
    try:
        assert entered.wait(1)
        cancel.set()
        release.set()
        worker.join(2)
        assert finished.is_set()
        assert len(calls) == 1
    finally:
        release.set()
        worker.join(3)


def test_cancel_queue_releases_admission_without_interrupting_active_worker():
    executor = RunExecutor(queue_capacity=1)
    entered, release, queued_called = threading.Event(), threading.Event(), threading.Event()

    def blocked(_store, _run_id):
        entered.set()
        release.wait(2)

    assert executor.submit(blocked, (None, "active"))
    assert entered.wait(1)
    try:
        assert executor.submit(lambda *_: queued_called.set(), (None, "queued"))
        assert not executor.submit(lambda: None, ())
        assert executor.cancel_pending("queued")
        assert not executor.cancel_pending("active")
        assert executor.submit(lambda: None, ())
        assert not queued_called.is_set()
    finally:
        release.set()


def test_cancelled_queue_never_calls_pipeline_and_restart_is_honest(tmp_path, monkeypatch):
    store = RunStore(tmp_path / "runs.db")
    store.create("queued", "A", True)
    store.set_execution_status("queued", "queued")
    assert store.request_cancel("queued") == "cancelled"
    monkeypatch.setattr(
        api, "review_iter", lambda *a, **k: (_ for _ in ()).throw(AssertionError("paid work"))
    )
    api._run_worker(store, "queued", "A", [], {}, "crime224", None, True)
    assert store.get("queued").status == "cancelled"
    store.create("live", "A", False)
    store.set_execution_status("live", "running")
    assert store.request_cancel("live") == "cancelling"
    with cancellation_scope(lambda: store.cancellation_requested("live")):
        try:
            check_cancelled()
        except ReviewCancelled:
            pass
        else:
            raise AssertionError("cancellation was ignored")
    recovered = RunStore(tmp_path / "runs.db")
    recovered.start_execution()
    assert recovered.get("queued").status == "cancelled"
    assert recovered.get("live").status == "interrupted"
    assert recovered.get("live").started_at


def test_list_excludes_anonymous_runs_and_cancel_requires_session_token(tmp_path, monkeypatch):
    store = RunStore(tmp_path / "runs.db")
    monkeypatch.setattr(api, "_shared_run_store", lambda: store)
    monkeypatch.delenv("YINZHENG_API_TOKEN", raising=False)

    def authorize(sid, token):
        if sid != "owner" or token != "correct":
            raise api.ApiError(401, "unauthorized", "需要会话口令")
        return {}

    monkeypatch.setattr(api, "_authorize_session", authorize)
    with TestClient(api.create_app()) as client:
        store.create("public", "A", True)
        store.create("secret", "BLIND", True, session_id="owner")
        assert [r["run_id"] for r in client.get("/api/v1/runs").json()["items"]] == ["public"]
        assert client.get("/api/v1/runs?session_id=owner").status_code == 401
        assert client.post("/api/v1/runs/secret/cancel").status_code == 401
        assert store.get("secret").status == "running"
        headers = {"X-Session-Token": "correct"}
        assert [
            r["run_id"]
            for r in client.get("/api/v1/runs?session_id=owner", headers=headers).json()["items"]
        ] == ["secret"]
        response = client.post("/api/v1/runs/secret/cancel", headers=headers)
        assert response.json()["status"] == "cancelling"
        assert (
            client.get("/api/v1/runs/secret", headers=headers).json()["completion_status"]
            == "incomplete"
        )


def test_active_cancel_waits_for_request_boundary_without_success_or_followup(
    tmp_path, monkeypatch
):
    store = RunStore(tmp_path / "runs.db")
    store.create("live", "A", False)
    entered, release, followup = threading.Event(), threading.Event(), threading.Event()

    def pipeline(*args, **kwargs):
        entered.set()
        release.wait(2)
        check_cancelled()
        followup.set()
        yield None

    monkeypatch.setattr(api, "review_iter", pipeline)
    worker = threading.Thread(
        target=api._run_worker, args=(store, "live", "A", [], {}, "crime224", None, False)
    )
    worker.start()
    assert entered.wait(1)
    assert store.request_cancel("live") == "cancelling"
    assert worker.is_alive()
    release.set()
    worker.join(1)
    assert not worker.is_alive()
    assert store.get("live").status == "cancelled"
    assert not followup.is_set()
    assert store.get("live").result is None
