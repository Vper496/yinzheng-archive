"""One Aliyun workspace compatibility probe. Credentials only from environment."""
from datetime import datetime, timezone
import json,os,sqlite3,sys,time
from pathlib import Path
import requests
ROOT=Path('/opt/yinzheng')
sys.path.insert(0,str(ROOT))
from app.jev.context_router import NOUL_CRITERIA
from app.jev.client import JevClient
from app.diagnostics import exception_details
db = sqlite3.connect('file:/opt/yinzheng/data/runs.sqlite3?mode=ro', uri=True)
row = db.execute('SELECT checkpoint_json,materials_json FROM runs WHERE run_id=?',
                 ('A-b00a7496',)).fetchone()
checkpoint, materials = json.loads(row[0]), json.loads(row[1])
event = json.loads(db.execute('SELECT payload_json FROM run_events WHERE run_id=? AND seq=11',
                             ('A-b00a7496',)).fetchone()[0])
fact = checkpoint['facts'][0]
source_by_id = {m['material_id']: m.get('source_file', '') for m in materials}
focuses = event['payload']['focuses'][:12]
passage = {'id': fact['fact_id'], 'kind': 'fact', 'content': fact,
           'source_files': sorted({source_by_id[c['material_id']] for c in fact['citations']
                                   if source_by_id.get(c['material_id'])})}
representative = {'model': 'typesafe/jev-1.13',
                  'state': {'target': {'id': 'shared_fact_index'},
                            'passage': passage, 'focuses': focuses},
                  'questions': {f'q{i}': {'type': 'noul',
                                          'instructions': f'Does `passage.content` address the specific fact or condition in `focuses[{i}].condition`?',
                                          'criteria': NOUL_CRITERIA}
                                for i in range(len(focuses))}}

workspace=os.environ['ALIYUN_DECISION_WORKSPACE_ID']
secret=os.environ['ALIYUN_DECISION_API_KEY']
url=f'https://{workspace}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone'
representative['model']='decision-model-preview'
representative['questions']['choice_check']={'type':'choice','instructions':'Does passage.content include at least one citation to a source material?', 'criteria':{'yes':'The fact object includes a nonempty citations array with a source material ID.', 'no':'The fact object has no citations or all citations lack a source material ID.'}}
record={'provider':'aliyun','model':representative['model'],'tested_at_utc':datetime.now(timezone.utc).isoformat(),'questions':len(representative['questions']),'question_types':['noul','choice'],'scope':'one reconstructed case A request, not whole-case or accuracy evaluation','attempts':1}
started=time.monotonic()
try:
    response=requests.post(url,json=representative,headers={'Authorization':'Bearer '+secret},timeout=(3,10))
    record['http_status']=response.status_code
    response.raise_for_status()
    payload=response.json()
    usage=payload.get('usage',{})
    record['usage']={k:v for k,v in usage.items() if isinstance(v,(int,float))} if isinstance(usage,dict) else {}
    record['latency_ms']=payload.get('latency_ms')
    payload['_jev_provider']='aliyun'
    answers=JevClient(model=representative['model'],batch_transport=lambda *_args:payload).evaluate_many(representative['state'],representative['questions'])
    record.update(success=True,validated_answers=len(answers),choice_fields_present=all(k in payload['answers']['choice_check'] for k in ['choice','probabilities','confidence']))
except Exception as error:
    record.update(success=False,**exception_details(error,phase='compatibility_probe'))
finally:
    record['elapsed_seconds']=round(time.monotonic()-started,3)
    out=Path('/opt/yinzheng-releases/20261008-aliyun-workspace-probe');out.mkdir(exist_ok=True)
    (out/'probe.json').write_text(json.dumps(record,ensure_ascii=False,indent=2))
    print(json.dumps(record,ensure_ascii=False))
