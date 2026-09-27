"""评测结果追加式归档测试（AgentA 复审 #5）。

锁死纪律：评测结果**永不覆盖**——同一口径重跑生成新文件并加序号，
每个文件内嵌 _meta（提交/提示词版本/口径备注），历史结果可追溯。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime as _datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests" / "evals"))

import result_store  # noqa: E402


def test_write_result_never_overwrites(tmp_path, monkeypatch):
    monkeypatch.setattr(result_store, "RESULTS_DIR", tmp_path)

    class FixedDateTime(_datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 9, 27, 12, 0)

    monkeypatch.setattr(result_store, "datetime", FixedDateTime)
    payload = {"A": {"recall_mean": 0.667}}

    first = result_store.write_result(
        "variance", payload, prompt_version="builder-v0.7", cases=["A"], n_rounds=3
    )
    second = result_store.write_result(
        "variance", payload, prompt_version="builder-v0.7", cases=["A"], n_rounds=3
    )

    assert first.exists() and second.exists()
    assert first != second, "同条件重跑必须落两个文件，不得覆盖"
    assert second.name.endswith("-2.json")
    assert json.loads(first.read_text(encoding="utf-8"))["data"] == payload


def test_meta_records_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(result_store, "RESULTS_DIR", tmp_path)
    path = result_store.write_result(
        "ab_injection", {"A": {}}, prompt_version="builder-v0.7", cases=["A"], n_rounds=2
    )
    doc = json.loads(path.read_text(encoding="utf-8"))
    meta = doc["_meta"]
    assert meta["name"] == "ab_injection"
    assert meta["prompt_version"] == "builder-v0.7"
    assert meta["cases"] == ["A"] and meta["n_rounds"] == 2
    assert meta["git_rev"]  # 提交号（非 git 环境为 unknown，字段仍在）
    assert "models" in meta
    assert "不得覆盖" in meta["note"]  # 口径备注：不固化单一答辩指标
    assert doc["data"] == {"A": {}}  # 原始产物原样留档，不重排不改写


def test_committed_result_sets_keep_provenance():
    """仓库内已归档的结果集：文件名带时间戳，_meta 缺省的旧集在 README 中登记出处。"""
    results = Path(__file__).resolve().parent / "evals" / "results"
    names = sorted(p.name for p in results.glob("*.json"))
    assert "variance_20260927_1631_v07.json" in names  # 新集：口径与数字留档
    assert "ab_injection_20260926_ab2.json" in names
    readme = (results / "README.md").read_text(encoding="utf-8")
    for token in (
        "variance_20260927_1631_v07.json",
        "ab_injection_20260926_ab2.json",
        "a588ef8",
        "不得把任何一次结果固化",
    ):
        assert token in readme, f"README 必须登记出处与纪律：{token}"
