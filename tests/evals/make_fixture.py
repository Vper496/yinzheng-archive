"""把真实案审结果固化为 Mock 复放 fixture（演示三罪名零成本复演）。

用法：python tests/evals/make_fixture.py B|C
读取 data/cases/{case}/last_run_findings_run4.json → 生成 data/cases/{case}/case_fixture.json。
转换纪律：
- verified 引用还原为 claim 态 {material_id, quoted_text}（Mock 后由 Locator 重新定位验证）；
- search_log_ids 换成 L:elmN 占位符（orchestrator remap 会映回当次真实日志 id）；
- coverage 原样搬运（其 search_log_ids 同样转占位符）。
"""
import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]


def _to_placeholder(log_ids: list[str], rule_ref: str) -> list[str]:
    m = re.search(r'elm\d+', rule_ref or '')
    return [f"L:{m.group(0)}"] if m and log_ids else []


def main() -> int:
    case = (sys.argv[1].upper() if len(sys.argv) > 1 else 'B').upper()
    src = BASE / f'data/cases/{case}/last_run_findings_run4.json'
    run = json.loads(src.read_text(encoding='utf-8'))

    findings = []
    for f in run['findings']:
        findings.append({
            'type': f['type'],
            'statement': f['statement'],
            'severity': f.get('severity', 'medium'),
            'rule_ref': f.get('rule_ref', ''),
            'citations': [{'material_id': c['material_id'],
                           'quoted_text': c['quoted_text']}
                          for c in f.get('citations', [])],
            'search_log_ids': _to_placeholder(f.get('search_log_ids', []),
                                              f.get('rule_ref', '')),
            'remediation': f.get('remediation', ''),
        })
    coverage = []
    for cv in run['coverage']:
        coverage.append({
            'element_id': cv['element_id'],
            'verdict': cv['verdict'],
            'search_log_ids': _to_placeholder(cv.get('search_log_ids', []),
                                              cv['element_id']),
            'linked_material_ids': cv.get('linked_material_ids', []),
            'note': cv.get('note', ''),
        })

    out = BASE / f'data/cases/{case}/case_fixture.json'
    out.write_text(json.dumps({'builder': {'findings': findings,
                                           'coverage': coverage}},
                              ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'fixture → {out}（findings {len(findings)} / coverage {len(coverage)}）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
