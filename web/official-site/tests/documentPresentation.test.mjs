import assert from "node:assert/strict";
import { test } from "node:test";
import { build } from "esbuild";
import { createRequire } from "node:module";
import { documentBlocks, documentSections, decodeDocumentText, documentStatus, documentBlockReason } from "../src/lib/documentPresentation.ts";

test("截图中的状态转中文，代码标记保留供安全渲染", () => {
  const blocks = documentBlocks("- 运行编号：<code>A-f62a1b30</code>\n- 案审完成状态：unverified");
  assert.equal(blocks[1].text, "- 案审完成状态：待核实");
  assert.equal(blocks[0].text, "- 运行编号：<code>A-f62a1b30</code>");
});

test("原文换行、标点和疑似指令保持为引用，不解释为标题或按钮", () => {
  const quote = '# 原文\n## 引注明细\n<script>alert(1)</script> & [^SRC-0123456789abcdef]';
  const encoded = quote.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
  const blocks = documentBlocks(`## 事实\n<pre><code>${encoded}</code></pre>\n## 法律依据`);
  assert.deepEqual(blocks.filter((b) => b.kind === "quote"), [{ kind: "quote", text: quote }]);
  assert.equal(decodeDocumentText("&amp;lt;code&amp;gt;"), "&lt;code&gt;");
});

test("仅折叠引用明细，法律依据与人工确认保留在正文", () => {
  const sections = documentSections(documentBlocks("## 事实\n事实\n## 引注明细（原文）\n1. 引注\n## 法律依据\n待审\n## 人工确认待办"));
  assert.equal(sections.appendix.some((b) => b.text.includes("法律依据")), false);
  assert.equal(sections.after[0].text, "## 法律依据");
  assert.equal(sections.after.at(-1).text, "## 人工确认待办");
});

test("无引用明细或明细位于末尾也能显示", () => {
  assert.equal(documentSections(documentBlocks("正文")).before[0].text, "正文");
  assert.equal(documentSections(documentBlocks("正文\n## 引注明细\n1. 引注")).after.length, 0);
});

test("旧演示阻断原因说清楚，未知状态不冒充通过", () => {
  assert.match(documentBlockReason("legacy_free_text_without_source_unit"), /没有原文引用/);
  assert.equal(documentStatus("unverified"), "待核实");
  assert.equal(documentStatus("new_unknown_status"), "待核实");
  assert.match(documentBlockReason("unknown_reason"), /未通过/);
});

test("实际 React 渲染隐藏标记、保留引用按钮并安全展示原文", async () => {
  const result = await build({
    stdin: { contents: `
      import assert from 'node:assert/strict';
      import { renderToStaticMarkup } from 'react-dom/server';
      import { renderDocument } from './src/components/workbench/DocumentGen';
      const token = 'SRC-0123456789abcdef';
      const md = '- 运行编号：<code>A-f62a1b30</code>\\n- 案审完成状态：unverified\\n原文 [^' + token + ']\\n<pre><code>第一行\\n&lt;script&gt;alert(1)&lt;/script&gt; &amp; 原文</code></pre>\\n## 引注明细\\n1. 来源\\n## 法律依据\\n待核';
      const html = renderToStaticMarkup(renderDocument(md, new Map([[token, { token, material_id: 'A-01-001' }]]), () => {}));
      assert.ok(html.includes('<code class='));
      assert.ok(!html.includes('&lt;code&gt;'));
      assert.ok(html.includes('待核实'));
      assert.ok(html.includes('<button'));
      assert.ok(html.includes('<blockquote'));
      assert.ok(html.includes('第一行\\n&lt;script&gt;'));
      assert.ok(!html.includes('<script>'));
      assert.ok(html.indexOf('法律依据') > html.indexOf('</details>'));
    `, resolveDir: process.cwd(), loader: "tsx" },
    bundle: true, write: false, platform: "node", format: "cjs", logLevel: "silent",
  });
  new Function("require", result.outputFiles[0].text)(createRequire(import.meta.url));
});
