import assert from "node:assert/strict";
import { test } from "node:test";
import { decodeDocumentText, documentBodyMarkdown, documentBlocks, documentSections } from "../src/lib/documentPresentation.ts";
import { pendingReviewGroups } from "../src/lib/reviewPresentation.ts";
import { highlightPieces, runStatusSentence } from "../src/lib/runStatus.ts";

test("文书页眉已展示的状态行从正文移除，占位与法律依据保留", () => {
  const md = [
    "# 起诉意见书素材草稿",
    "【生成状态：阻断；人工确认状态：待确认】",
    "【模式：Mock 演示】",
    "【本文件未完成语义审查与法律审定，不构成证据充分、起诉或移送结论。】",
    "【文号待补：×公（×）诉字〔年〕×号】",
    "## 案审运行信息",
    "- 运行编号：<code>A-1</code>",
    "【Mock 演示内容：需人工逐项核对卷宗原文】",
    "## 生成阻断",
    "【有 1 项来源、格式或预算问题；对应内容已阻断】",
    "## 犯罪事实素材",
    "<pre><code>【模式：原文里的字】</code></pre>",
    "## 引注明细",
    "1. 引注",
    "## 法律依据",
    "【待人工核验】",
    "## 人工确认待办",
    "此致",
  ].join("\n");
  const body = documentBodyMarkdown(md);
  for (const removed of ["【生成状态", "【模式：Mock", "【本文件未完成", "## 案审运行信息", "A-1", "## 生成阻断", "【Mock 演示内容"]) {
    assert.ok(!body.includes(removed), removed);
  }
  for (const kept of ["【文号待补", "## 犯罪事实素材", "【模式：原文里的字】", "## 法律依据", "【待人工核验】", "## 人工确认待办", "此致"]) {
    assert.ok(body.includes(kept), kept);
  }
  const sections = documentSections(documentBlocks(body));
  assert.equal(sections.after[0].text, "## 法律依据");
});

test("方括号实体只解码一次", () => {
  assert.equal(decodeDocumentText("&#91;注&#93;"), "[注]");
  assert.equal(decodeDocumentText("&amp;#91;"), "&#91;");
});

test("待核事项区分案件问题与流程完整性提示，Mock 样例不重复", () => {
  const sample = { type: "gap", severity: "high", statement: "缺身份材料", rule_ref: "elm1", search_log_ids: [], citations: [] };
  const groups = pendingReviewGroups({ mock: true, status: "done", pending_review: [
    { candidate_id: "mock-candidate-1", original_finding: sample },
    { candidate_id: "q1", narrow_issue: "入账日与付款日不一致", preserve_point: "两份材料日期不同", reason: "conflict → gap", not_shown_claims: ["虚构事实"] },
    { candidate_id: "builder-incomplete-1", reason_code: "builder_element_drafts_incomplete", missing_element_ids: ["elm2", "elm3"] },
  ] });
  assert.equal(groups.cases.length, 1);
  assert.equal(groups.cases[0].issue, "入账日与付款日不一致");
  assert.equal(groups.cases[0].preserve, "两份材料日期不同");
  assert.deepEqual(groups.cases[0].notShown, ["虚构事实"]);
  assert.equal(groups.diagnostics.length, 1);
  assert.equal(groups.diagnostics[0].count, 2);
});

test("运行状态：取消与完成区分，done 不等于完整", () => {
  assert.equal(runStatusSentence("cancelled", "complete"), "运行已取消");
  assert.equal(runStatusSentence("done", "incomplete"), "流程未完成");
  assert.equal(runStatusSentence("done", "unverified"), "结果待核验");
  assert.equal(runStatusSentence("queued"), "案审排队中");
  assert.equal(runStatusSentence("cancelling"), "正在取消");
});

test("共享锚点在原文中按常见写法标出，不改原文", () => {
  const text = "每人收取人民币5万元，合计50,000元，吴某签字。";
  const pieces = highlightPieces(text, ["¥50000", "吴某"]);
  assert.equal(pieces.map((piece) => piece.text).join(""), text);
  assert.deepEqual(pieces.filter((piece) => piece.hit).map((piece) => piece.text), ["5万", "50,000", "吴某"]);
});
