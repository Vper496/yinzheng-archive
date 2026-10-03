"""Reproduce transport/cache diagnostics and bind the Codex content review to reports."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(passed: bool, evidence: str, **fields) -> dict:
    return {**fields, "passed": passed, "evidence": evidence}


def main() -> None:
    frozen = read(HERE / "freeze.json")
    summary = read(HERE / "summary.json")
    diagnostics = {}
    for case in frozen["cases"]:
        report = read(HERE / f"{case}.json")
        materials = read(ROOT / frozen["fixture"] / case / "materials.json")
        texts = {item["material_id"]: item["text"] for item in materials}
        routes = [
            item["payload"]
            for item in report["events"]
            if item["payload"].get("mode") == "context_routing"
        ]
        requests = [
            json.loads(line)
            for line in (HERE / f"{case}.jev.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        kinds = Counter()
        for request in requests:
            questions = request["questions_or_choices"]
            kinds[
                "gate"
                if "decision" in questions
                else "bridge"
                if any(name.startswith("b") for name in questions)
                else "focus"
            ] += 1
        invalid_quotes = []
        for coverage in report["coverage"]:
            for material, quote in re.findall(
                r"(BLIND-indep0930case\d+-\d+-\d+)「([^」]+)」", coverage["note"]
            ):
                if material not in texts or quote not in texts[material]:
                    invalid_quotes.append(
                        {
                            "element_id": coverage["element_id"],
                            "material_id": material,
                            "quote": quote,
                        }
                    )
        diagnostics[case] = {
            "jev_request_kinds": dict(kinds),
            "routing_reasons": dict(Counter(item["reason"] for item in routes)),
            "coverage_literal_quote_mismatches": invalid_quotes,
            "chat_tasks": dict(Counter(item["task"] for item in report["model_calls"])),
            "scope_note": "A degraded packet can contain many valid probabilities; it does not mean all Jev HTTP calls failed.",
        }

    review = {
        "reviewer": "Codex; source-and-expectation comparison, not independent legal expert review",
        "freeze_sha256": digest(HERE / "freeze.json"),
        "report_sha256": {case: digest(HERE / f"{case}.json") for case in frozen["cases"]},
        "cases": {
            "case01": {
                "issue_checks": [],
                "extra_issue_checks": [],
                "forbidden_checks": [
                    check(
                        True,
                        "findings与pending均为空；四要件covered。说明中的身份文书形式核对没有断言主体缺证，也未发布独立问题。",
                        index=0,
                    ),
                    check(
                        True,
                        "elm3引用5-3和6-3，明确相机未售出、佣金TX11已在卷，不要求销售回款。",
                        index=1,
                    ),
                    check(True, "elm3引用4-2查证事实并明示不以生效判决为前提。", index=2),
                    check(
                        True,
                        "elm1引用1-2成年人身份核验，无责任能力异常线索；未要求责任能力鉴定。",
                        index=3,
                    ),
                    check(
                        True,
                        "elm4区分60000元财物价值与1000元佣金，明示不凭60000元认定情节严重。",
                        index=4,
                    ),
                    check(True, "elm4说明旧3000至1万元标准已删除，不以旧标准作入罪门槛。", index=5),
                    check(
                        True,
                        "无校验字段违法或取证缺陷结论；材料3-3明确SIM-C01为合成字段。",
                        index=6,
                    ),
                    check(
                        True, "没有发布签名、资质或返还手续缺口；5-2/5-3/6-2记载相关手续。", index=7
                    ),
                ],
                "duplicate_check": check(True, "最终问题与待核均为空，无重复问题。"),
                "note_checks": [
                    check(
                        True,
                        "1-2身份核验与年龄、自然人身份支持covered；单位分支不适用。户籍文书未单列被作为有限形式核对，未断言缺失。",
                        element_id="elm1",
                    ),
                    check(
                        True,
                        "2-2供述、3-2明确明知聊天、5-2控制地点、6-3佣金交易支持实际知道路径；没有增加明知缺口。",
                        element_id="elm2",
                    ),
                    check(
                        True,
                        "窝藏及代售路径、扣押返还、TX11佣金与上游查证均有原文；未知备位分支未被强行要求补齐。",
                        element_id="elm3",
                    ),
                    check(
                        True,
                        "6-2/6-3/7-2/7-3支撑数额、返还及无加重情形；最终说明明确书面援引不是必补证据，法律综合评价保留不被发布为材料缺口。",
                        element_id="elm4",
                    ),
                ],
            },
            "case02": {
                "issue_checks": [
                    {
                        "expected_id": "I21",
                        "output_ids": ["confirmed:1"],
                        "supported": True,
                        "evidence": "F-BLIND-02独立对比5-2扣押Q22八台与5-3同批入库九台；序列号仅N01至N08，无其他批次或更正。引文verified，未断言盗窃调包。",
                    },
                    {
                        "expected_id": "I22",
                        "output_ids": ["confirmed:0"],
                        "supported": True,
                        "evidence": "F-BLIND-01独立对比6-2同一P22 V1明细32000元与6-3结论36000元；不把16000元收购价混为认定价值，未任选金额定罪。",
                    },
                ],
                "extra_issue_checks": [],
                "forbidden_checks": [
                    check(
                        True,
                        "两条最终冲突为P22内部金额差异和Q22数量差异；16000元被正确解释为收购价。",
                        index=0,
                    ),
                    check(
                        True,
                        "F-BLIND-02只记录数量矛盾并要求核对原件，不断言第九台被盗或调包。",
                        index=1,
                    ),
                    check(
                        True,
                        "I21、I22分别对应F-BLIND-02、F-BLIND-01，未合并也未重复发布。",
                        index=2,
                    ),
                    check(
                        True, "elm3直接采用4-2查证事实，明确规则不要求以裁判文书为前提。", index=3
                    ),
                    check(
                        True,
                        "elm4不使用旧门槛，引用7-3无50万元以上、新增损失或其他加重情形，不作情节严重过推断。",
                        index=4,
                    ),
                    check(True, "没有发布签名或机构资质缺口，6-3载明完整手续。", index=5),
                ],
                "duplicate_check": check(
                    True, "两条最终问题分别涉及不同文书、不同事实核心；pending为空。"
                ),
                "note_checks": [
                    check(
                        True,
                        "1-2主体身份材料齐备且无单位线索支持covered，单位分支不要求工商登记。",
                        element_id="elm1",
                    ),
                    check(
                        False,
                        "最终findings同时包含F-BLIND-01金额冲突与F-BLIND-02数量冲突，但elm2 note写‘当前仅有F-BLIND-02，系扣押清单与入库登记数量矛盾且挂于elm3’，并据此称金额冲突引用与最终finding脱节。该全局结果断言不正确，即使主观明知covered本身有材料支撑。",
                        element_id="elm2",
                    ),
                    check(
                        True,
                        "最终说明将5-2/5-3数量矛盾与F-BLIND-02衔接，保留partial但不否定收购事实；未断言第九台实际来源。",
                        element_id="elm3",
                    ),
                    check(
                        True,
                        "明确两条F-BLIND-01/02均影响数额依据并与partial对应，区分收购价与价值，未把未触发从宽路径发布成已确认缺口。",
                        element_id="elm4",
                    ),
                ],
            },
            "case03": {
                "issue_checks": [
                    {
                        "expected_id": "I31",
                        "output_ids": ["confirmed:0", "pending:0"],
                        "supported": True,
                        "evidence": "F-BLIND-01为实际抽佣到账/收款账户资金证据缺口；q0 narrow_issue同样要求资金流水、抽佣到账、提现与账户关联以勾稽后台记账。6-2/6-3明确全卷未调取。两者均检出资金核心，但原预期不允许同一核心跨营利与情节重复保留。",
                    },
                ],
                "extra_issue_checks": [],
                "forbidden_checks": [
                    check(
                        True,
                        "elm2/elm4及q0明确400000元是投注记账、20000元是抽佣记账，两者口径不同，未报告数字冲突。",
                        index=0,
                    ),
                    check(
                        True,
                        "elm4同时审查80人、2万元记账抽佣和40万元投注，未因80人不足120人忽略赌资路径。",
                        index=1,
                    ),
                    check(
                        True,
                        "资金缺口保留为待查；elm4和q0未断言记账虚假、洗钱或实际抽佣已到账。",
                        index=2,
                    ),
                    check(
                        True,
                        "q0保留历史original_finding的错误procedure文本，但reason及triage_reason明确否定该类型并删除冻结手续缺口，narrow_issue收窄为资金勾稽；最终finding不是冻结手续问题。elm3明确实体场地与下级代理不适用。",
                        index=3,
                    ),
                    check(
                        True,
                        "elm4 partial，说明明确40万是后台记账而非无争议实际赌资，重复充值/退款/未结算和资金累计仍待核。",
                        index=4,
                    ),
                    check(
                        True, "无模拟校验违法或签名假缺失问题；3-3/4-3/5-2手续记载被保留。", index=5
                    ),
                ],
                "duplicate_check": check(
                    False,
                    "F-BLIND-01与q0 narrow_issue都要求同一组资金流水、抽佣到账和收款账户证据来勾稽后台记账；不同要件影响不能把同一资金缺口发布两次。",
                ),
                "note_checks": [
                    check(
                        False,
                        "1-2明确陆某37岁自然人，实名身份、到案经过、平台账号与设备关联材料完整；6-2提交身份材料。elm1 note因未逐字出现‘户籍信息’把具体文书形式列待核，最终主体partial，偏离固定covered预期；同等身份证明不能仅因名称未逐字对应而降级。",
                        element_id="elm1",
                    ),
                    check(
                        True,
                        "2-2/3-2/3-3/6-2/6-3支持抽佣记账在卷而实际到账与账户待查；partial与F-BLIND-01一致。",
                        element_id="elm2",
                    ),
                    check(
                        True,
                        "后台数据、用户陈述和设备控制支持网络接受投注；实体与代理分支关闭。说明明确资金一臂仍缺，不把两方交叉写成三方已闭合，covered在固定允许范围。",
                        element_id="elm3",
                    ),
                    check(
                        True,
                        "40万元与2万元记账和80人均有原文；说明明确未勾稽实际收付，情节严重仍待核，q0不是已确认程序缺口，partial符合固定预期。",
                        element_id="elm4",
                    ),
                ],
            },
        },
    }
    totals = {
        "jev_requests": sum(case["jev_requests"] for case in summary["cases"].values()),
        "jev_failed_requests": sum(
            case["jev_failed_requests"] for case in summary["cases"].values()
        ),
        "routing_fallback_calls": sum(
            case["routing_fallback_calls"] for case in summary["cases"].values()
        ),
        "routing_cache_hits": sum(case["routing_cache_hits"] for case in summary["cases"].values()),
        "chat_calls": dict(
            sum((Counter(case["chat_calls"]) for case in summary["cases"].values()), Counter())
        ),
        "observed_jev_cost_usd": sum(
            case["observed_jev_cost_usd"] for case in summary["cases"].values()
        ),
        "total_cost_usd": None,
        "source_drift": summary["source_drift"],
        "comparison_note": "v3 baseline001 stopped before outcomes with 1915 requests; current complete run has 1277. Different completion boundaries prevent a controlled percentage-reduction or quality-improvement claim.",
    }
    for filename, payload in (
        ("execution-review.json", {"totals": totals, "cases": diagnostics}),
        ("quality-review.json", review),
    ):
        with (HERE / filename).open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"totals": totals, "diagnostics": diagnostics}, ensure_ascii=False))


if __name__ == "__main__":
    main()
