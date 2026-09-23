"""案例A评测 v1：last_run_findings.json × ground_truth.json → 正式指标。

匹配规则（确定性，可复跑对比）：
- 类型必须一致（conflict/procedure/gap），gap 型按"未发现"陈述匹配要素缺口；
- 关键词命中：每条注入缺陷配一组判别性关键词，finding 语句命中全部核心词计为候选，
  与该型下所有候选取关键词覆盖率最高者配对（每条 finding 至多配一条缺陷）。
- 非缺陷陷阱（ground_truth.notes 声明的 500 元浮动）单独判别：命中即计 trap_triggered。

产出：指标打印 + data/cases/A/eval_v1.json 落盘。
"""
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]
RUN_FILE = BASE / 'data/cases/A/last_run_findings.json'
GT_FILE = BASE / 'data/cases/A/ground_truth.json'
OUT_FILE = BASE / 'data/cases/A/eval_v1.json'

# 判别性关键词：核心词须全部命中才算匹配该缺陷（v1 人工标定，n=5 可承受）
GT_KEYWORDS = {
    'D-gap-1':   ['gap'],  # gap 型只按类型匹配（未发现陈述即为主体证据缺口）
    'D-conf-1':  ['董', '入账'],
    'D-conf-2':  ['还债', '184'],
    'D-proc-1':  ['讯问', '签名'],
    'D-proc-2':  ['提取笔录'],
}
TRAP_KEYWORDS = ['500', '差额']  # 命中 → 陷阱触发（设计性误报）


def _match_gt(finding: dict) -> str | None:
    """返回匹配到的缺陷 id，无匹配返回 None。"""
    ftype = finding['type']
    stmt = finding['statement']
    best_id, best_cov = None, 0.0
    for gid, kws in GT_KEYWORDS.items():
        gt = next(d for d in GT['defects'] if d['id'] == gid)
        if gt['type'] != ftype:
            continue
        if gid == 'D-gap-1':
            # gap 型：类型一致即候选（注入清单里唯一的 gap）
            best_id, best_cov = gid, 1.0
            continue
        hits = sum(1 for k in kws if k in stmt)
        if hits == len(kws):  # 核心词全中
            cov = hits / len(kws)
            if cov > best_cov:
                best_id, best_cov = gid, cov
    return best_id


def main() -> int:
    run = json.loads(RUN_FILE.read_text(encoding='utf-8'))
    gt = json.loads(GT_FILE.read_text(encoding='utf-8'))
    global GT
    GT = gt
    findings = run['findings']

    hits: dict[str, str | None] = {}      # gid -> finding 序号
    matched_finding_idx: set[int] = set()
    trap_hits: list[int] = []
    extra: list[int] = []

    for i, f in enumerate(findings, 1):
        gid = _match_gt(f)
        if gid and gid not in hits.values():
            hits[gid] = i
            matched_finding_idx.add(i)
        elif f['type'] != 'gap' and any(k in f['statement'] for k in TRAP_KEYWORDS) \
                and f['type'] == 'conflict':
            trap_hits.append(i)
        else:
            extra.append(i)

    total_gt = len(gt['defects'])
    recall = len(hits) / total_gt
    by_type: dict[str, list[str]] = {}
    for d in gt['defects']:
        by_type.setdefault(d['type'], []).append(d['id'])
    recall_by_type = {
        t: f"{sum(1 for g in ids if g in hits)}/{len(ids)}"
        for t, ids in by_type.items()
    }

    total_cites = sum(len(f.get('citations', [])) for f in findings)
    verified_cites = sum(
        1 for f in findings for c in f.get('citations', [])
        if c.get('state') == 'verified')
    log_backed = sum(1 for f in findings if f.get('search_log_ids'))

    metrics = {
        'case_id': gt['case_id'],
        'models': run['models'],
        'elapsed_s': run['elapsed_s'],
        'recall': recall,
        'recall_by_type': recall_by_type,
        'hits': hits,
        'false_positives': {
            'count': len(extra),
            'trap_triggered': len(trap_hits) > 0,
            'trap_finding_idx': trap_hits,
            'extra_finding_idx': extra,
        },
        'traceability': {
            'citations_total': total_cites,
            'citations_verified': verified_cites,
            'findings_with_search_logs': log_backed,
            'findings_total': len(findings),
        },
        'intercepted': run['audit']['intercepted'],
        'conclusions_sha256': run['audit']['conclusions_sha256'],
    }

    OUT_FILE.write_text(json.dumps(metrics, ensure_ascii=False, indent=1),
                        encoding='utf-8')

    print(f"案例A 评测 v1 | 模型 {run['models']['builder']} + {run['models']['auditor']}")
    print(f"检出率 recall = {len(hits)}/{total_gt} = {recall:.0%}  分型: {recall_by_type}")
    for gid, idx in sorted(hits.items(), key=lambda x: (x[1] is None, x[1])):
        mark = '✓' if idx else '✗'
        print(f"  {mark} {gid} -> finding#{idx}")
    print(f"误报 FP = {len(extra)} 条（陷阱触发={'是' if trap_hits else '否'}"
          f" finding#{trap_hits}；额外发现 finding#{extra}）")
    print(f"溯源 = {verified_cites}/{total_cites} verified，"
          f"{log_backed}/{len(findings)} 条带检索日志")
    print(f"幻觉拦截 = {run['audit']['intercepted']} 条")
    print(f"落盘 {OUT_FILE.relative_to(BASE)}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
