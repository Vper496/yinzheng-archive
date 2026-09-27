"""三案例统一案审运行器：python run_audit.py A|B|C

跑完整流水线并把结果落盘 data/cases/{case}/last_run_findings.json（含JSON序列化）。
crime_id 由 data/cases/{case}/ground_truth.json 的 crime_id 字段决定。
分块 map-reduce 由流水线按材料数自动选择（builder.AUTO_CHUNK_THRESHOLD），无需开关。
输出与 API 详情端点对齐：coverage / closure（链闭合度）/ corroboration（正向印证对）。
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, '.')
from app.orchestrator import load_materials, load_rules, review_iter
from app.schemas import PipelineEvent

case = next((a.upper() for a in sys.argv[1:] if not a.startswith('--')), 'A')
gt_path = Path(f'data/cases/{case}/ground_truth.json')
crime_id = json.loads(gt_path.read_text(encoding='utf-8'))['crime_id']

t0 = time.time()
materials = load_materials(f'data/cases/{case}/materials.json')
rules = load_rules('data/standards/element_rules.yaml')
events, outcome = [], None
for item in review_iter(materials, rules, crime_id, case):
    if isinstance(item, PipelineEvent):
        events.append(item)
    else:
        outcome = item
dt = time.time() - t0
findings, coverage, record, logs = (outcome.findings, outcome.coverage,
                                    outcome.record, outcome.search_logs)

out = {
    'findings': [f.model_dump() for f in findings],
    'coverage': coverage,   # 契约侧为 dict 列表（orchestrator 已 remap），非 Pydantic
    'closure': outcome.closure,            # 链闭合度（D30）
    'corroboration': outcome.corroboration,  # 正向印证对（D30）
    'events': [e.model_dump(mode='json') for e in events],
    'search_logs': [log.model_dump(mode='json') for log in logs],
    'audit': record.model_dump(mode='json'),
    'elapsed_s': round(dt),
    'models': record.models,
}
Path(f'data/cases/{case}/last_run_findings.json').write_text(
    json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')

print(f"案例{case}({crime_id}) 完成 {dt:.0f}s | 放行{len(findings)} 拦截{record.intercepted} | 日志{len(logs)}条")
print(f"SHA={record.conclusions_sha256[:16]}")
print(f"链闭合度 {outcome.closure.get('closure_score')}（{outcome.closure.get('closure_level')}）"
      f" | 印证对 {len(outcome.corroboration)} 组")
for i, f in enumerate(findings, 1):
    print(f"{i}. [{f.type}/{f.severity}] {f.statement[:80]}")
