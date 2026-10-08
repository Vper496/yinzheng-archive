"""Adaptive follow-up: put exact target condition in each Noul question."""
import json
import os
import sys
import time
from pathlib import Path
import requests
sys.path.insert(0, '/opt/yinzheng')
from app import config
from app.jev.client import JevClient
from app.diagnostics import exception_details
out = Path('/opt/yinzheng-releases/20261008-decision-comparison')
plan = json.loads((out/'plan.json').read_text())
providers = {
    'jev': ('https://openrouter.ai/api/alpha/decisions','typesafe/jev-1.13',os.environ['OPENROUTER_API_KEY']),
    'aliyun': (f"https://{os.environ['ALIYUN_DECISION_WORKSPACE_ID']}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone",'decision-model-preview',os.environ['ALIYUN_DECISION_API_KEY']),
}
report = {'scope':'adaptive wording experiment after initial comparison; not confirmation of original thresholds', 'calls':[]}
for batch in [b for b in plan['batches'] if b['id'].startswith(('noul-', 'historical-'))]:
    for index, (qid, question) in enumerate(batch['questions'].items()):
        if batch['id'].startswith('noul-'):
            case = next(c for c in batch['state']['cases'] if c['id']==qid)
            question['instructions'] = 'Does this passage: '+json.dumps(case['passage'],ensure_ascii=False)+' directly address this condition: '+json.dumps(case['condition'],ensure_ascii=False)+'? Denial is relevant.'
        else:
            question['instructions'] = 'Does passage.content directly address this specific condition: '+json.dumps(batch['state']['focuses'][index]['condition'],ensure_ascii=False)+'? Denial, correction, exception or explanation are relevant.'
    for provider in providers:
        url, model, key = providers[provider]
        record = dict(batch=batch['id'],provider=provider,expected=batch['expected'])
        start = time.monotonic()
        try:
            response = requests.post(url,json={'model':model,'state':batch['state'],'questions':batch['questions']},headers={'Authorization':'Bearer '+key},timeout=(4,4))
            record['http_status'] = response.status_code
            response.raise_for_status()
            payload = response.json()
            answers = JevClient(model=model,batch_transport=lambda *_:payload).evaluate_many(batch['state'],batch['questions'])
            record.update(success=True,answers={qid:dict(probability=a.noul,decision='exclude' if a.noul<=.12 else 'keep' if a.noul>=.65 else 'uncertain') for qid,a in answers.items()})
        except Exception as error:
            record.update(success=False,**exception_details(error,phase='inline_probe'))
        record['elapsed_s'] = round(time.monotonic()-start,3)
        report['calls'].append(record)
        (out/'inline-results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(json.dumps(record,ensure_ascii=False),flush=True)
        time.sleep(.2)
