import { useEffect, useRef, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { FileText, Loader2, ShieldCheck } from "lucide-react";

import { fetchDocument, generateDocument, workspaceKey, type DocumentCitation, type DocumentSubmission, type WorkspaceRef } from "@/api";
import { getCachedRun, subscribeRunCache, type CachedRun } from "@/lib/runCache";
import { decodeDocumentText, documentBlocks, documentBodyMarkdown, documentSections, documentStatus, documentBlockReason, type DocumentBlock } from "@/lib/documentPresentation";
import { DetailSheet, EmptyState, MaterialSource, Notice, PageIntro } from "./workbench-ui";

type DocumentBody = Awaited<ReturnType<typeof fetchDocument>>;
const ANCHOR_PATTERN = /(\[\^SRC-[\da-f]{16}\])/gi;

function booleanStatus(value?: boolean): string {
  return value === true ? "是" : value === false ? "否" : "未知";
}

function renderAnchors(
  text: string,
  citations: Map<string, DocumentCitation>,
  onSelect: (citation: DocumentCitation) => void,
) {
  return text.replace(/`(\[\^SRC-[\da-f]{16}\])`/gi, "$1").split(ANCHOR_PATTERN).map((part, index) => {
    const token = /^\[\^(SRC-[\da-f]{16})\]$/i.exec(part)?.[1];
    const citation = token ? citations.get(token) : undefined;
    return citation
      ? <button key={index} type="button" onClick={() => onSelect(citation)} className="inline-flex align-baseline mx-1 px-1.5 py-0.5 rounded bg-[var(--wb-fill)] text-[12px] leading-5 font-sans font-medium text-[var(--wb-accent)]" aria-label={`查看材料 ${citation.material_id} 的引用原文`}>{citation.material_id}</button>
      : <span key={index}>{part.split(/(【[^【】]*】)/).map((piece, i) => piece.startsWith("【") && piece.endsWith("】") ? <span key={i} className="wb-placeholder">{piece}</span> : piece)}</span>;
  });
}

function renderInline(text: string, citations: Map<string, DocumentCitation>, onSelect: (citation: DocumentCitation) => void) {
  return text.split(/(<code>[\s\S]*?<\/code>)/g).map((part, index) => {
    if (part.startsWith("<code>") && part.endsWith("</code>")) {
      return <code key={index} className="text-[.9em] break-all">{decodeDocumentText(part.slice(6, -7))}</code>;
    }
    return <span key={index}>{renderAnchors(decodeDocumentText(part), citations, onSelect)}</span>;
  });
}

export function renderDocument(
  markdown: string,
  citations: Map<string, DocumentCitation>,
  onSelect: (citation: DocumentCitation) => void,
) {
  const sections = documentSections(documentBlocks(markdown));
  const renderLines = (content: DocumentBlock[]) => content.map((block, index) => {
    if (block.kind === "quote") return <blockquote key={index} className="border-l-2 border-[var(--wb-border)] pl-4 my-3 text-[16px] leading-9 whitespace-pre-wrap break-words">{block.text}</blockquote>;
    const line = block.text.replace(/^原文节录片段（需回看上下文；材料编号 <code>[^<]*<\/code>）\s*/, "原文节录 · 需回看上下文 ");
    if (line.startsWith("# ")) return <h2 key={index} className="text-[25px] font-semibold text-center mt-2 mb-8">{line.slice(2)}</h2>;
    if (line.startsWith("## ")) return <h3 key={index} className="text-[18px] font-semibold mt-8 mb-3">{line.slice(3)}</h3>;
    if (line.startsWith("### ")) return <h4 key={index} className="text-[16px] font-semibold mt-5 mb-2">{line.slice(4)}</h4>;
    if (/^-{3,}\s*$/.test(line)) return <hr key={index} className="my-7 border-[var(--wb-border)]" />;
    if (!line.trim()) return <div key={index} className="h-2" />;
    return <p key={index} className={`text-[16px] leading-9 break-words ${line.startsWith("- ") || /^\d+\./.test(line) ? "pl-4" : ""}`}>{renderInline(line.startsWith("- ") ? `· ${line.slice(2)}` : line, citations, onSelect)}</p>;
  });
  return <>{renderLines(sections.before)}{sections.appendix.length > 0 && <details className="font-sans mt-6"><summary className="text-[14px] font-medium cursor-pointer">查看引用明细</summary><div className="mt-5 space-y-3">{renderLines(sections.appendix)}</div></details>}{renderLines(sections.after)}</>;
}

export function DocumentGen({ workspace }: { workspace: WorkspaceRef }) {
  const key = workspaceKey(workspace);
  const [cached, setCached] = useState<CachedRun | null>(() => getCachedRun(key));
  const [documentState, setDocumentState] = useState<{ workspace: string; body: DocumentBody; submission: DocumentSubmission } | null>(null);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState("");
  const [metaOpen, setMetaOpen] = useState(false);
  const [citationToken, setCitationToken] = useState<string | null>(null);
  const requestId = useRef(0);
  const activeKey = useRef(key);
  activeKey.current = key;
  const reduced = useReducedMotion();
  const active = cached?.workspaceKey === key ? cached : null;
  const doc = documentState?.workspace === key && documentState.body.run_id === active?.runId ? documentState.body : null;
  const submission = doc ? documentState?.submission : null;
  const citations = doc?.meta?.citations ?? [];
  const citationsByToken = new Map(citations.map((citation) => [citation.token, citation]));
  const selectedCitation = citationToken ? citationsByToken.get(citationToken) ?? null : null;
  const material = selectedCitation
    ? active?.materials.find((item) => item.material_id === selectedCitation.material_id)
    : undefined;
  const stats = doc?.meta?.anchor_stats ?? submission?.anchor_stats;
  const mockMode = doc?.meta?.mock ?? doc?.mock ?? submission?.mock;
  const blockedClauses = doc?.meta?.blocked_clauses ?? submission?.blocked_clauses ?? [];

  useEffect(() => {
    let initialized = false;
    let previousRunId: string | undefined;
    const load = () => {
      const next = getCachedRun(key);
      if (!initialized || previousRunId !== next?.runId || activeKey.current !== key) {
        requestId.current += 1;
        setDocumentState(null);
        setGenerating(false);
        setError("");
        setMetaOpen(false);
        setCitationToken(null);
      }
      initialized = true;
      previousRunId = next?.runId;
      setCached(next);
    };
    load();
    const unsubscribe = subscribeRunCache(load);
    return () => { requestId.current += 1; unsubscribe(); };
  }, [key]);

  async function generate() {
    if (generating) return;
    const source = getCachedRun(key);
    if (!source || source.status !== "done") { setError("只有服务端已结束的案审轮次可以整理来源素材稿；中断、排队或运行中的轮次需先查看最终状态。"); return; }
    const currentRequest = ++requestId.current;
    const isCurrent = () => requestId.current === currentRequest && activeKey.current === key && getCachedRun(key)?.runId === source.runId;
    setGenerating(true);
    setError("");
    setCitationToken(null);
    try {
      const summary = await generateDocument(source.runId, workspace);
      if (!isCurrent()) return;
      if (summary.run_id && summary.run_id !== source.runId) throw new Error("文书提交结果所属案审轮次不一致。");
      const result = await fetchDocument(summary.document_id, workspace);
      if (!isCurrent()) return;
      if (result.run_id !== source.runId) throw new Error("文书所属案审轮次不一致，请重新生成。");
      setDocumentState({ workspace: key, body: result, submission: summary });
    } catch (cause) {
      if (isCurrent()) setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (isCurrent()) setGenerating(false);
    }
  }

  return <div className="wb-page">
    <PageIntro title="文书来源素材稿" actions={<>
      {doc && <button type="button" className="wb-button-quiet" onClick={() => setMetaOpen(true)}><ShieldCheck size={16} /> 引用校验</button>}
      <button type="button" className="wb-button" onClick={generate} disabled={generating || !active || active.status !== "done"}>{generating && <Loader2 size={16} className="animate-spin motion-reduce:animate-none" />}{generating ? "正在整理节录" : doc ? "重新整理素材稿" : "整理来源素材稿"}</button>
    </>} />

    {error && <div role="alert"><Notice tone="warn" title="未能整理素材稿">{error}</Notice></div>}

    <section className="wb-card flex-1">
      {!doc && <EmptyState icon={generating ? <Loader2 size={25} className="animate-spin motion-reduce:animate-none" /> : <FileText size={25} />} title={generating ? "正在整理本轮来源节录" : active ? active.status === "done" ? "查看同一轮案审的来源素材稿" : active.status === "queued" ? "案审仍在排队" : active.status === "running" ? "案审仍在运行" : "当前轮次尚未结束" : "先完成一轮案件审查"} description={generating ? "生成后可点击材料编号查看精确节录和冻结材料原文。" : active ? `整理同一轮案审中可逐字溯源的节录，供办案人员回看上下文并自行审定。本轮完整性：${documentStatus(active.completion_status)}；输出不构成完整文书或事实认定。` : "素材稿将绑定同一轮案审结果与冻结卷宗。"} />}
      {doc && <motion.article key={doc.document_id} initial={{ opacity: 0, y: reduced ? 0 : 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: reduced ? .1 : .22, ease: [.22, 1, .36, 1] }} className="max-w-[780px] mx-auto px-1 py-4 sm:px-5 sm:py-6 font-serif">
        <header className="wb-doc-head font-sans mb-8">
          <strong>{blockedClauses.length || doc.meta.status === "blocked" ? "部分内容已阻断" : "来源节录草稿"} · 待人工审定</strong>
          <span>{mockMode === true ? "Mock 演示" : mockMode === false ? "模型生成" : "生成模式未返回"}</span>
          {stats && <span>精确引文 {stats.verified} 条{stats.stripped ? ` · 未放行 ${stats.stripped} 条` : ""}</span>}
          <span>案审完整性：{documentStatus(doc.meta.run_completion_status)}</span>
          {typeof doc.meta.pending_review_count === "number" && <span>待核 {doc.meta.pending_review_count} 项</span>}
          <p className="basis-full m-0 text-[12px] leading-6">不构成证据充分、起诉或移送结论；未完成语义审查与法律审定。{mockMode === true ? "演示内容需逐项核对卷宗原文。" : ""}</p>
          {!!blockedClauses.length && <ul className="basis-full m-0 pl-0 list-none text-[13px] leading-7 text-[var(--wb-text)]">{blockedClauses.map((item, index) => <li key={index}>· {documentBlockReason(item.reason)}</li>)}</ul>}
        </header>
        {renderDocument(documentBodyMarkdown(doc.content_md), citationsByToken, (citation) => setCitationToken(citation.token))}
        <p className="font-sans text-[13px] leading-7 text-[var(--wb-secondary)] mt-9 pt-6 border-t border-[var(--wb-border)]">点击材料编号查看精确节录与本轮冻结原文。最终整理、事实判断和审定由办案人员完成。</p>
      </motion.article>}
    </section>

    <DetailSheet open={selectedCitation !== null && !!doc} onClose={() => setCitationToken(null)} title="引用节录与材料原文">
      {selectedCitation && <div className="space-y-6">
        <div className="flex items-center justify-between gap-3 flex-wrap"><h3 className="wb-section-title">{material?.doc_type ?? "材料原文"}</h3><code className="wb-muted">{selectedCitation.material_id}</code></div>
        <section className="space-y-3"><h4 className="wb-section-title">精确引文节录</h4><blockquote className="wb-detail-copy border-l-2 border-[var(--wb-accent)] pl-4">{selectedCitation.quoted_text}</blockquote><p className="wb-muted">本节录只用于定位原文，不能替代上下文核查或人工事实审定。</p></section>
        <section className="space-y-3"><h4 className="wb-section-title">冻结材料原文</h4><MaterialSource material={material} /><p className="wb-detail-copy whitespace-pre-wrap">{material?.text ?? "本轮冻结材料未载入；不会用当前工作区材料代替本轮来源。"}</p></section>
        {selectedCitation.locator && <details><summary className="text-sm font-medium cursor-pointer">查看定位信息</summary><pre className="wb-detail-copy mt-3 whitespace-pre-wrap break-words">{JSON.stringify(selectedCitation.locator, null, 2)}</pre></details>}
      </div>}
    </DetailSheet>

    <DetailSheet open={metaOpen && !!doc} onClose={() => setMetaOpen(false)} title="文书来源与引用校验">
      {doc && <div className="space-y-6">
        {stats && <div className="wb-metrics"><div className="wb-metric"><strong>{stats.verified}</strong><span>精确引文</span></div><div className="wb-metric"><strong>{stats.stripped}</strong><span>未放行锚点</span></div><div className="wb-metric"><strong>{stats.total}</strong><span>检查锚点</span></div></div>}
        <section className="space-y-3"><h3 className="wb-section-title">生成与审定状态</h3><p className="wb-detail-copy">{mockMode === true ? "Mock 演示" : mockMode === false ? "模型生成" : "生成模式未知"} · {doc.meta.provider ?? "提供方未返回"} / {doc.meta.model ?? "模型未返回"}</p><p className="wb-muted">文书状态：{documentStatus(doc.meta.status ?? submission?.status)} · 完整性：{documentStatus(doc.meta.completion_status ?? submission?.completion_status)} · 案审完整性：{documentStatus(doc.meta.run_completion_status)}</p><p className="wb-muted">来源绑定：{booleanStatus(doc.meta.source_bound ?? submission?.source_bound)} · 快照校验：{documentStatus(doc.meta.snapshot_integrity_status)} · 人工确认：{documentStatus(doc.meta.human_approval_status ?? submission?.human_approval_status)} · 是否要求人工确认：{booleanStatus(doc.meta.human_approval_required)}</p><p className="wb-muted">引用定位校验不替代上下文核查、事实判断、定性或文书内容的人工审定。</p></section>
        {!!blockedClauses.length && <section className="space-y-3"><h3 className="wb-section-title">阻断事项 · {blockedClauses.length}</h3>{blockedClauses.map((item, index) => <p key={index} className="wb-detail-copy">{documentBlockReason(item.reason)}</p>)}</section>}
        <section className="space-y-3"><h3 className="wb-section-title">精确引文映射 · {citations.length}</h3>{citations.length ? citations.map((citation) => <button key={citation.token} type="button" className="wb-list-row !items-start" onClick={() => { setMetaOpen(false); setCitationToken(citation.token); }}><span className="min-w-0 flex-1"><code className="wb-muted">{citation.material_id}</code><span className="block mt-2 text-sm leading-6 line-clamp-2">{citation.quoted_text}</span></span><span className="wb-badge">回看原文</span></button>) : <p className="wb-muted">没有返回可展示的精确引文。</p>}</section>
        <section className="space-y-3"><h3 className="wb-section-title">关联记录</h3><dl className="space-y-4"><div><dt className="wb-muted">案审轮次</dt><dd className="mt-1"><code>{doc.run_id}</code></dd></div><div><dt className="wb-muted">文书编号</dt><dd className="mt-1"><code>{doc.document_id}</code></dd></div></dl></section>
      </div>}
    </DetailSheet>
  </div>;
}
