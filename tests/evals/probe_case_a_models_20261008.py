"""Two case A task probes after the one whole-case run stopped at extraction."""
from datetime import datetime, timezone
from pathlib import Path
import json,sqlite3,sys,time
sys.path.insert(0,'/opt/yinzheng')
from app import config
from app.diagnostics import exception_details
from app.jev.context_router import NOUL_CRITERIA
from app.jev.client import JevClient
from app.agents import llm
from app.agents.scoped_review import SOURCE_SYSTEM, _inventory, _source_check
from app.config import AUDITOR_MAX_TOKENS,MODEL_ROUTES
stage=Path('/opt/yinzheng-releases/20261008-model-diagnostics')
report={'scope':'two isolated real case A tasks, not a second whole-case run','started_at_utc':datetime.now(timezone.utc).isoformat(),'calls':[]}
def save():
    (stage/'supplemental-probes.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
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

record={'provider':'openrouter','model':representative['model'],'timeout_s':2,'questions':len(representative['questions']),'uses_production_scheduler':True}
observed=[]
started=time.monotonic()
try:
    answers=JevClient(observer=observed.append).evaluate_many(representative['state'],representative['questions'])
    record.update(success=True,validated_answers=len(answers))
except Exception as error:
    record.update(success=False,**exception_details(error),transport_observation=getattr(error,'transport_observation',{}))
record.update(elapsed_seconds=round(time.monotonic()-started,3),attempts=observed)
report['calls'].append(record);save();print(json.dumps(record,ensure_ascii=False),flush=True)
row=db.execute('SELECT materials_json,result_json FROM runs WHERE run_id=?',('A-b00a7496',)).fetchone()
materials,result=json.loads(row[0]),json.loads(row[1])
finding=next(item for item in result['pending_review'] if item['candidate_id']=='q1')['original_finding']
user=json.dumps({'candidate':{'id':'q1','type':finding['type'],'statement':finding['statement']},'document_inventory':_inventory(materials),'selected_excerpts':materials},ensure_ascii=False)
record={'provider':MODEL_ROUTES['auditor'].provider,'model':MODEL_ROUTES['auditor'].model,'material_count':len(materials),'reasoning_effort':MODEL_ROUTES['auditor'].reasoning_effort,'max_tokens':AUDITOR_MAX_TOKENS}
observed=[];started=time.monotonic()
try:
    with llm.model_call_observer(observed.append):
        reply=llm.chat('auditor',SOURCE_SYSTEM,user,max_tokens=AUDITOR_MAX_TOKENS,max_attempts=1,deadline_seconds=120,max_input_chars=80000,max_output_chars=100000)
    record.update(success=True,usage=reply.usage)
    try:
        checked=_source_check(reply.content,{item['material_id']:item['text'] for item in materials})
        record.update(source_check_valid=True,validated_facts=len(checked['facts']))
    except Exception as error:
        record.update(source_check_valid=False,validation_error=exception_details(error,phase='source_check'))
except Exception as error:
    record.update(success=False,**exception_details(error,phase='source_check'))
record.update(elapsed_seconds=round(time.monotonic()-started,3),attempts=observed)
report['calls'].append(record);report['finished_at_utc']=datetime.now(timezone.utc).isoformat();save();print(json.dumps(record,ensure_ascii=False),flush=True)
