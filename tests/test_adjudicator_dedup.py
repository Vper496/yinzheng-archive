"""裁决去重回归：来自 69 段合成卷宗复放的重叠结论与独立事实。"""

from __future__ import annotations

from app.agents.adjudicator import Adjudicator
from app.schemas import Citation, Finding

SESSION = "BLIND-9db8ecca152a"
RULE_HASH = "R-crime264-elm3"
RULE_PURPOSE = "R-crime264-elm2"
RULE_PRICE = "R-crime264-elm4"

DIAGNOSTIC_QUOTES = {
    "3-8": (
        "答：我大约18时左右把一台灰色平板拿出了共享办公区，后来交给二手设备回收点。"
        "我承认拿走了，但我当时以为那是别人不要的旧设备。"
    ),
    "3-10": "我当时想着先带走看看能不能卖，之后没有主动归还。",
    "3-12": "当天晚上收到一笔1650元。我记得对方说是收设备的钱。",
    "4-10": "提取记录中的模拟校验标识为SHA256-SIM-0001，不是真实哈希值，仅用于测试字段抽取。",
    "4-7": "经设备设置页面核对，摄像设备显示时间比记录人员使用的标准时钟慢6分钟；尚未发现自动校时日志。",
    "6-5": "认定基准日：2026年8月14日；模拟认定金额：2450元。该金额为虚构测试数据，不是正式价格认定结论。",
    "6-6": "认定依据摘要：按虚构的购置时间、设备状态和模拟市场折旧参数进行演示性计算。未引用真实交易平台或真实鉴定机构数据。",
}


def _finding(
    statement: str,
    *materials: str,
    rule_ref: str = RULE_PURPOSE,
    severity: str = "medium",
) -> Finding:
    return Finding(
        type="conflict",
        dimension="authenticity",
        severity=severity,
        statement=statement,
        rule_ref=rule_ref,
        citations=[
            Citation(
                state="verified",
                material_id=f"{SESSION}-{material}",
                quoted_text=DIAGNOSTIC_QUOTES.get(material, "相关记录原文"),
                locator={"path": "exact", "page": 0, "span": [0, 1], "score": 1.0},
            )
            for material in materials
        ],
    )


def _adjudicate(*findings: Finding) -> list[Finding]:
    return Adjudicator({}, "crime264", []).adjudicate(list(findings), [])[0]


def test_merges_diagnostic_4_and_11_with_partially_different_citations():
    # #4 和 #11 都针对“误以为无主”与“带走出售且未归还”的占有目的疑点；
    # 两条只共同引用 3-8，且 #4 额外提到 1650 元回收款。
    first = _finding(
        "犯罪嫌疑人供述之间存在占有目的表述的内在矛盾：其一方面称『我大约18时左右"
        "把一台灰色平板拿出了共享办公区，后来交给二手设备回收点』并在后续陈述中认可"
        "收到1650元回收款，另一方面相关笔录中存在『当时以为那是别人不要的旧设备』与"
        "试图出售且不归还的表述冲突，非法占有目的的主观认定需结合其他证据核实。",
        "3-8",
        "3-12",
        rule_ref=RULE_PURPOSE,
        severity="high",
    )
    reworded = _finding(
        "犯罪嫌疑人供述「我大约18时左右把一台灰色平板拿出了共享办公区……我当时以为"
        "那是别人不要的旧设备」与「我当时想着先带走看看能不能卖，之后没有主动归还」"
        "之间存在占有目的表述上的内在矛盾（以为无主旧物 vs 试图出售且不归还），需结合"
        "其他证据核实其主观故意。",
        "3-8",
        "3-10",
        rule_ref=RULE_PURPOSE,
    )

    assert _adjudicate(first, reworded) == [first]


def test_keeps_overlapping_price_findings_about_basis_and_amount():
    # #3 质疑演示性认定依据；#5 另指出 2450 元虚构数值不能支持数额档，两者共同引 6-6。
    basis_issue = _finding(
        "价格认定书自述认定依据为虚构演示性参数，与作为定案证据所要求的价格认定结论的"
        "客观性要求存在冲突，证据能力存疑。",
        "6-6",
        rule_ref=RULE_PRICE,
        severity="high",
    )
    amount_issue = _finding(
        "价格认定书自述其依据为虚构演示性参数，与定案所要求的价格认定结论客观性要求冲突："
        "『认定基准日：2026年8月14日；模拟认定金额：2450元』，同页明确该金额为虚构测试数据，"
        "数额较大路径及数额档认定不能以该2450元作为依据。",
        "6-5",
        "6-6",
        rule_ref=RULE_PRICE,
        severity="high",
    )

    assert _adjudicate(basis_issue, amount_issue) == [basis_issue, amount_issue]


def test_keeps_overlapping_hash_and_time_basis_findings():
    # #2 只审查模拟哈希；#6 还审查设备慢 6 分钟导致的时间基准问题。
    hash_issue = _finding(
        "电子数据提取记录中的校验标识为模拟值而非真实哈希值，卷内原文自认该值不是真实"
        "哈希值，仅用于测试字段抽取，与真实电子数据固定要求存在冲突，数据同一性无法确认。",
        "4-10",
        rule_ref=RULE_HASH,
        severity="high",
    )
    time_and_hash_issue = _finding(
        "电子数据提取记录中的校验标识与真实电子数据固定要求冲突；监控画面（17时46分进入、"
        "17时55分携物离开）与供述大约18时拿出平板之间的时间对应关系因设备时钟慢6分钟且"
        "无校时证明而无法精确核对，数据同一性与时间基准均无法确认。",
        "4-10",
        "4-7",
        rule_ref=RULE_HASH,
        severity="high",
    )

    assert _adjudicate(hash_issue, time_and_hash_issue) == [hash_issue, time_and_hash_issue]


def test_keeps_same_core_when_amount_or_time_differs():
    amount_1650 = _finding("流水显示回收点支付1650元，付款金额与供述不符。", "3-12")
    amount_1800 = _finding("流水显示回收点支付1800元，付款金额与供述不符。", "3-12")
    time_1800 = _finding("监控显示设备于18时离开，时间与供述不符。", "3-8")
    time_2000 = _finding("监控显示设备于20时离开，时间与供述不符。", "3-8")

    assert _adjudicate(amount_1650, amount_1800) == [amount_1650, amount_1800]
    assert _adjudicate(time_1800, time_2000) == [time_1800, time_2000]


def test_merges_same_funds_issue_when_one_statement_adds_incidental_inflow_word():
    first = _finding(
        "统计表将220000元全部计为涉案支付结算金额，但其中含本人转入又转回的50000元，"
        "统计口径与流水勾稽存在差额50000元。",
        "7-1",
        rule_ref="R-crime287z2-elm4",
    )
    reworded = _finding(
        "资金统计口径与银行流水存在50000元差额：全部入账220000元中含本人账户"
        "转入又转回的50000元，统计说明未剔除该部分，影响结算金额认定。",
        "7-1",
        rule_ref="R-crime287z2-elm4",
    )

    assert _adjudicate(first, reworded) == [first]


def test_keeps_opposite_fund_directions_and_nonoverlapping_materials():
    inflow = _finding("记录载明资金流入公司账户，1650元与供述记载不符。", "3-12")
    outflow = _finding("记录载明资金流出公司账户，1650元与供述记载不符。", "3-12")
    unrelated_record = _finding("记录载明资金流入公司账户，1650元与供述记载不符。", "5-8")

    assert _adjudicate(inflow, outflow) == [inflow, outflow]
    assert _adjudicate(inflow, unrelated_record) == [inflow, unrelated_record]
