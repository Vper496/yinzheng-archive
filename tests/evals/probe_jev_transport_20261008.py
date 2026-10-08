"""Six fixed direct HTTP probes; no pipeline, retries, or production configuration changes."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import time

ROOT = Path('/opt/yinzheng')
sys.path.insert(0, str(ROOT))
from app import config  # Load private environment without printing credentials.
from app.jev.context_router import NOUL_CRITERIA
from app.jev.transport import perform_http

out = Path('/opt/yinzheng-releases/20261008-jev-diagnostic')
out.mkdir(exist_ok=True)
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
minimal = {'model': 'typesafe/jev-1.13', 'state': 'The invoice amount is 100 yuan.',
           'questions': {'q0': {'type': 'noul', 'instructions': 'Is the invoice amount 100 yuan?'}}}
plan = [('minimal', 8.0), ('representative', 2.0), ('representative', 8.0)] * 2
report = {'started_at_utc': datetime.now(timezone.utc).isoformat(),
          'plan': plan, 'production_changed': False, 'calls': [],
          'scope': 'direct perform_http without local scheduler; same reconstructed first shared-index request, fixed six attempts, no retry'}
for index, (kind, timeout) in enumerate(plan):
    body = minimal if kind == 'minimal' else representative
    started = time.monotonic()
    record = {'index': index, 'kind': kind, 'timeout_s': timeout,
              'request_sha256': hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(),
              'request_bytes': len(json.dumps(body, ensure_ascii=False).encode())}
    try:
        result = perform_http(body, timeout)
        answers = result.payload.get('answers', {})
        valid = set(answers) == set(body['questions']) and all(
            isinstance(v.get('noul'), (float, int)) and 0 <= v['noul'] <= 1
            for v in answers.values())
        record.update(success=valid, http_status=result.status_code,
                      answers=len(answers), usage=result.usage)
    except Exception as error:
        record.update(success=False, error_type=type(error).__name__,
                      http_status=getattr(error, '_jev_http_status', None))
    record['elapsed_s'] = round(time.monotonic() - started, 3)
    report['calls'].append(record)
    (out / 'probe.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(record), flush=True)
    if index + 1 < len(plan):
        time.sleep(1)
report['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
(out / 'probe.json').write_text(json.dumps(report, indent=2))
