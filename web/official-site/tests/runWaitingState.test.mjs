import assert from 'node:assert/strict';
import { test } from 'node:test';
import { build } from 'esbuild';
import { createRequire } from 'node:module';
import { candidateProgress } from '../src/lib/runManagement.ts';

const event = (status, index, total) => ({ stage: 'auditor', event_type: 'review_progress', payload: { task: 'candidate', status, candidate_index: index, candidates: total } });
test('候选开始不计为完成，结束后才推进；后续阶段不沿用候选进度', () => {
  assert.deepEqual(candidateProgress([event('started', 3, 8)], 'auditor'), { completed: 2, total: 8 });
  assert.deepEqual(candidateProgress([event('processed', 3, 8)], 'scoped_review'), { completed: 3, total: 8 });
  assert.equal(candidateProgress([event('processed', 8, 8)], 'coverage_review'), null);
  assert.equal(candidateProgress([{ message: '已完成100%' }], 'auditor'), null);
  for (const [index, total] of [[0, 8], [9, 8], [1, 0], [1.5, 8], ['3', 8]]) assert.equal(candidateProgress([event('processed', index, total)], 'auditor'), null);
});

test('实际等待组件区分排队、取消和真实进度，不伪造全案百分比', async () => {
  const result = await build({ stdin: { contents: `
    import assert from 'node:assert/strict';
    import { renderToStaticMarkup } from 'react-dom/server';
    import { RunWaitingState } from './src/components/workbench/RunWaitingState';
    const props = { mock: false, stage: '语义复核', seconds: 125, quietSeconds: 70, message: '收到新消息', queuePosition: 2, progress: { completed: 3, total: 8 } };
    const render = status => renderToStaticMarkup(<RunWaitingState {...props} status={status} />);
    const active = render('running');
    assert.ok(active.includes('真实大模型审查中'));
    assert.ok(active.includes('2 分 05 秒'));
    assert.ok(active.includes('aria-valuenow="3"'));
    assert.ok(active.includes('不代表整案完成'));
    assert.ok(active.includes('暂不能确认模型响应进展'));
    for (const status of ['queued', 'cancelling']) assert.ok(!render(status).includes('aria-valuenow'));
    assert.ok(render('queued').includes('队列第 2 位'));
    assert.ok(render('cancelling').includes('不会继续后续阶段'));
    const unknown = renderToStaticMarkup(<RunWaitingState {...props} status="running" progress={null} />);
    assert.ok(!unknown.includes('aria-valuenow'));
  `, resolveDir: process.cwd(), loader: 'tsx' }, bundle: true, write: false, platform: 'node', format: 'cjs', jsx: 'automatic', logLevel: 'silent' });
  new Function('require', result.outputFiles[0].text)(createRequire(import.meta.url));
});
