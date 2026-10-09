import assert from "node:assert/strict";
import { test } from "node:test";
import { rememberRun, rememberedRun } from "../src/lib/runCache.ts";
import { applyRunManagementEvent, latestProgressMessage, latestRunStage, isActiveRun, retrievalWarnings } from "../src/lib/runManagement.ts";
import { cancelRun, fetchRunHistory, fetchResult, streamRunEvents } from "../src/api.ts";

test("刷新恢复只保存正式案例的运行编号，不保存匿名口令或卷宗", async () => {
  const saved = new Map();
  globalThis.window = { localStorage: { setItem: (k, v) => saved.set(k, v), getItem: (k) => saved.get(k) ?? null } };
  rememberRun("case:A", "A-run");
  rememberRun("session:private", "private-run");
  assert.equal(rememberedRun("case:A"), "A-run");
  assert.equal(rememberedRun("case:B"), null);
  assert.equal(rememberedRun("session:private"), null);
  assert.deepEqual([...saved.values()], ["A-run"]);
  const reloaded = await import("../src/lib/runCache.ts?fresh-page");
  assert.equal(reloaded.getCachedRun("case:A"), null);
  assert.equal(reloaded.rememberedRun("case:A"), "A-run");
  delete globalThis.window;
});

test("恢复排队和取消状态保留后端阶段与时间，不能变成已完成", async () => {
  const original = globalThis.fetch;
  try {
    for (const status of ["queued", "cancelling", "cancelled"]) {
      globalThis.fetch = async () => new Response(JSON.stringify({ run_id: "A-run", status, mock: false, created_at: "2026-10-08T08:00:00Z", current_stage: "builder", queue_position: 2 }));
      const result = await fetchResult("A-run", { kind: "case", id: "A" });
      assert.equal(result.status, status);
      assert.equal(result.created_at, "2026-10-08T08:00:00Z");
      assert.equal(result.current_stage, "builder");
      assert.equal(result.queue_position, 2);
      assert.equal(result.completion_status, "incomplete");
      assert.deepEqual(result.findings, []);
    }
  } finally { globalThis.fetch = original; }
});

test("排队及取消中的请求保持活跃，取消终态不会显示运行中", () => {
  for (const status of ["queued", "running", "cancelling"]) assert.equal(isActiveRun(status), true);
  for (const status of ["cancelled", "done", "error", "interrupted"]) assert.equal(isActiveRun(status), false);
});

test("恢复后新阶段事件覆盖旧快照，排队转执行，取消请求不能被新事件撤回", () => {
  const queued = { status: "queued", current_stage: "builder", queue_position: 2 };
  const event = { stage: "scoped_review", event_type: "stage_started" };
  const updated = applyRunManagementEvent(queued, event);
  assert.equal(updated.status, "running");
  assert.equal(updated.queue_position, null);
  assert.equal(latestRunStage([event], queued), "scoped_review");
  assert.equal(applyRunManagementEvent({ ...queued, status: "cancelling" }, event).status, "cancelling");
  assert.equal(applyRunManagementEvent(queued, { stage: "transport", event_type: "sequence_gap" }), queued);
  assert.equal(applyRunManagementEvent(queued, { stage: "run", event_type: "execution_started" }).status, "running");
});

test("主面板进度取最新安全message，不从payload提取卷宗原文", () => {
  const events = [
    { event_type: "builder_progress", message: "已抽取14段材料" },
    { event_type: "review_progress", message: "正在核对第3/10项候选" },
    { event_type: "model_response", message: "不作为界面进度", payload: { text: "卷宗原文" } },
  ];
  assert.equal(latestProgressMessage(events), "正在核对第3/10项候选");
  assert.equal(latestProgressMessage([{ event_type: "review_progress", payload: { message: "原文" } }]), "");
});

test("实时BM25零命中与恢复快照的空检索均生成可见提醒", () => {
  const result = { searchLogs: [{ query: "收款", hits: [] }, { query: "已找到", hits: [{}] }], retrieval_hints: [{ element_id: "elm2", terms: [{ term: "签名", status: "not_found_in_parsed_materials" }, { term: "时间", status: "located" }] }] };
  assert.deepEqual(retrievalWarnings([{ message: "要件 elm2 的 BM25 检索没有命中材料。" }], result), ["要件 elm2 的 BM25 检索没有命中材料。", "检索“收款”未命中材料", "elm2：关键词“签名”未命中材料"]);
});

test("历史与取消接口按当前匿名会话发送口令，且不放入URL", async () => {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, init) => { calls.push([url, init]); return new Response(JSON.stringify({ items: [{ run_id: "private-run" }] }), { headers: { "Content-Type": "application/json" } }); };
  const workspace = { kind: "session", id: "private", sessionToken: "secret" };
  try {
    assert.equal((await fetchRunHistory(workspace))[0].run_id, "private-run");
    await cancelRun("private-run", workspace);
    assert.equal(calls[0][0], "/api/v1/runs?session_id=private&limit=50");
    assert.equal(calls[1][1].method, "POST");
    for (const [url, init] of calls) { assert.equal(init.headers.get("X-Session-Token"), "secret"); assert.equal(url.includes("secret"), false); }
  } finally { globalThis.fetch = original; }
});

test("取消SSE终态正常结束，不作为运行失败抛错", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => new Response('event: error\ndata: {"status":"cancelled","detail":""}\n\n');
  const events = [];
  try {
    await streamRunEvents("A-run", { kind: "case", id: "A" }, (event) => events.push(event), new AbortController().signal);
    assert.equal(events[0].payload.status, "cancelled");
    assert.equal(events[0].event_type, "run_terminal");
  } finally { globalThis.fetch = original; }
});


test("同一要件的未命中关键词合并，跨提示去重且不丢词或混合不同要件", () => {
  const missing = term => ({ term, status: "not_found_in_parsed_materials" });
  const hints = [
    { element_id: "elm3", terms: [missing("兑付凭证"), missing("兑付台账"), missing("兑付记录")] },
    { element_id: "elm3", terms: [missing("兑付凭证"), missing("付息明细"), { term: "已命中", status: "located" }] },
    { element_id: "elm4", terms: [missing("兑付凭证")] },
  ];
  assert.deepEqual(retrievalWarnings([], { retrieval_hints: hints }), [
    "elm3：关键词“兑付凭证”、“兑付台账”、“兑付记录”、“付息明细”未命中材料",
    "elm4：关键词“兑付凭证”未命中材料",
  ]);
});
