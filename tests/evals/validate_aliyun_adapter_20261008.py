"""Real adapter checks: old comparison plus unseen relevance, denial and correction."""
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
import requests
sys.path.insert(0, '/opt/yinzheng')
from app.diagnostics import exception_details
from app.jev.client import JevClient
from app.jev.context_router import NOUL_CRITERIA

stage = Path('/opt/yinzheng-releases/20261008-aliyun-adapter')
spec = importlib.util.spec_from_file_location('adapter', stage/'candidate/app/jev/provider.py')
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)
old = Path('/opt/yinzheng-releases/20261008-decision-comparison')
plan = json.loads((old/'plan.json').read_text())
old_results = json.loads((old/'results.json').read_text())
batches = plan['batches']
heldout = [
    ('张某确认收到李某转账1000元，并称该款用于支付货款而非赠与。', ['张某是否收到李某转账','张某收款金额','张某收款用途','张某身份证号码','李某交通事故经过','王某房屋产权'], ['keep']*3+['exclude']*3),
    ('张某明确否认收到李某任何转账，并称自己没有购买涉案手机。', ['张某是否收到李某转账','张某是否购买涉案手机','张某对收款的否认','张某学历','李某转账具体金额','王某住院日期'], ['keep']*3+['exclude']*3),
    ('更正：前笔1000元转账的收款人是王某，不是张某；前份记录写错了收款人。', ['前笔转账收款人','张某是否为前笔转账收款人','前份记录是否被更正','张某出生日期','王某是否拥有房产','该款后续用途'], ['keep']*3+['exclude']*3),
    ('该银行流水由银行营业网点调取，银行工作人员加盖业务章确认，流水记载李某转给王某1000元。', ['流水调取来源','流水是否盖章确认','李某转给王某的金额','王某驾驶证号码','李某医院治疗过程','张某报案日期'], ['keep']*3+['exclude']*3),
]
for index, (text, conditions, labels) in enumerate(heldout):
    batches.append(dict(id=f'heldout-{index}', state={'passage':{'content':text},'focuses':[{'condition':c} for c in conditions]}, questions={f'q{i}':{'type':'noul','instructions':f'Does passage.content address the specific fact or condition in focuses[{i}].condition?','criteria':NOUL_CRITERIA} for i in range(6)}, expected={f'q{i}':v for i,v in enumerate(labels)}))
(stage/'validation-plan.json').write_text(json.dumps({'batches':batches,'scope':'initial samples used during development;24 heldout explicit text checks; no legal accuracy certification','request_timeout_s':2,'thresholds_unchanged':[.12,.65]},ensure_ascii=False,indent=2))
report = {'calls':[]}
route = adapter.route_settings()
for batch in batches:
    record = {'batch':batch['id'],'expected':batch['expected']}
    body = {'model':route['model'],'state':batch['state'],'questions':batch['questions']}
    started = time.monotonic()
    try:
        groups = [{qid:q} for qid,q in body['questions'].items()] if any(q['type']=='noul' for q in body['questions'].values()) else [body['questions']]
        payload = {'answers':{}}
        record['http_attempts'] = 0
        for questions in groups:
            prepared, adapted = adapter.prepare_request({**body,'questions':questions},'aliyun')
            response = requests.post(route['url'], json=prepared, headers={'Authorization':'Bearer '+os.environ[route['key_env']]}, timeout=(1,1))
            record['http_attempts'] += 1
            record['http_status'] = response.status_code
            response.raise_for_status()
            part = adapter.restore_answers(response.json(),adapted)
            payload['answers'].update(part['answers'])
        typed = JevClient(model=route['model'],batch_transport=lambda *_:payload).evaluate_many(body['state'],body['questions'])
        record.update(success=True,answers={qid:({'decision':'exclude' if a.noul<=.12 else 'keep' if a.noul>=.65 else 'uncertain','probability':a.noul,'confidence':a.raw['decision_confidence']} if hasattr(a,'noul') else {'decision':a.choice,'confidence':a.confidence}) for qid,a in typed.items()})
    except Exception as error:
        record.update(success=False,**exception_details(error,phase='adapter_probe'))
    record['elapsed_s'] = round(time.monotonic()-started,3)
    report['calls'].append(record)
    (stage/'validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in record.items() if k not in ('answers','expected')},ensure_ascii=False),flush=True)
    time.sleep(.2)

summary = {'valid_requests':sum(c['success'] for c in report['calls']),'total_requests':len(report['calls']), 'explicit_correct':0,'heldout_correct':0,'wrong':[],'false_excludes':0,'old_paired':0,'old_agreed':0,'low_confidence_answers':0}
for call in report['calls']:
    for qid, expected in call['expected'].items():
        answer = call.get('answers',{}).get(qid,{})
        if answer.get('decision')==expected:
            summary['heldout_correct' if call['batch'].startswith('heldout') else 'explicit_correct'] += 1
        else:
            summary['wrong'].append(dict(batch=call['batch'],qid=qid,expected=expected,answer=answer))
        summary['false_excludes'] += int(expected=='keep' and answer.get('decision')=='exclude')
    summary['low_confidence_answers'] += sum(a.get('confidence',1)<.6 for a in call.get('answers',{}).values())
    previous = next((c for c in old_results['calls'] if c['provider']=='jev' and c['batch']==call['batch']),None)
    if previous and previous['success'] and call['success']:
        for qid,answer in call['answers'].items():
            summary['old_paired'] += 1
            summary['old_agreed'] += int(answer['decision']==previous['answers'][qid]['decision'])
report['summary'] = summary
(stage/'validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps(summary,ensure_ascii=False))
