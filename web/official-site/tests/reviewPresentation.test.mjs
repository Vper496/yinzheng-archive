import assert from "node:assert/strict";
import { test } from "node:test";
import { reviewDisplayFindings } from "../src/lib/reviewPresentation.ts";

const sample = {
  finding_id: "", type: "procedure", severity: "medium", statement: "演示程序瑕疵",
  rule_ref: "R-crime224-elm2", search_log_ids: ["log-1"], remediation: "对照原文",
  citations: [{ material_id: "A-02-001", quoted_text: "原文", state: "verified" }],
};
const pending = { candidate_id: "mock-candidate-1", original_finding: sample, verdict: "unverified" };
const result = { mock: true, status: "done", findings: [], pending_review: [pending] };

test("Mock 待核样例显示在结论区且保留原始状态与引用", () => {
  const before = JSON.stringify(result);
  const rows = reviewDisplayFindings(result);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].finding_id, pending.candidate_id);
  assert.equal(rows[0].display_kind, "mock_demo");
  assert.deepEqual(rows[0].citations, sample.citations);
  assert.equal(rows[0].remediation, sample.remediation);
  assert.equal(JSON.stringify(result), before);
  assert.equal(result.findings.length, 0);
  assert.equal(result.pending_review[0].verdict, "unverified");
});

test("真实或未知模式的待核项不进入结论列表", () => {
  for (const mock of [false, null, undefined]) {
    assert.deepEqual(reviewDisplayFindings({ ...result, mock }), []);
  }
  const findings = [{ ...sample, finding_id: "confirmed-1" }];
  assert.equal(reviewDisplayFindings({ ...result, mock: false, findings }), findings);
});

test("排队、运行和失败状态不提前展示样例", () => {
  for (const status of ["queued", "running", "error", "interrupted"]) {
    assert.deepEqual(reviewDisplayFindings({ ...result, status }), []);
  }
});

test("非演示待核项和缺失正文/无效引用不伪造结论", () => {
  const invalid = [
    { ...pending, candidate_id: "real-candidate-1" },
    { ...pending, original_finding: null },
    { ...pending, original_finding: { ...sample, statement: "" } },
    { ...pending, original_finding: { ...sample, citations: [null] } },
  ];
  assert.deepEqual(reviewDisplayFindings({ ...result, pending_review: invalid }), []);
});

test("旧版 Mock 结论可恢复并带演示标记", () => {
  const rows = reviewDisplayFindings({ ...result, findings: [{ ...sample, finding_id: "old-1" }], pending_review: [] });
  assert.equal(rows[0].finding_id, "old-1");
  assert.equal(rows[0].display_kind, "mock_demo");
});
