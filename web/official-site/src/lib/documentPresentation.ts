// Only recognize the generator's formatting. Source text must never become executable HTML.
export function decodeDocumentText(text: string): string {
  return text.replace(/&(?:amp|lt|gt|quot|#x27|#39|#91|#93);/gi, (entity) => ({
    "&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#x27;": "'", "&#39;": "'", "&#91;": "[", "&#93;": "]",
  })[entity.toLowerCase()] ?? entity);
}

// The generator writes run status into the body; the page shows it once in its own header instead.
const LIFTED_LINE = /^【(生成状态：|模式：|本文件未完成|Mock 演示内容|独立材料草稿：)/;
const LIFTED_SECTION = /^## (案审运行信息|生成阻断)\s*$/;

export function documentBodyMarkdown(markdown: string): string {
  const out: string[] = [];
  let skipping = false;
  for (const line of markdown.split("\n")) {
    if (/^## /.test(line)) skipping = LIFTED_SECTION.test(line);
    if (skipping || LIFTED_LINE.test(line)) continue;
    out.push(line);
  }
  return out.join("\n");
}

const STATUS_LABELS: Record<string, string> = {
  complete: "已完成", unverified: "待核实", incomplete: "未完成", unknown: "未知",
  unavailable: "未提供", blocked: "部分内容未通过校验", draft_incomplete: "素材草稿，待整理",
  unverified_draft: "草稿待核实", pending: "待人工确认",
  catalog_hash_and_membership_verified: "已核对本轮材料与结果快照",
};

export function documentStatus(value?: string): string {
  return value ? STATUS_LABELS[value] ?? "待核实" : "未提供";
}

const REASON_LABELS: Record<string, string> = {
  legacy_free_text_without_source_unit: "演示数据中有一段文字没有原文引用，已省略；请对照卷宗补充。",
  legacy_anchor_not_exactly_source_bound: "演示数据中的引用与卷宗原文不一致，已省略。",
  invalid_legacy_fixture_item: "演示数据格式不正确，已省略。",
  source_clause_length_exceeded: "原文段落过长，未自动纳入；请回看原文。",
  source_unit_budget_exceeded: "原文片段过多，超过本次整理上限。",
  selected_unit_budget_exceeded: "选中的片段过多，超出部分未纳入。",
  selected_source_text_budget_exceeded: "选中的原文过长，超出部分未纳入。",
  source_literal_mismatch: "引用与卷宗原文不一致，已省略。",
  locator_exact_verification_failed: "未能在卷宗中精确定位这段引用，已省略。",
  unknown_or_invalid_unit_id: "模型选择了不存在的原文片段，已省略。",
  duplicate_unit_id: "重复选择的原文片段已省略。",
  no_source_units_selected: "没有选出可用原文，请检查材料后重新整理。",
  invalid_selection_schema: "模型回复格式不正确，请重新整理。",
  invalid_unit_id_list: "模型返回的片段列表格式不正确，请重新整理。",
  unexpected_mock_reply: "真实模式收到演示回复，本次内容未放行。",
};

export function documentBlockReason(value?: unknown): string {
  return typeof value === "string" && REASON_LABELS[value]
    ? REASON_LABELS[value]
    : "本项未通过来源、格式或长度检查，请核对材料后重新整理。";
}

export type DocumentBlock = { kind: "line" | "quote"; text: string };

export function documentBlocks(markdown: string): DocumentBlock[] {
  const blocks: DocumentBlock[] = [];
  // Extract quote blocks before splitting lines: quotes may contain newlines and Markdown syntax.
  const pattern = /<pre><code>([\s\S]*?)<\/code><\/pre>/g;
  let cursor = 0;
  const appendLines = (text: string) => {
    for (const line of text.split("\n")) {
      blocks.push({ kind: "line", text: line.replace(
        /^(- 案审完成状态：)(\w+)\s*$/,
        (_, prefix, status) => prefix + documentStatus(status),
      ) });
    }
  };
  for (const match of markdown.matchAll(pattern)) {
    appendLines(markdown.slice(cursor, match.index));
    blocks.push({ kind: "quote", text: decodeDocumentText(match[1]) });
    cursor = match.index! + match[0].length;
  }
  appendLines(markdown.slice(cursor));
  return blocks;
}

export function documentSections(blocks: DocumentBlock[]) {
  const start = blocks.findIndex((block) => block.kind === "line" && block.text.startsWith("## 引注明细"));
  if (start < 0) return { before: blocks, appendix: [], after: [] };
  const following = blocks.findIndex((block, index) => index > start && block.kind === "line" && /^## /.test(block.text));
  const end = following < 0 ? blocks.length : following;
  return { before: blocks.slice(0, start), appendix: blocks.slice(start + 1, end), after: blocks.slice(end) };
}
