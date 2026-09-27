"""三案例统一案审运行器：python run_audit.py A|B|C [--chunked] [fixture]

跑完整流水线并把结果落盘 data/cases/{case}/last_run_findings.json（含JSON序列化）。
crime_id 由 data/cases/{case}/ground_truth.json 的 crime_id 字段决定。
--chunked：Builder 走分块 map-reduce（大卷宗；耗时=块数×单块+reduce）。
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, '.')
from app.orchestrator import load_materials, load_rules, review

args = [a for a in sys.argv[1:] if not a.startswith('--')]
chunked = '--chunked' in sys.argv
case = args[0].upper() if args else 'A'
gt_path = Path(f'data/cases/{case}/ground_truth.json')
crime_id = json.loads(gt_path.read_text(encoding='utf-8'))['crime_id']

t0 = time.time()
materials = load_materials(f'data/cases/{case}/materials.json')
rules = load_rules('data/standards/element_rules.yaml')
findings, coverage, events, record, logs = review(
    materials, rules, crime_id, case, fixture=None, chunked=chunked)
dt = time.time() - t0

out = {
    'findings': [f.model_dump() for f in findings],
    'coverage': coverage,   # 契约侧为 dict 列表（orchestrator 已 remap），非 Pydantic
    'events': [e.model_dump(mode='json') for e in events],
    'search_logs': [l.model_dump(mode='json') for l in logs],
    'audit': record.model_dump(mode='json'),
    'elapsed_s': round(dt),
    'models': record.models,
}
Path(f'data/cases/{case}/last_run_findings.json').write_text(
    json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')

print(f"案例{case}({crime_id}) 完成 {dt:.0f}s | 放行{len(findings)} 拦截{record.intercepted} | 日志{len(logs)}条")
print(f"SHA={record.conclusions_sha256[:16]}")
for i, f in enumerate(findings, 1):
    print(f"{i}. [{f.type}/{f.severity}] {f.statement[:80]}")
