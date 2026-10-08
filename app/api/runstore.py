"""SQLite-backed run state and a bounded, single-process review executor.

The service is intentionally deployed with one ASGI worker. SQLite preserves runs,
events and session authorization across process restarts; unfinished work is marked
interrupted on startup and is never resumed as if execution had continued.
"""

from __future__ import annotations

import json
import queue
import sqlite3
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_RUNS = 500  # Retain this many terminal runs; active runs are never evicted.
MAX_EVENTS = 500  # Per-run sequence ring, retained in SQLite.
MAX_WORKERS = 1  # Each mode has its own bounded lane; real calls remain serialized.
MAX_QUEUED_RUNS = 4  # Plus the active worker, bounds accepted unfinished work.
INTERRUPTED_MESSAGE = "服务重启时案审尚未完成；没有自动续跑，请重新提交运行。"
CHECKPOINT_SCHEMA_VERSION = "pipeline.checkpoint.v1"


class CheckpointPersistenceError(RuntimeError):
    """Safe signal that a checkpoint could not be committed to the run store."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class RunState:
    """In-process view of one durable run row and its bounded event window."""

    def __init__(
        self,
        run_id: str,
        case_id: str,
        mock: bool,
        crime_id: str,
        session_id: str | None,
        materials: Sequence[dict[str, Any]] = (),
        status: str = "running",
        error: str = "",
        result: dict[str, Any] | None = None,
        checkpoint: dict[str, Any] | None = None,
        checkpoint_status: str = "none",
        checkpoint_error_type: str = "",
        events: Sequence[dict[str, Any]] = (),
        created_at: str | None = None,
    ) -> None:
        self.run_id = run_id
        self.case_id = case_id
        self.crime_id = crime_id
        self.session_id = session_id
        self.materials = [dict(material) for material in materials]
        self.mock = mock
        self.status = (
            status  # queued / running / cancelling / cancelled / done / error / interrupted
        )
        self.events: list[dict[str, Any]] = list(events)[-MAX_EVENTS:]
        self.error = error
        self.result = result
        self.checkpoint = checkpoint
        self.checkpoint_status = checkpoint_status
        self.checkpoint_error_type = checkpoint_error_type
        self.created_at = created_at or _utc_now()
        self.started_at = None
        self.updated_at = self.created_at
        self._lock = threading.RLock()

    def snapshot(self) -> tuple[list[dict[str, Any]], str, str, dict[str, Any] | None]:
        """Return the legacy four-part read view; event sequences remain on each item."""
        with self._lock:
            return list(self.events), self.status, self.error, self.result

    def event_window(
        self,
    ) -> tuple[list[dict[str, Any]], int | None, int, str, str, dict[str, Any] | None]:
        """Return the retained ring plus true sequence bounds and terminal state."""
        with self._lock:
            first = int(self.events[0]["seq"]) if self.events else None
            latest = int(self.events[-1]["seq"]) if self.events else 0
            return list(self.events), first, latest, self.status, self.error, self.result

    def checkpoint_snapshot(self) -> tuple[dict[str, Any] | None, str, str]:
        with self._lock:
            return self.checkpoint, self.checkpoint_status, self.checkpoint_error_type


class RunStore:
    """SQLite persistence for runs and their last ``max_events`` sequenced events."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        max_runs: int = MAX_RUNS,
        max_events: int = MAX_EVENTS,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_runs = max(0, max_runs)
        self.max_events = max(1, max_events)
        self._runs: dict[str, RunState] = {}
        self._lock = threading.RLock()
        self._execution_lock = None
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path, timeout=10.0)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout = 10000")
        db.execute("PRAGMA foreign_keys = ON")
        return db

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = self._connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    def _initialize(self) -> None:
        with self._db() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    case_id TEXT NOT NULL,
                    crime_id TEXT NOT NULL,
                    session_id TEXT,
                    mock INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    error TEXT NOT NULL DEFAULT '',
                    materials_json TEXT NOT NULL DEFAULT '[]',
                    result_json TEXT,
                    checkpoint_json TEXT,
                    checkpoint_status TEXT NOT NULL DEFAULT 'none',
                    checkpoint_error_type TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            columns = {row["name"] for row in db.execute("PRAGMA table_info(runs)").fetchall()}
            if "materials_json" not in columns:
                db.execute("ALTER TABLE runs ADD COLUMN materials_json TEXT NOT NULL DEFAULT '[]'")
            checkpoint_columns = {
                "checkpoint_json": "TEXT",
                "checkpoint_status": "TEXT NOT NULL DEFAULT 'none'",
                "checkpoint_error_type": "TEXT NOT NULL DEFAULT ''",
                "started_at": "TEXT",
            }
            for name, definition in checkpoint_columns.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE runs ADD COLUMN {name} {definition}")
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS run_events (
                    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
                    seq INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, seq)
                )
                """
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS run_events_by_run_seq ON run_events(run_id, seq)"
            )
        self._load()

    def start_execution(self) -> None:
        """Only the ASGI execution owner may recover abandoned work, never an import."""
        with self._lock:
            if self._execution_lock is not None:
                return
            handle = open(str(self.db_path) + ".worker.lock", "a+b")
            try:
                import os

                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    if not handle.read(1):
                        handle.write(b"0")
                        handle.flush()
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (OSError, BlockingIOError) as exc:
                handle.close()
                raise RuntimeError("案审数据库已有执行服务占用，不能启动第二个执行服务。") from exc
            self._execution_lock = handle
            # Keep the lock for the process lifetime, including daemon workers after
            # an ASGI client closes. Releasing it earlier could corrupt live work.
            with self._db() as db:
                db.execute(
                    "UPDATE runs SET status = 'interrupted', error = ?, updated_at = ? "
                    "WHERE status IN ('queued', 'running', 'cancelling')",
                    (INTERRUPTED_MESSAGE, _utc_now()),
                )
            self._load()

    def _load(self) -> None:
        with self._db() as db:
            rows = db.execute("SELECT * FROM runs ORDER BY created_at, run_id").fetchall()
            loaded: dict[str, RunState] = {}
            for row in rows:
                event_rows = db.execute(
                    "SELECT payload_json FROM run_events WHERE run_id = ? ORDER BY seq",
                    (row["run_id"],),
                ).fetchall()
                result = json.loads(row["result_json"]) if row["result_json"] else None
                checkpoint = json.loads(row["checkpoint_json"]) if row["checkpoint_json"] else None
                events = [json.loads(item["payload_json"]) for item in event_rows]
                loaded[row["run_id"]] = RunState(
                    run_id=row["run_id"],
                    case_id=row["case_id"],
                    crime_id=row["crime_id"],
                    session_id=row["session_id"],
                    materials=json.loads(row["materials_json"] or "[]"),
                    mock=bool(row["mock"]),
                    status=row["status"],
                    error=row["error"],
                    result=result,
                    checkpoint=checkpoint,
                    checkpoint_status=row["checkpoint_status"],
                    checkpoint_error_type=row["checkpoint_error_type"],
                    events=events,
                    created_at=row["created_at"],
                )
                loaded[row["run_id"]].updated_at = row["updated_at"]
                loaded[row["run_id"]].started_at = row["started_at"]
        with self._lock:
            self._runs = loaded

    def create(
        self,
        run_id: str,
        case_id: str,
        mock: bool,
        crime_id: str = "crime224",
        session_id: str | None = None,
        materials: Sequence[dict[str, Any]] = (),
    ) -> RunState:
        now = _utc_now()
        materials_json = json.dumps(
            list(materials), ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
        state = RunState(
            run_id,
            case_id,
            mock,
            crime_id,
            session_id,
            materials=materials,
            created_at=now,
        )
        with self._lock:
            with self._db() as db:
                db.execute(
                    "INSERT INTO runs(run_id, case_id, crime_id, session_id, mock, status, "
                    "error, materials_json, result_json, created_at, updated_at) "
                    "VALUES(?, ?, ?, ?, ?, 'running', '', ?, NULL, ?, ?)",
                    (run_id, case_id, crime_id, session_id, int(mock), materials_json, now, now),
                )
                # Retention applies only to terminal history. No active run is eligible.
                stale = db.execute(
                    "SELECT run_id FROM runs WHERE status NOT IN ('queued', 'running', 'cancelling') AND run_id != ? "
                    "ORDER BY created_at DESC, run_id DESC LIMIT -1 OFFSET ?",
                    (run_id, self.max_runs),
                ).fetchall()
                stale_ids = [row["run_id"] for row in stale]
                if stale_ids:
                    placeholders = ",".join("?" for _ in stale_ids)
                    db.execute(f"DELETE FROM runs WHERE run_id IN ({placeholders})", stale_ids)
            self._runs[run_id] = state
            for stale_id in stale_ids:
                self._runs.pop(stale_id, None)
        return state

    def set_execution_status(self, run_id: str, status: str) -> bool:
        with self._lock:
            state = self._runs.get(run_id)
            if state is None:
                return False
            with state._lock:
                if state.status not in {"queued", "running", "cancelling"}:
                    return False
                if state.status == "cancelling" and status != "cancelled":
                    return False
                now = _utc_now()
                with self._db() as db:
                    db.execute(
                        "UPDATE runs SET status = ?, updated_at = ?, started_at = CASE WHEN ? = 'running' THEN ? ELSE started_at END WHERE run_id = ?",
                        (status, now, status, now, run_id),
                    )
                state.status = status
                state.updated_at = now
                if status == "running":
                    state.started_at = now
                return True

    def cancellation_requested(self, run_id: str) -> bool:
        state = self.get(run_id)
        return bool(state and state.status in {"cancelling", "cancelled"})

    def request_cancel(self, run_id: str) -> str | None:
        with self._lock:
            state = self._runs.get(run_id)
            if state is None:
                return None
            self.set_execution_status(
                run_id, "cancelled" if state.status == "queued" else "cancelling"
            )
            return state.status

    def discard_unsubmitted(self, run_id: str) -> None:
        """Roll back a newly created row when bounded executor admission fails."""
        with self._lock:
            state = self._runs.get(run_id)
            if (
                state is None
                or state.status not in {"queued", "running", "cancelling"}
                or state.events
            ):
                return
            with self._db() as db:
                db.execute(
                    "DELETE FROM runs WHERE run_id = ? AND status IN ('queued', 'running', 'cancelling')",
                    (run_id,),
                )
            self._runs.pop(run_id, None)

    def get(self, run_id: str) -> RunState | None:
        with self._lock:
            return self._runs.get(run_id)

    def latest_first(self) -> list[RunState]:
        """All retained runs, newest first; active runs are included."""
        with self._lock:
            return list(self._runs.values())[::-1]

    def push_event(self, run_id: str, event: dict[str, Any]) -> bool:
        """Persist an event with its producer-assigned sequence and trim the ring."""
        raw_seq = event.get("seq")
        if isinstance(raw_seq, bool) or not isinstance(raw_seq, int) or raw_seq < 1:
            raise ValueError("pipeline event must carry a positive integer seq")
        payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        with self._lock:
            state = self._runs.get(run_id)
            if state is None:
                return False
            with state._lock:
                if state.status not in {"queued", "running", "cancelling"}:
                    return False
                latest = int(state.events[-1]["seq"]) if state.events else 0
                if raw_seq <= latest:
                    return False  # Callback/yield duplicate: never manufacture another seq.
                with self._db() as db:
                    db.execute(
                        "UPDATE runs SET updated_at = ? WHERE run_id = ?", (_utc_now(), run_id)
                    )
                    db.execute(
                        "INSERT INTO run_events(run_id, seq, payload_json, created_at) "
                        "VALUES(?, ?, ?, ?)",
                        (run_id, raw_seq, payload, _utc_now()),
                    )
                    db.execute(
                        "DELETE FROM run_events WHERE run_id = ? AND seq NOT IN "
                        "(SELECT seq FROM run_events WHERE run_id = ? "
                        "ORDER BY seq DESC LIMIT ?)",
                        (run_id, run_id, self.max_events),
                    )
                state.updated_at = _utc_now()
                state.events.append(event)
                if len(state.events) > self.max_events:
                    del state.events[: len(state.events) - self.max_events]
        return True

    def save_checkpoint(self, run_id: str, payload: dict[str, Any]) -> bool:
        """Persist the newest safe JSON checkpoint only when it belongs to this run."""
        with self._lock:
            state = self._runs.get(run_id)
            if state is None:
                return False
            with state._lock:
                if state.status not in {"queued", "running", "cancelling"}:
                    return False
                try:
                    if not isinstance(payload, dict):
                        raise ValueError("checkpoint must be a JSON object")
                    expected = {
                        "schema_version": CHECKPOINT_SCHEMA_VERSION,
                        "run_id": state.run_id,
                        "case_id": state.case_id,
                        "crime_id": state.crime_id,
                    }
                    if any(payload.get(key) != value for key, value in expected.items()):
                        raise ValueError("checkpoint identity does not match its run row")
                    payload_json = json.dumps(
                        payload,
                        ensure_ascii=False,
                        separators=(",", ":"),
                        allow_nan=False,
                    )
                    with self._db() as db:
                        cursor = db.execute(
                            "UPDATE runs SET checkpoint_json = ?, checkpoint_status = 'saved', "
                            "checkpoint_error_type = '', updated_at = ? "
                            "WHERE run_id = ? AND status IN ('queued', 'running', 'cancelling')",
                            (payload_json, _utc_now(), run_id),
                        )
                        if cursor.rowcount != 1:
                            raise RuntimeError("checkpoint run row is not writable")
                    state.checkpoint = json.loads(payload_json)
                    state.checkpoint_status = "saved"
                    state.checkpoint_error_type = ""
                    return True
                except Exception as exc:
                    try:
                        self.record_checkpoint_error(run_id, type(exc).__name__)
                    except Exception:
                        # Memory still reports the checkpoint failure if SQLite itself is down.
                        state.checkpoint_status = "error"
                        state.checkpoint_error_type = "CheckpointSaveError"
                    return False

    def record_checkpoint_error(self, run_id: str, error_type: str) -> bool:
        """Persist only the checkpoint failure class, never exception text or payload."""
        safe_type = (
            error_type
            if error_type.isascii() and error_type.isidentifier()
            else "CheckpointSaveError"
        )
        safe_type = safe_type[:80]
        with self._lock:
            state = self._runs.get(run_id)
            if state is None:
                return False
            with state._lock:
                if state.status not in {"queued", "running", "cancelling"}:
                    return False
                state.checkpoint_status = "error"
                state.checkpoint_error_type = safe_type
                # Keep the last valid checkpoint; only status and safe class metadata change.
                with self._db() as db:
                    cursor = db.execute(
                        "UPDATE runs SET checkpoint_status = 'error', "
                        "checkpoint_error_type = ?, updated_at = ? "
                        "WHERE run_id = ? AND status IN ('queued', 'running', 'cancelling')",
                        (safe_type, _utc_now(), run_id),
                    )
                    return cursor.rowcount == 1

    def event_window(
        self, run_id: str
    ) -> tuple[list[dict[str, Any]], int | None, int, str, str, dict[str, Any] | None] | None:
        state = self.get(run_id)
        return state.event_window() if state else None

    def finish(self, run_id: str, result: dict[str, Any]) -> None:
        result_json = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        now = _utc_now()
        with self._lock:
            state = self._runs.get(run_id)
            if state is None:
                return
            with state._lock:
                if state.status == "cancelling":
                    self.set_execution_status(run_id, "cancelled")
                    return
                if state.status not in {"queued", "running", "cancelling"}:
                    return
                with self._db() as db:
                    cursor = db.execute(
                        "UPDATE runs SET result_json = ?, status = 'done', error = '', "
                        "updated_at = ? WHERE run_id = ? AND status IN ('queued', 'running', 'cancelling')",
                        (result_json, now, run_id),
                    )
                    if cursor.rowcount != 1:
                        return
                state.result = result
                state.error = ""
                state.status = "done"
                state.updated_at = now

    def fail(self, run_id: str, message: str) -> None:
        now = _utc_now()
        with self._lock:
            state = self._runs.get(run_id)
            if state is None:
                return
            with state._lock:
                if state.status == "cancelling":
                    self.set_execution_status(run_id, "cancelled")
                    return
                if state.status not in {"queued", "running", "cancelling"}:
                    return
                with self._db() as db:
                    cursor = db.execute(
                        "UPDATE runs SET status = 'error', error = ?, updated_at = ? "
                        "WHERE run_id = ? AND status IN ('queued', 'running', 'cancelling')",
                        (message, now, run_id),
                    )
                    if cursor.rowcount != 1:
                        return
                state.error = message
                state.status = "error"
                state.updated_at = now


class RunExecutor:
    """One fixed daemon worker plus a bounded queue and total in-flight admission."""

    def __init__(
        self,
        *,
        max_workers: int = MAX_WORKERS,
        queue_capacity: int = MAX_QUEUED_RUNS,
    ) -> None:
        if max_workers < 1 or queue_capacity < 0:
            raise ValueError("executor needs at least one worker and a non-negative queue")
        self.max_workers = max_workers
        self.queue_capacity = queue_capacity
        self._capacity = threading.BoundedSemaphore(max_workers + queue_capacity)
        self._queue: queue.Queue[tuple[Callable[..., Any], tuple[Any, ...]]] = queue.Queue(
            maxsize=max_workers + queue_capacity
        )
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []

    def submit(self, target: Callable[..., Any], args: Sequence[Any]) -> bool:
        if not self._capacity.acquire(blocking=False):
            return False
        try:
            self._start_workers()
            self._queue.put_nowait((target, tuple(args)))
        except (RuntimeError, queue.Full):
            self._capacity.release()
            return False
        return True

    def _start_workers(self) -> None:
        with self._lock:
            while len(self._threads) < self.max_workers:
                index = len(self._threads) + 1
                worker = threading.Thread(
                    target=self._run,
                    name=f"yinzheng-review-{index}",
                    daemon=True,
                )
                worker.start()
                self._threads.append(worker)

    def cancel_pending(self, run_id: str) -> bool:
        """Release admission for a queued run; executing work keeps its capacity."""
        with self._queue.mutex:
            for item in list(self._queue.queue):
                _target, args = item
                if len(args) > 1 and args[1] == run_id:
                    self._queue.queue.remove(item)
                    self._queue.unfinished_tasks -= 1
                    if self._queue.unfinished_tasks == 0:
                        self._queue.all_tasks_done.notify_all()
                    self._queue.not_full.notify()
                    self._capacity.release()
                    return True
        return False

    def _run(self) -> None:
        while True:
            target, args = self._queue.get()
            try:
                target(*args)
            except Exception:
                # Run workers own sanitized state reporting; keep the fixed worker alive.
                pass
            finally:
                self._queue.task_done()
                self._capacity.release()
