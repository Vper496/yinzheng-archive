"""Check observer construction cannot interrupt a live, exclusively owned run."""
import json
from pathlib import Path
import sqlite3
import sys
import urllib.request

rid = sys.argv[1]
sys.path.insert(0, '/opt/yinzheng')
db_path = Path('/opt/yinzheng/data/runs.sqlite3')

def read():
    with sqlite3.connect('file:' + str(db_path) + '?mode=ro', uri=True) as db:
        return db.execute('SELECT status, error FROM runs WHERE run_id=?', (rid,)).fetchone()

before = read()
assert before and before[0] == 'running'
from app.api.runstore import RunStore

observer = RunStore(db_path)
after_import = read()
assert after_import == before
blocked = False
try:
    observer.start_execution()
except RuntimeError:
    blocked = True
assert blocked, 'second worker unexpectedly acquired live execution database'
after_lock = read()
assert after_lock == before
with urllib.request.urlopen('http://127.0.0.1:8001/api/v1/runs/' + rid, timeout=10) as response:
    live = json.load(response)
assert live['status'] == 'running'
report = {'run_id': rid, 'construction_does_not_interrupt': True, 'second_executor_blocked': True, 'database_status': after_lock[0], 'api_status': live['status']}
Path('/opt/yinzheng-releases/20261008-eight-issues/observer-smoke.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report))
