"""One real case plus independent Mock and queued cancellation over production HTTP."""
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import sqlite3
import time
import urllib.request

BASE = os.environ.get('REVIEW_VERIFY_URL', 'http://127.0.0.1:8001/api/v1')
OUT = Path(os.environ.get('REVIEW_VERIFY_OUT', '/opt/yinzheng-releases/20261008-eight-issues'))
OUT.mkdir(exist_ok=True, parents=True)
headers = {'Content-Type': 'application/json'}
if os.environ.get('YINZHENG_API_TOKEN'):
    headers['Authorization'] = 'Bearer ' + os.environ['YINZHENG_API_TOKEN']

def api(path, body=None):
    request = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)

started = time.monotonic()
report = {'started_at_utc': datetime.now(timezone.utc).isoformat(), 'scope': 'one whole real case A; concurrent Mock and queued cancellation'}

def save():
    (OUT / 'live-verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))

real = api('/cases/A/runs', {'mock': False})
report['real_run'] = real
save()
print(json.dumps({'real_started': real}), flush=True)
mock_started = time.monotonic()
mock = api('/cases/A/runs', {'mock': True})
report['mock_run'] = mock
queued = api('/cases/A/runs', {'mock': False})
report['queued_run'] = queued
report['queued_before_cancel'] = api('/runs/' + queued['run_id'])
report['queued_cancel'] = api('/runs/' + queued['run_id'] + '/cancel', {})
report['queued_after_cancel'] = api('/runs/' + queued['run_id'])
assert report['queued_after_cancel']['status'] == 'cancelled'
report['run_list'] = api('/runs?case_id=A')
save()
last_seq = 0
mock_done = False
while True:
    result = api('/runs/' + real['run_id'])
    if not mock_done:
        mock_result = api('/runs/' + mock['run_id'])
        if mock_result['status'] not in ('running', 'queued', 'cancelling'):
            mock_done = True
            report['mock_result'] = mock_result
            report['mock_elapsed_s'] = round(time.monotonic() - mock_started, 3)
            report['real_status_when_mock_finished'] = result['status']
            print(json.dumps({'mock_finished': mock_result['status'], 'elapsed_s': report['mock_elapsed_s'], 'real_still': result['status']}), flush=True)
    with sqlite3.connect('file:/opt/yinzheng/data/runs.sqlite3?mode=ro', uri=True) as db:
        events = [json.loads(row[0]) for row in db.execute('SELECT payload_json FROM run_events WHERE run_id=? ORDER BY seq', (real['run_id'],))]
    if events and events[-1].get('seq') != last_seq:
        last_seq = events[-1].get('seq')
        print(json.dumps({'elapsed_s': round(time.monotonic() - started), 'last_events': [{k: e.get(k) for k in ('seq', 'stage', 'event_type', 'message')} for e in events[-2:]]}, ensure_ascii=True), flush=True)
    report['current_real'] = result
    report['checked_at_utc'] = datetime.now(timezone.utc).isoformat()
    report['elapsed_s'] = round(time.monotonic() - started, 3)
    save()
    if result['status'] not in ('running', 'queued', 'cancelling'):
        report['real_events'] = events
        save()
        print(json.dumps({'real_terminal': result['status'], 'completion_status': result.get('completion_status'), 'elapsed_s': report['elapsed_s']}, ensure_ascii=True), flush=True)
        break
    time.sleep(15)
