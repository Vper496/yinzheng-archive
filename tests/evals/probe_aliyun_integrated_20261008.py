"""Bounded live smoke of actual client, scheduler, adapter and router."""
import json
import os
import runpy
import sys
from pathlib import Path

root = Path(os.environ.get('DECISION_PROBE_ROOT', '/opt/yinzheng'))
stage = Path('/opt/yinzheng-releases/20261008-aliyun-adapter')
# Load old credential configuration without copying it into the isolated candidate.
runpy.run_path('/opt/yinzheng/app/config.py')
sys.path.insert(0,str(root))
from app.jev.client import JevClient
from app.jev.context_router import ContextRouter, NOUL_CRITERIA, RoutingPolicy
from app.config import export_disclosure

observed = []
client = JevClient(observer=observed.append)
router = ContextRouter(client=client,policy=RoutingPolicy(workers=2,full_context_max_items=0))
checks = []
for index,(passage,condition,expected) in enumerate([
    ('张某明确否认收到李某任何转账。','张某是否收到李某转账','related'),
    ('王某因感冒去医院就诊，本病历未记载其他事项。','李某转给张某的金额','unrelated'),
]):
    state = {'passage':{'id':f'f{index}','content':passage},'focuses':[{'condition':condition}]}
    questions = {'q0':{'type':'noul','instructions':'Does passage.content address focuses[0].condition?','criteria':NOUL_CRITERIA}}
    answer = router._evaluate(state,questions,'focus')
    checks.append({'kind':'denial' if index==0 else 'unrelated','expected':expected,'actual':answer['choice'],'engine':answer['engine'],'reason':answer['reason'],'probabilities':answer['probabilities']})
    again = router._evaluate(state,questions,'focus')
    assert again['choice']==answer['choice'] and again['calls']==0
report = {'root':'production' if root==Path('/opt/yinzheng') else 'candidate','provider':client.provider,'model':client.model,'checks':checks,'observations':observed,'disclosure':export_disclosure()['decision_model'],'no_openrouter_http':all(o['provider']=='aliyun' for o in observed),'passed':all(c['actual']==c['expected'] for c in checks)}
name = 'production-smoke.json' if root==Path('/opt/yinzheng') else 'candidate-smoke.json'
(stage/name).write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps(report,ensure_ascii=False))
