import json,sqlite3,subprocess
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
stage=Path('/opt/yinzheng-releases/20261008-model-diagnostics')
run=json.loads((stage/'run.json').read_text());rid=run['run_id']
db=sqlite3.connect('file:/opt/yinzheng/data/runs.sqlite3?mode=ro',uri=True);db.row_factory=sqlite3.Row
row=dict(db.execute('SELECT * FROM runs WHERE run_id=?',(rid,)).fetchone())
events=[json.loads(r[0]) for r in db.execute('SELECT payload_json FROM run_events WHERE run_id=? ORDER BY seq',(rid,))]
logs=subprocess.run(['journalctl','-u','yinzheng-api.service','--since','@'+str(int(datetime.fromisoformat(run['started_at_utc']).timestamp())),'--no-pager','-o','cat'],capture_output=True,text=True,check=True).stdout
observations=[]
for line in logs.splitlines():
    if '[model_diagnostic] ' in line:
        try:observations.append(json.loads(line.split('[model_diagnostic] ',1)[1]))
        except ValueError:pass
by_model={}
for item in observations:
    name=item.get('model') or item.get('role') or 'unknown'
    value=by_model.setdefault(name,{'http_attempts':0,'successful':0,'failed':0,'failure_reasons':{},'last':None})
    # Transport summary is separate from actual HTTP attempt observations.
    is_attempt='attempt' in item
    if is_attempt:
        value['http_attempts']+=1
        success=item.get('success',item.get('status')=='completed')
        value['successful' if success else 'failed']+=1
    if item.get('exception_type') or item.get('error_kind'):
        reason=item.get('error_reason') or item.get('error_kind')
        value['failure_reasons'][reason]=value['failure_reasons'].get(reason,0)+1
    value['last']={k:item.get(k) for k in ('exception_type','error_reason','failure_phase','http_status','finish_reason','elapsed_s','elapsed_seconds','attempts','queue_wait_s','http_elapsed_s','usage','task') if k in item}
checkpoint=json.loads(row.get('checkpoint_json') or '{}')
result=json.loads(row.get('result_json') or '{}')
summary={'run_id':rid,'status':row['status'],'checked_at_utc':datetime.now(timezone.utc).isoformat(),'elapsed_seconds':round((datetime.now(timezone.utc)-datetime.fromisoformat(run['started_at_utc'])).total_seconds()),'event_count':len(events),'last_events':[{k:e.get(k) for k in ('stage','event_type','message','payload')} for e in events[-3:]],'models':by_model,'stage_statuses':result.get('stage_statuses'),'completion_status':result.get('completion_status')}
(stage/'current-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2));(stage/'model-diagnostics.json').write_text(json.dumps(observations,ensure_ascii=False,indent=2))
if row['status'] not in ('running','queued'):
    (stage/'final-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    (stage/'run-events.json').write_text(json.dumps(events,ensure_ascii=False,indent=2))
print(json.dumps(summary,ensure_ascii=False))
