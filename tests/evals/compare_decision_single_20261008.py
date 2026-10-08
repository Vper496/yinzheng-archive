"""Follow-up diagnostic: single-item Noul with/without criteria and equivalent Choice."""
import json
import os
import sys
import time
from pathlib import Path
import requests
sys.path.insert(0, '/opt/yinzheng')
from app import config
from app.jev.client import JevClient
from app.jev.context_router import NOUL_CRITERIA
from app.diagnostics import exception_details

out = Path('/opt/yinzheng-releases/20261008-decision-comparison')
providers = {
    'jev': ('https://openrouter.ai/api/alpha/decisions', 'typesafe/jev-1.13', os.environ['OPENROUTER_API_KEY']),
    'aliyun': (f"https://{os.environ['ALIYUN_DECISION_WORKSPACE_ID']}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone", 'decision-model-preview', os.environ['ALIYUN_DECISION_API_KEY']),
}
report = {'scope':'post-comparison diagnosis, not replacement of initial preregistered comparison', 'calls':[]}
for kind, passage, expected in [('support','证人确认收到100元转账。','yes'),('denial','证人否认收到任何转账。','yes'),('unrelated','证人在医院治疗感冒。','no')]:
    for variant in ['noul_criteria','noul_plain','choice']:
        state = {'passage':passage,'condition':'证人是否收到转账'}
        question = {'type':'noul','instructions':'Does passage address condition? Denial also addresses the condition. Do not determine whether the transfer actually happened.'}
        if variant=='noul_criteria':
            question['criteria'] = NOUL_CRITERIA
        elif variant=='choice':
            question['type'] = 'choice'
            question['criteria'] = {'yes':NOUL_CRITERIA['true'],'no':NOUL_CRITERIA['false']}
        for provider in providers:
            url, model, key = providers[provider]
            record = dict(kind=kind,variant=variant,provider=provider,expected=expected)
            started = time.monotonic()
            try:
                response = requests.post(url,headers={'Authorization':'Bearer '+key},json={'model':model,'state':state,'questions':{'q':question}},timeout=(4,4))
                record['http_status'] = response.status_code
                response.raise_for_status()
                payload = response.json()
                JevClient(model=model,batch_transport=lambda *_:payload).evaluate_many(state,{'q':question})
                record.update(success=True,answer=payload['answers']['q'])
            except Exception as error:
                record.update(success=False,**exception_details(error,phase='single_probe'))
            record['elapsed_s'] = round(time.monotonic()-started,3)
            report['calls'].append(record)
            (out/'single-results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
            print(json.dumps(record,ensure_ascii=False),flush=True)
            time.sleep(.2)
