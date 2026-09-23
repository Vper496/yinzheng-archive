"""案例A真实案审运行器：跑完整流水线并把结果落盘（含JSON序列化）。"""
import json
import sys
import time

sys.path.insert(0, '.')
from pathlib import Path

from app.orchestrator import load_materials, load_rules, review

t0 = time.time()
materials = load_materials('data/cases/A/materials.json')
rules = load_rules('data/standards/element_rules.yaml')
findings, coverage, events, record, logs = review(materials, rules, 'crime224', 'A', fixture=None)
dt = time.time() - t0

out = {
    'findings': [f.model_dump() for f in findings],
    'coverage': coverage,  # 已是 dict 列表
    'events': [e.model_dump(mode='json') for e in events],
    'search_logs': [log.model_dump(mode='json') for log in logs],
    'audit': record.model_dump(mode='json'),
    'elapsed_s': round(dt),
    'models': record.models,
}
Path('data/cases/A/last_run_findings.json').write_text(
    json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')

print(f"完成 {dt:.0f}s | 放行{len(findings)} 拦截{record.intercepted} | 日志{len(logs)}条")
print(f"SHA={record.conclusions_sha256[:16]}")
for i, f in enumerate(findings, 1):
    print(f"{i}. [{f.type}/{f.severity}] {f.statement[:80]}")
