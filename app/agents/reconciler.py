"""印证 · 确定性核对器（规则引擎层）— 能列清单的交给代码算，规则算不了的才交给大模型。

分工纪律（设计书 §4.2 补充，2026-09-23）：
- 可枚举清单（金额勾稽、程序手续核对、应然证据存在性）由本模块**确定性**产出候选结论；
- 语义矛盾（供述vs审计覆盖、时间线推理）仍由 Builder(LLM) 产出；
- 两路候选汇合后统一过 Locator 定位 + Auditor 拦截门——规则引擎的结论同样零幻觉放行。

每个 check 返回 candidate dict（与 Finding 字段同形），由 orchestrator 合并进
builder 候选并去重（同材料+同检查不重复报）。
"""
from __future__ import annotations

import re

from ..schemas import Finding, dimension_of

# 金额提取：支持 1,234,567.89元 / 46万元 / 250500.00 元
AMOUNT_RE = re.compile(r'(\d[\d,]*(?:\.\d+)?)(?:\s*)(万元|元)')
ABSOLUTE_TOLERANCE = 500.0        # 差额 ≤500 元视为零头（A 案陷阱量级）
# 豁免词：两份被比对材料任一含这些词 = 差额已有口径说明，不报
DISCLAIMER_WORDS = ('差异说明', '浮动', '系部分', '按约定', '上下浮动', '手续费',
                    '未足额缴款', '续投', '更正')

# 电子数据载体的特征词：提取对象含这些词才要求"完整性校验值"
EVIDENCE_DIGITAL_WORDS = ('电子数据', '微信', '聊天', '手机', '台账', '硬盘', '电脑', '数据')
INTEGRITY_WORDS = ('完整性校验值', '校验值', 'MD5', 'SHA', '哈希', '镜像校验')


def _amounts(text: str) -> list[float]:
    out = []
    for num, unit in AMOUNT_RE.findall(text):
        v = float(num.replace(',', ''))
        out.append(v * 10000 if unit == '万元' else v)
    return out


def _mk(finding_id: str, ftype: str, statement: str, severity: str,
        material_id: str, quoted: str, rule_ref: str, remediation: str) -> dict:
    return {
        'check_id': finding_id,
        'type': ftype,
        'dimension': dimension_of(ftype),
        'statement': statement,
        'severity': severity,
        'rule_ref': rule_ref,
        'citations': [{'material_id': material_id, 'quoted_text': quoted}],
        'search_log_ids': [],
        'remediation': remediation,
        'source': 'reconciler',   # 标记来源：规则引擎（区别于 LLM 候选）
    }


def check_amount_reconciliation(materials: list[dict]) -> list[dict]:
    """统计表合计 vs 审计认定合计：可解析时做减法，无说明的差额报 conflict。"""
    cands: list[dict] = []
    stat_total = audit_total = None
    stat_mat = audit_mat = None
    for m in materials:
        if '统计' in m.get('title', '') and stat_total is None:
            nums = _amounts(m['text'])
            if nums:
                stat_total, stat_mat = max(nums), m
        if m.get('doc_type') == '司法审计报告' and audit_total is None:
            nums = _amounts(m['text'])
            if nums:
                audit_total, audit_mat = max(nums), m
    if stat_total and audit_total and stat_mat and audit_mat:
        diff = abs(stat_total - audit_total)
        if diff > ABSOLUTE_TOLERANCE:
            ok = any(w in audit_mat['text'] or w in stat_mat['text'] for w in DISCLAIMER_WORDS)
            if not ok:
                quoted = next((s for s in re.split(r'[。；]', audit_mat['text'])
                               if _amounts(s)), audit_mat['text'][:60])
                cands.append(_mk(
                    'RECON-AMOUNT', 'conflict',
                    f'涉案数额统计表合计（{stat_total:,.0f}元）与司法审计认定合计'
                    f'（{audit_total:,.0f}元）相差 {diff:,.0f} 元，卷内无差异说明，'
                    '数额勾稽存在缺口', 'high',
                    audit_mat['material_id'], quoted,
                    '金额勾稽', '核对统计表与审计口径，要求审计补充差异说明或更正统计表'))
    return cands


def amount_exemptions(materials: list[dict]) -> list[dict]:
    """金额豁免对清单：统计×审计材料对已做减法、差额在容差内或已有口径说明
    ——裁决器据此对只引用这些材料的 LLM 金额冲突做确定性否决（陷阱误报归零）。"""
    exemptions: list[dict] = []
    stat_total = audit_total = None
    stat_mat = audit_mat = None
    for m in materials:
        if '统计' in m.get('title', '') and stat_total is None:
            nums = _amounts(m['text'])
            if nums:
                stat_total, stat_mat = max(nums), m
        if m.get('doc_type') == '司法审计报告' and audit_total is None:
            nums = _amounts(m['text'])
            if nums:
                audit_total, audit_mat = max(nums), m
    if not (stat_total and audit_total and stat_mat and audit_mat):
        return exemptions
    diff = abs(stat_total - audit_total)
    has_disclaimer = any(w in audit_mat['text'] or w in stat_mat['text']
                         for w in DISCLAIMER_WORDS)
    if diff <= ABSOLUTE_TOLERANCE or has_disclaimer:
        exemptions.append({
            'materials': sorted({stat_mat['material_id'], audit_mat['material_id']}),
            'diff': round(diff, 2),
            'reason': '容差内' if diff <= ABSOLUTE_TOLERANCE else '审计已说明口径',
        })
    return exemptions


