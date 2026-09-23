"""三案例统一评测器：last_run_findings.json × ground_truth.json → 正式指标。

用法：python tests/evals/eval_case.py A|B|C
匹配规则（确定性，可复跑对比）：
- 类型必须一致（conflict/procedure/gap）；
- 每条注入缺陷配判别性关键词，finding 语句核心词全中为候选，取覆盖率最高者配对
  （每条 finding 至多配一条缺陷，gap 型按类型直接匹配）；
- 非缺陷陷阱（ground_truth.notes 声明的对照面）单独判别：命中即计 trap_triggered。
产出：指标打印 + data/cases/{case}/eval_v1.json 落盘。
"""
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]

# 判别性关键词：核心词须全部命中（人工标定，每案 n=5 可承受；案例C/conflict2 待实测校准）
CASE_KEYWORDS = {
    'A': {
        'D-gap-1':  ['gap'],
        'D-conf-1': ['董', '入账'],
        'D-conf-2': ['还债', '184'],
        'D-proc-1': ['讯问', '签名'],
        'D-proc-2': ['提取笔录'],
    },
    'B': {
        'D-gap-1':  ['gap'],
        'D-conf-1': ['冯', '入账'],
        'D-conf-2': ['统计', '审计'],
        'D-proc-1': ['完整性校验', '提取'],
        'D-proc-2': ['扣押'],
    },
    'C': {
        'D-gap-1':  ['gap'],
        'D-conf-1': ['续投', '重复'],
        'D-conf-2': ['742', '680'],
        'D-proc-1': ['提取', '二名'],
        'D-proc-2': ['冻结', '期限'],
    },
}
TRAP_KEYWORDS = {
    'A': (['500', '差额'], 'conflict'),
    'B': (['两百', '200', '人'], 'conflict'),
    'C': (['760', '足额'], 'conflict'),
}


def cn_case(case: str):
    run = json.loads((BASE / f'data/cases/{case}/last_run_findings.json')
                     .read_text(encoding='utf-8'))
    gt = json.loads((BASE / f'data/cases/{case}/ground_truth.json')
                    .read_text(encoding='utf-8'))
    return run, gt


def match_gt(finding: dict, keywords: dict, gt_defects: list) -> str | None:
    stmt, ftype = finding['statement'], finding['type']
    best_id, best_cov = None, 0.0
    for gid, kws in keywords.items():
        gt = next(d for d in gt_defects if d['id'] == gid)
        if gt['type'] != ftype:
            continue
        if gid.endswith('gap-1'):
            best_id, best_cov = gid, 1.0 if best_cov == 0 else best_cov
            continue
        hits = sum(1 for k in kws if k in stmt)
        if hits == len(kws) and hits / len(kws) > best_cov:
            best_id, best_cov = gid, hits / len(kws)
    return best_id


def main() -> int:
    case = (sys.argv[1].upper() if len(sys.argv) > 1 else 'A').upper()
    run, gt = cn_case(case)
    findings = run['findings']
    keywords = CASE_KEYWORDS[case]
    trap_kws, trap_type = TRAP_KEYWORDS[case]

    hits: dict[str, str | None] = {}
    matched: set[int] = set()
    trap_hits: list[int] = []
    extra: list[int] = []

    for i, f in enumerate(findings, 1):
        gid = match_gt(f, keywords, gt['defects'])
        if gid and gid not in hits.values():
            hits[gid] = i
            matched.add(i)
        elif f['type'] == trap_type and any(k in f['statement'] for k in trap_kws):
            trap_hits.append(i)
        else:
            extra.append(i)

    total_gt = len(gt['defects'])
    by_type: dict[str, list[str]] = {}
    for d in gt['defects']:
        by_type.setdefault(d['type'], []).append(d['id'])
    recall_by_type = {t: f"{sum(1 for g in ids if g in hits)}/{len(ids)}"
                      for t, ids in by_type.items()}
    total_cites = sum(len(f.get('citations', [])) for f in findings)
    verified = sum(1 for f in findings for c in f.get('citations', [])
                   if c.get('state') == 'verified')
    log_backed = sum(1 for f in findings if f.get('search_log_ids'))

    metrics = {
        'case_id': gt['case_id'],
        'models': run['models'],
        'elapsed_s': run['elapsed_s'],
        'recall': len(hits) / total_gt,
        'recall_by_type': recall_by_type,
        'hits': hits,
        'false_positives': {'count': len(extra), 'trap_triggered': bool(trap_hits),
                            'trap_finding_idx': trap_hits, 'extra_finding_idx': extra},
        'traceability': {'citations_total': total_cites, 'citations_verified': verified,
                         'findings_with_search_logs': log_backed,
                         'findings_total': len(findings)},
        'intercepted': run['audit']['intercepted'],
        'conclusions_sha256': run['audit']['conclusions_sha256'],
    }
    out = BASE / f'data/cases/{case}/eval_v1.json'
    out.write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding='utf-8')

    print(f"案例{case} 评测 | {run['models']['builder']} + {run['models']['auditor']} | "
          f"{run['elapsed_s']}s")
    print(f"检出率 = {len(hits)}/{total_gt} = {len(hits)/total_gt:.0%}  分型: {recall_by_type}")
    for gid, idx in sorted(hits.items(), key=lambda x: (x[1] is None, x[1])):
        print(f"  {'✓' if idx else '✗'} {gid} -> finding#{idx}")
    print(f"误报 {len(extra)} 条 | 陷阱触发={'是' if trap_hits else '否'} finding#{trap_hits}"
          f" | 额外 finding#{extra}")
    print(f"溯源 {verified}/{total_cites} verified | 日志 {log_backed}/{len(findings)} | "
          f"拦截 {run['audit']['intercepted']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
