"""印证 · 运行仓（RunStore）——案审运行的状态与事件缓冲，SSE 数据源（P0.5）。

流水线在后台线程里消费 review_iter，事件逐条入仓；SSE 端点从仓里
顺序取发（Last-Event-ID 断线重连 = 从仓里 seq 之后重放，契约缓存 500 条）。
单进程内存态：演示规模足够（最近 50 次运行），多 worker 部署不在本阶段范围。
"""
from __future__ import annotations

import threading

MAX_RUNS = 50          # 仓里最多保留的运行数（FIFO 淘汰）
MAX_EVENTS = 500       # 每次运行最多缓存事件数（契约约定）


class RunState:
    """一次案审运行的全量状态。事件列表只增不改，读侧快照遍历。"""

    def __init__(self, run_id: str, case_id: str, mock: bool):
        self.run_id = run_id
        self.case_id = case_id
        self.mock = mock
        self.status = "running"          # running / done / error
        self.events: list[dict] = []     # PipelineEvent.model_dump(mode="json")
        self.error = ""
        self.result: dict | None = None  # {findings, coverage, record, search_logs}

    def snapshot(self) -> tuple[list[dict], str, str, dict | None]:
        """读侧原子快照（CPython 下 list 赋值引用即快照，锁外读安全）。"""
        return list(self.events), self.status, self.error, self.result


class RunStore:
    def __init__(self, max_runs: int = MAX_RUNS):
        self._runs: dict[str, RunState] = {}
        self._lock = threading.Lock()
        self._max_runs = max_runs

    def create(self, run_id: str, case_id: str, mock: bool) -> RunState:
        with self._lock:
            self._runs[run_id] = RunState(run_id, case_id, mock)
            while len(self._runs) > self._max_runs:            # FIFO 淘汰最旧
                self._runs.pop(next(iter(self._runs)))
            return self._runs[run_id]

    def get(self, run_id: str) -> RunState | None:
        with self._lock:
            return self._runs.get(run_id)

    def latest_first(self) -> list[RunState]:
        """全部运行状态，新→旧（结论反查用）。"""
        with self._lock:
            return list(self._runs.values())[::-1]

    def push_event(self, run_id: str, event: dict) -> None:
        with self._lock:
            state = self._runs.get(run_id)
            if state and len(state.events) < MAX_EVENTS:
                state.events.append(event)

    def finish(self, run_id: str, result: dict) -> None:
        with self._lock:
            state = self._runs.get(run_id)
            if state:
                state.result = result
                state.status = "done"

    def fail(self, run_id: str, message: str) -> None:
        with self._lock:
            state = self._runs.get(run_id)
            if state:
                state.error = message
                state.status = "error"