def check_evidence_integrity(materials: list[dict]) -> list[dict]:
    """电子数据提取笔录必须记载完整性校验值或封存说明（两高一部电子数据规定第5条）。"""
    cands: list[dict] = []
    for m in materials:
        if m.get('doc_type') != '提取笔录':
            continue
        text = m['text']
        is_digital = any(w in text for w in EVIDENCE_DIGITAL_WORDS)
        has_integrity = any(w in text for w in INTEGRITY_WORDS)
        if is_digital and not has_integrity:
            quoted = text[:min(60, len(text))]
            cands.append(_mk(
                'RECON-INTEGRITY', 'procedure',
                f"{m['title']}（{m['material_id']}）提取对象为电子数据，但笔录未记载"
                '计算完整性校验值，亦未见原始存储介质封存说明，电子数据完整性保障'
                '缺失', 'medium',
                m['material_id'], quoted,
                '两高一部电子数据规定第5条',
                '补充计算完整性校验值或对原始存储介质封存并记录'))
    return cands


def check_extractor_count(materials: list[dict]) -> list[dict]:
    """提取人员应二名以上（两高一部电子数据规定第7条）。"""
    cands: list[dict] = []
    for m in materials:
        if m.get('doc_type') != '提取笔录':
            continue
        text = m['text']
        mm = re.search(r'提取人[：:]([^。；]{2,40})', text)
        if mm:
            names = re.findall(r'[\u4e00-\u9fa5]{2,3}', mm.group(1))
            names = [n for n in names if n not in ('等人', '等')]
            if 0 < len(names) < 2:
                cands.append(_mk(
                    'RECON-EXTRACTOR', 'procedure',
                    f"{m['title']}（{m['material_id']}）仅载明提取人一名（{names[0]}），"
                    '不符合收集、提取电子数据应当由二名以上侦查人员进行的规定', 'medium',
                    m['material_id'], mm.group(0),
                    '两高一部电子数据规定第7条',
                    '由二名以上侦查人员重新签认提取过程或补充说明'))
    return cands


def check_freeze_notice(materials: list[dict]) -> list[dict]:
    """冻结文书应载明数额与期限（程序规定第239条）。"""
    cands: list[dict] = []
    for m in materials:
        t = m.get('title', '') + m.get('text', '')
        if '冻结' in t and ('通知书' in t or '冻结手续' in t):
            text = m['text']
            if '冻结' in text and '期限' not in text:
                quoted = text[:min(60, len(text))]
                cands.append(_mk(
                    'RECON-FREEZE', 'procedure',
                    f"{m['title']}（{m['material_id']}）未载明冻结期限（亦未见冻结数额"
                    '的明确记载），不符合协助冻结财产通知书应明确账户、数额、期限、'
                    '范围的要求', 'medium',
                    m['material_id'], quoted,
                    '公安部令第159号第239条',
                    '补充载明冻结数额与期限，或办理继续冻结手续'))
    return cands


def check_required_evidence_detect(materials: list[dict], rules: dict,
                                   crime_id: str) -> list[dict]:
    """应然证据存在性核对：required_evidence 配了 detect 词表的证据类型，
    全卷无任何命中 → 产出 gap 候选（词表命中=可能存在，交给 LLM/审计深查；
    零命中=确定性缺失，规则引擎直接报缺——这就是"清单交代码"的缺口版）。"""
    cands: list[dict] = []
    corpus = '\n'.join(m['text'] for m in materials)
    for elm in rules.get(crime_id, {}).get('elements', []):
        for req in elm.get('required_evidence', []):
            kws = req.get('detect') or []
            if kws and not any(k in corpus for k in kws):
                type_name = req.get('type', '证据')
                cands.append(_mk(
                    f"RECON-GAP-{elm.get('element_id')}-{type_name}", 'gap',
                    f"在已检索范围内未发现「{type_name}」类证据材料（要件"
                    f"{elm.get('element_id')}：{elm.get('desc', '')[:30]}…），"
                    f"标准要求应存在而全卷缺失", 'high',
                    materials[0]['material_id'] if materials else '',
                    materials[0]['text'][:60] if materials else '',
                    f"R-{crime_id}-{elm.get('element_id')}",
                    f"补充收集{type_name}：{req.get('desc', '')}"))
    return cands


ALL_CHECKS = [check_amount_reconciliation, check_evidence_integrity,
              check_extractor_count, check_freeze_notice]


def run(materials: list[dict], existing: list[Finding] | None = None,
        rules: dict | None = None, crime_id: str | None = None) -> list[dict]:
    """跑全部确定性检查，返回候选结论（dict 形态，进 orchestrator 统一门禁）。

    existing：Builder 已放行/已产出的发现——同材料+同类型已有覆盖时不重复报。
    rules/crime_id：提供时启用应然证据 detect 词表核对（规则表驱动）。
    """
    cands: list[dict] = []
    for check in ALL_CHECKS:
        cands.extend(check(materials))
    if rules and crime_id:
        cands.extend(check_required_evidence_detect(materials, rules, crime_id))
    if existing:
        def covered(c: dict) -> bool:
            c_mat = {x['material_id'] for x in c['citations']}
            for f in existing:
                if f.type != c['type']:
                    continue
                f_mat = {x.material_id for x in f.citations}
                if c_mat & f_mat:
                    return True
            return False
        cands = [c for c in cands if not covered(c)]
    return cands
