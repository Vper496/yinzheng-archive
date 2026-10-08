"""Fixed paired API comparison; credentials only from process environment."""
import json
import os
import sqlite3
import statistics
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, '/opt/yinzheng')
from app import config
from app.diagnostics import exception_details
from app.jev.client import JevClient
from app.jev.context_router import NOUL_CRITERIA
from app.jev.gates import CRITERIA_CITATION, CRITERIA_SEVERITY, CRITERIA_ESCALATE

OUT = Path('/opt/yinzheng-releases/20261008-decision-comparison')
OUT.mkdir(exist_ok=True)

def bucket(p):
    return 'exclude' if p <= .12 else 'keep' if p >= .65 else 'uncertain'

batches = []
cases = []
for i in range(6):
    name = f'证人{i+1}'
    for kind, text, expected in [
        ('support', f'{name}确认收到100元转账。', 'keep'),
        ('deny', f'{name}否认收到任何转账。', 'keep'),
        ('unrelated', f'{name}在医院治疗感冒。', 'exclude'),
        ('other', f'另一名证人{20+i}在公园散步。', 'exclude'),
    ]:
        cases.append(dict(id=kind+str(i), passage=text, condition=f'{name}是否收到转账', expected=expected))
for start in (0, 12):
    part = cases[start:start+12]
    batches.append(dict(id=f'noul-{start}', state={'cases': [{k:v for k,v in c.items() if k!='expected'} for c in part]},
        questions={c['id']: {'type':'noul', 'instructions':f'For cases entry id={c["id"]}, does passage directly address condition? Denial is relevant.', 'criteria':NOUL_CRITERIA} for c in part},
        expected={c['id']:c['expected'] for c in part}))

cases = []
for i in range(4):
    a = 100+i*100
    for kind, text, expected in [
        ('ok', f'原文：转账{a}元。引文：转账{a}元。结论：转账{a}元。原文位置已定位。', 'supports'),
        ('bad', f'原文：转账{a}元。引文：转账{a+50}元。结论：转账{a+50}元。', 'unsupported'),
        ('irrelevant', f'原文：证人在医院治感冒。引文：证人在医院治感冒。结论：证人收到转账{a}元。原文位置已定位。', 'irrelevant'),
    ]:
        cases.append(dict(id=kind+str(i), context=text, expected=expected, criteria=CRITERIA_CITATION))
for i in range(3):
    for kind, text, expected, criteria in [
        ('low', '文书漏填日期，补日期即可，不影响定性移送，无须实质补证。', 'low', CRITERIA_SEVERITY),
        ('medium', '物证来源链断裂，需补充侦查，影响证明力，未认定影响定性移送。', 'medium', CRITERIA_SEVERITY),
        ('escalate', '当前判断置信度0.3，升级阈值0.6。', 'escalate', CRITERIA_ESCALATE),
        ('maintain', '当前判断置信度0.95，升级阈值0.6，且与上下文无矛盾。', 'maintain', CRITERIA_ESCALATE),
    ]:
        cases.append(dict(id=kind+str(i), context=text, expected=expected, criteria=criteria))
for start in (0, 12):
    part = cases[start:start+12]
    batches.append(dict(id=f'choice-{start}', state={'cases':[{'id':c['id'],'context':c['context']} for c in part]},
        questions={c['id']:{'type':'choice','instructions':f'Classify only cases entry id={c["id"]} using criteria.','criteria':c['criteria']} for c in part},
        expected={c['id']:c['expected'] for c in part}))

db = sqlite3.connect('file:/opt/yinzheng/data/runs.sqlite3?mode=ro', uri=True)
facts = json.loads(db.execute('SELECT checkpoint_json FROM runs WHERE run_id=?', ('A-b00a7496',)).fetchone()[0])['facts']
focuses = json.loads(db.execute('SELECT payload_json FROM run_events WHERE run_id=? AND seq=11', ('A-b00a7496',)).fetchone()[0])['payload']['focuses'][:12]
for index in (0,1,8,16):
    batches.append(dict(id=f'historical-{index}', state={'target':{'id':'shared_fact_index'},'passage':{'id':facts[index]['fact_id'],'kind':'fact','content':facts[index]},'focuses':focuses},
        questions={f'q{i}':{'type':'noul','instructions':f'Does passage.content address the specific fact or condition in focuses[{i}].condition?','criteria':NOUL_CRITERIA} for i in range(12)}, expected={}))

