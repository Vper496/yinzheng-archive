"""语料校验器用例：合成小语料覆盖判定分支 + 真实快照冒烟（缺快照则跳过）。"""
import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SNAPSHOT = REPO / "data" / "laws" / "raw" / "chinese-law-corpus-ce5e48b"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "data" / "laws" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


verify_corpus = _load("verify_corpus")
validate_laws = _load("validate_laws")


def _law(**over: object) -> dict:
    base: dict = {
        "id": "test-law",
        "officialId": "flk-1",
        "title": "测试法",
        "category": "法律",
        "issuingAuthority": "全国人民代表大会",
        "promulgationDate": "2020-05-28",
        "effectiveDate": "2021-01-01",
        "status": "现行有效",
        "source": "https://flk.npc.gov.cn",
        "articleCount": 2,
        "articles": [
            {
                "id": "test-law-0001",
                "articleNumber": 1,
                "displayNumber": "第一条",
                "path": ["第一章"],
                "text": "为了测试。",
                "order": 3,
            },
            {
                "id": "test-law-0002",
                "articleNumber": 2,
                "displayNumber": "第二条",
                "path": ["第一章"],
                "text": "第二条内容。",
                "order": 4,
            },
        ],
    }
    base.update(over)
    return base


def test_valid_law_passes() -> None:
    errors, warnings = validate_laws.validate_law(_law())
    assert errors == []
    assert warnings == []


def test_missing_optional_meta_warns_not_fails() -> None:
    thin = {k: v for k, v in _law().items() if k not in ("officialId", "source", "category")}
    errors, warnings = validate_laws.validate_law(thin)
    assert errors == []
    assert any("officialId" in w for w in warnings)


def test_empty_articles_rejected() -> None:
    errors, _ = validate_laws.validate_law(_law(articles=[]))
    assert any("articles" in e for e in errors)


def test_bad_article_fields_rejected() -> None:
    arts = _law()["articles"]
    arts[0]["id"] = "BAD ID!"  # 非法条文 id
    arts[1]["articleNumber"] = 0  # 非正整数
    errors, _ = validate_laws.validate_law(_law(articles=arts))
    assert any("条文 id 非法" in e for e in errors)
    assert any("articleNumber" in e for e in errors)


def test_duplicate_article_id_rejected() -> None:
    arts = _law()["articles"]
    arts[1]["id"] = arts[0]["id"]
    errors, _ = validate_laws.validate_law(_law(articles=arts))
    assert any("id 重复" in e for e in errors)


def test_article_count_mismatch_rejected() -> None:
    errors, _ = validate_laws.validate_law(_law(articleCount=99))
    assert any("articleCount" in e for e in errors)


def test_counts_script_on_synthetic_snapshot(tmp_path: Path) -> None:
    """对账脚本在合成快照上：index 与文件互相对账，数量不符必须报错。"""
    snap = tmp_path / "snap"
    (snap / "laws").mkdir(parents=True)
    (snap / "guiding-cases").mkdir()
    (snap / "gazette-cases").mkdir()
    index = [{"slug": "test-law", "title": "测试法", "articleCount": 2}]
    (snap / "laws" / "index.json").write_text(json.dumps(index), encoding="utf-8")
    (snap / "laws" / "test-law.json").write_text(json.dumps(_law()), encoding="utf-8")
    (snap / "guiding-cases" / "guiding-1.json").write_text("{}", encoding="utf-8")
    (snap / "gazette-cases" / "gaz-1.json").write_text("{}", encoding="utf-8")

    # 数量与预期（412/278/445）不符 → 报错
    errors = verify_corpus.check_counts(snap)
    assert any("文件数" in e for e in errors) and any("条目数" in e for e in errors)

    # 数量改对 → index slug 与文件一一对应，errors 为空（先清掉上面的小语料再铺满 412）
    (snap / "laws" / "test-law.json").unlink()
    big_index = [{"slug": f"law-{i:04d}", "title": "t", "articleCount": 1} for i in range(412)]
    (snap / "laws" / "index.json").write_text(json.dumps(big_index), encoding="utf-8")
    for i in range(412):
        (snap / "laws" / f"law-{i:04d}.json").write_text(json.dumps(_law(id=f"law-{i:04d}")), encoding="utf-8")
    for i in range(277):
        (snap / "guiding-cases" / f"g{i}.json").write_text("{}", encoding="utf-8")
    for i in range(444):
        (snap / "gazette-cases" / f"z{i}.json").write_text("{}", encoding="utf-8")
    assert verify_corpus.check_counts(snap) == []


@pytest.mark.skipif(not SNAPSHOT.exists(), reason="真实快照未就位（raw/ 未下载）")
def test_real_snapshot_counts_and_sample_law() -> None:
    assert verify_corpus.check_counts() == []
    count, warn_count, errors = validate_laws.validate_snapshot()
    assert count == 412
    assert errors == []  # 唯一已知上游缺陷已豁免；若出现新违例 = 回归，必须修
    assert warn_count >= 1  # 豁免降级留痕在 warnings 里可见
    criminal = json.loads((SNAPSHOT / "laws" / "criminal-law.json").read_text(encoding="utf-8"))
    assert criminal["title"] == "中华人民共和国刑法"
    assert criminal["articleCount"] == 452  # 现行刑法 452 条


@pytest.mark.skipif(not SNAPSHOT.exists(), reason="真实快照未就位（raw/ 未下载）")
def test_known_upstream_defect_still_detectable_raw() -> None:
    """豁免只是快照级放行：裸校验必须仍能抓到缺陷，防止上游修复后豁免失效被无声掩盖。"""
    assert "sfjs-a2df6ac48b" in validate_laws.KNOWN_UPSTREAM_DEFECTS
    data = json.loads((SNAPSHOT / "laws" / "sfjs-a2df6ac48b.json").read_text(encoding="utf-8"))
    raw_errors, _ = validate_laws.validate_law(data)
    assert any("id 重复" in e for e in raw_errors)
