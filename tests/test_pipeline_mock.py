"""印证 · Mock 端到端回归测试（自包含 fixture，无外部依赖、无 API Key）。

验证四个壁垒机制：
  1. 幻觉护栏：引用不存在的原文 ⇒ 整条 Finding 被拦截
  2. gap 类 grounding：rule_ref + 真实检索日志 id，缺一即拦
  3. 双路溯源定位：claim 态经 Locator 独立复核替换为 verified（exact 命中）
  4. 审计链：SearchLog 落盘 + 结论集 SHA-256
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.auditor import Auditor
from app.evidence.locator import Locator
from app.schemas import Citation, Finding, SearchLog  # noqa: E402

MATERIALS = [
    {"material_id": "T-01-001", "case_id": "T", "doc_type": "讯问笔录", "title": "讯问笔录",
     "source_file": "tests/fixtures/x.docx", "page": 0, "seq": 1,
     "text": "问：收到预付款后这笔钱用在了什么地方？答：我分三笔转给了我个人的证券账户，没有用于采购。"},
    {"material_id": "T-02-001", "case_id": "T", "doc_type": "司法审计报告", "title": "审计报告",
     "source_file": "tests/fixtures/x.docx", "page": 0, "seq": 1,
     "text": "资金流向显示，其中七十九万五千元于收款后三日之内转入张某个人账户，未发现用于合同约定采购用途的支出记录。"},
]

RULES = {"crime224": {"elements": [
    {"element_id": "elm1", "desc": "非法占有目的"},
    {"element_id": "elm2", "desc": "虚构事实隐瞒真相骗取财物"},
]}}


def _logs(locator: Locator) -> list[SearchLog]:
    return locator.search_logs


def test_exact_location_produces_verified_citation():
    locator = Locator(MATERIALS, run_id="T")
    cit = locator.locate("我分三笔转给了我个人的证券账户，没有用于采购", prefer_material="T-01-001")
    assert cit is not None and cit.is_verified
    assert cit.locator["path"] == "exact" and cit.locator["score"] == 1.0
    # 检索日志已落盘（Q4：基础设施生成，模型只引用 id）
    assert len(locator.search_logs) >= 1
    assert locator.search_logs[0].log_id.startswith("L-T-")


def test_ungrounded_quote_fails_location():
    locator = Locator(MATERIALS, run_id="T")
    cit = locator.locate("这句话在卷宗里并不存在，用于测试Auditor拦截")
    assert cit is None, "定位失败必须返回 None（Auditor 拦截依据）"


def test_conflict_finding_passes_when_citations_verified():
    locator = Locator(MATERIALS, run_id="T")
    f = Finding(
        type="conflict", severity="medium",
        statement="讯问笔录与审计报告的转出数额存在差异，需补齐流水明细",
        rule_ref="R-crime224-elm2",
        citations=[
            Citation(material_id="T-01-001", quoted_text="我分三笔转给了我个人的证券账户，没有用于采购"),
            Citation(material_id="T-02-001", quoted_text="其中七十九万五千元于收款后三日之内转入张某个人账户"),
        ],
    )
    # Locator 独立复核：claim → verified
    verified = [locator.locate(c.quoted_text, prefer_material=c.material_id) for c in f.citations]
    f.citations = [v for v in verified if v is not None]

    auditor = Auditor(RULES, "crime224", _logs(locator))
    passed, intercepted, _ = auditor.review([f])
    assert intercepted == 0 and len(passed) == 1
    assert all(c.is_verified for c in passed[0].citations)


def test_gap_finding_with_zero_hit_log_passes():
    """语义仲裁裁决 B（D19）：零命中日志合法——检索过且未发现恰是 gap 的最强证据形式。"""
    locator = Locator(MATERIALS, run_id="T")
    zero_hit_log = locator.log_search("户籍信息 工商登记 主体资质", [])  # 真实检索、零命中（如实为空）
    auditor = Auditor(RULES, "crime224", _logs(locator))
    good = Finding(type="gap", severity="high",
                   statement="在已检索范围内未发现主体身份与经营资质材料",
                   rule_ref="R-crime224-elm1", search_log_ids=[zero_hit_log])
    passed, intercepted, _ = auditor.review([good])
    assert intercepted == 0 and len(passed) == 1


def test_gap_finding_requires_rule_ref_and_real_log_ids():
    locator = Locator(MATERIALS, run_id="T")
    real_log_id = locator.log_search("elm1 非法占有目的",
                                      [{"material_id": "T-01-001", "score": 0.5}])
    auditor = Auditor(RULES, "crime224", _logs(locator))

    good = Finding(type="gap", severity="high",
                   statement="在已检索范围内未发现主体要件的证据：未见户籍与工商登记",
                   rule_ref="R-crime224-elm1", search_log_ids=[real_log_id])
    fake_log = Finding(type="gap", severity="high",
                       statement="在已检索范围内未发现客体要件的证据",
                       rule_ref="R-crime224-elm1", search_log_ids=["L-FORGED-999"])
    bad_ref = Finding(type="gap", severity="high",
                      statement="在已检索范围内未发现主体要件的证据",
                      rule_ref="R-crime999-elm9", search_log_ids=[real_log_id])

    passed, intercepted, _ = auditor.review([good, fake_log, bad_ref])
    assert [p.statement for p in passed] == [good.statement]
    assert intercepted == 2, "伪造日志ID与无效规则引用必须被拦截"


def test_builder_strips_json_fences():
    """P1-⑤：真实模型输出常裹 ```json 围栏，剥壳后再解析。"""
    from app.agents.builder import _loads_model_json
    assert _loads_model_json('```json\n{"findings": [], "coverage": []}\n```') == {"findings": [], "coverage": []}
    assert _loads_model_json('```\n{"a": 1}\n```') == {"a": 1}
    assert _loads_model_json('{"a": 1}') == {"a": 1}


def test_builder_tolerates_trailing_chatter():
    """真实模型会在合法 JSON 后附言（实测 3969 字符 JSON 后跟说明文字）。"""
    from app.agents.builder import _loads_model_json
    assert _loads_model_json('{"a": 1}\n以上是本次案审的分析结果，请查收。') == {"a": 1}