plan = dict(batches=batches, timeout_connect_read_s=[4,4], retries=0,
    switch_thresholds=dict(paired_min=72, agreement_min=.9, explicit_correct_min=44, correct_deficit_max=1, false_excludes_max=0, confident_errors_no_worse_than_jev=True, aliyun_valid_requests=8),
    scope='48 synthetic explicit-text checks,48 historical unlabelled routing questions; not legal ground truth or calibration validation')
(OUT/'plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=2))
providers = {
    'jev': ('https://openrouter.ai/api/alpha/decisions','typesafe/jev-1.13',os.environ['OPENROUTER_API_KEY']),
    'aliyun': (f"https://{os.environ['ALIYUN_DECISION_WORKSPACE_ID']}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone",'decision-model-preview',os.environ['ALIYUN_DECISION_API_KEY']),
}
report = {'calls':[]}
for index, batch in enumerate(batches):
    for provider in (['jev','aliyun'] if index%2==0 else ['aliyun','jev']):
        url, model, key = providers[provider]
        start = time.monotonic()
        call = dict(batch=batch['id'], provider=provider)
        try:
            response = requests.post(url, json={'model':model,'state':batch['state'],'questions':batch['questions']}, headers={'Authorization':'Bearer '+key}, timeout=(4,4))
            call['http_status'] = response.status_code
            response.raise_for_status()
            payload = response.json()
            typed = JevClient(model=model, batch_transport=lambda *_:payload).evaluate_many(batch['state'],batch['questions'])
            call.update(success=True, answers={qid:({'decision':bucket(a.noul),'probability':a.noul} if hasattr(a,'noul') else {'decision':a.choice,'confidence':a.confidence,'probabilities':a.raw.get('probabilities')}) for qid,a in typed.items()})
        except Exception as error:
            call.update(success=False, **exception_details(error, phase='paired_probe'))
        call['elapsed_s'] = round(time.monotonic()-start,3)
        report['calls'].append(call)
        (OUT/'results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(json.dumps({k:v for k,v in call.items() if k!='answers'}), flush=True)
        time.sleep(.2)

summary = {}
for provider in providers:
    calls = [c for c in report['calls'] if c['provider']==provider]
    good = [c for c in calls if c['success']]
    correct = false_excludes = confident_errors = 0
    wrong = []
    for batch in batches:
        call = next(c for c in calls if c['batch']==batch['id'])
        for qid, expected in batch['expected'].items():
            answer = call.get('answers',{}).get(qid,{})
            if answer.get('decision')==expected:
                correct += 1
            else:
                wrong.append(dict(batch=batch['id'],id=qid,expected=expected,answer=answer))
                false_excludes += int(expected=='keep' and answer.get('decision')=='exclude')
                confident_errors += int(answer.get('confidence',0)>=.6 or ('probability' in answer and answer.get('decision') in ['keep','exclude']))
    summary[provider] = dict(valid_requests=len(good),explicit_correct=correct,explicit_total=48,wrong=wrong,false_excludes=false_excludes,confident_errors=confident_errors,median_elapsed_s=statistics.median(c['elapsed_s'] for c in good) if good else None,within_2s_valid=sum(c['elapsed_s']<2 for c in good))
paired = agreed = 0
differences = []
for batch in batches:
    calls = {c['provider']:c for c in report['calls'] if c['batch']==batch['id']}
    if not all(c['success'] for c in calls.values()):
        continue
    for qid in batch['questions']:
        a = calls['jev']['answers'][qid]
        z = calls['aliyun']['answers'][qid]
        paired += 1
        if a['decision']==z['decision']:
            agreed += 1
        else:
            differences.append(dict(batch=batch['id'],id=qid,jev=a,aliyun=z))
a = summary['aliyun']
j = summary['jev']
checks = dict(enough_pairs=paired>=72,agreement=paired>0 and agreed/paired>=.9,explicit_floor=a['explicit_correct']>=44,relative_explicit=a['explicit_correct']>=j['explicit_correct']-1,no_false_excludes=a['false_excludes']==0,confident_errors=a['confident_errors']<=j['confident_errors'],all_requests_valid=a['valid_requests']==8)
report.update(summary=summary,paired_questions=paired,agreed=agreed,agreement_rate=agreed/paired if paired else None,differences=differences,switch_checks=checks,eligible_to_switch=all(checks.values()))
(OUT/'results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps({k:v for k,v in report.items() if k not in ['calls','differences']},ensure_ascii=False))
