import { useEffect, useState } from "react";
import { ArrowRight, ChevronRight, FileSearch, GitBranch, ShieldCheck } from "lucide-react";

import { fetchRules, workspaceKey, type CrimeRules, type Material, type WorkspaceRef } from "@/api";
import { getCachedRun, subscribeRunCache, type CachedRun } from "@/lib/runCache";
import { reviewDisplayFindings } from "@/lib/reviewPresentation";
import { DetailSheet, EmptyState, PageIntro, SegmentedControl } from "./workbench-ui";
import { TimelineView } from "./TimelineView";

const TYPE_LABEL = { gap: "缺口", conflict: "冲突", procedure: "瑕疵" };
const TYPE_COLOR = { gap: "text-red-700 dark:text-red-300", conflict: "text-amber-700 dark:text-amber-300", procedure: "text-violet-700 dark:text-violet-300" };

function relationshipLabel(value?: string): string {
  if (value === "same_document") return "同一来源文档";
  if (value === "different_documents_independence_unverified") return "来源文档不同，独立性未核";
  if (value === "document_identity_unknown") return "来源文档身份未知";
  if (value === "same") return "材料类型相同";
  if (value === "different") return "材料类型不同";
  return "来源关系未知";
}

function independenceLabel(value?: string): string {
  if (value === "not_independent") return "来源不独立";
  if (value === "unknown") return "独立性未知";
  return value || "独立性未返回";
}

function statusLabel(value?: string): string {
  if (value === "candidate") return "候选关联";
  if (value === "unverified") return "待核验";
  if (value === "verified") return "已核验";
  if (value === "unknown") return "未知";
  return value || "未返回";
}

function countStateLabel(value: string): string {
  const labels: Record<string, string> = {
    covered: "规则标记 covered",
    partial: "部分状态",
    missing: "missing 状态",
    disputed: "争议状态",
    not_applicable: "不适用状态",
    unverified: "未核验状态",
  };
  return labels[value] ?? value;
}

function MaterialText({ material, id }: { material?: Material; id: string }) {
  return <article className="wb-card space-y-4">
    <div className="flex items-center justify-between gap-3 flex-wrap">
      <h3 className="wb-section-title">{material?.doc_type ?? "材料原文"}</h3>
      <code className="wb-muted">{id}</code>
    </div>
    <p className="wb-detail-copy">{material?.text ?? "本轮缓存中没有这段原文，请返回案件审查重新载入卷宗。"}</p>
  </article>;
}

export function EvidenceChain({ workspace, timelineActive = false, onTimelineChange }: {
  workspace: WorkspaceRef;
  timelineActive?: boolean;
  onTimelineChange?: (active: boolean) => void;
}) {
  const key = workspaceKey(workspace);
  const [cached, setCached] = useState<CachedRun | null>(() => getCachedRun(key));
  const [rules, setRules] = useState<{ crimeId: string; data: CrimeRules } | null>(null);
  const [view, setView] = useState<"pairs" | "findings">("pairs");
  const [localTimeline, setLocalTimeline] = useState(false);
  const [selection, setSelection] = useState<{ kind: "pair" | "finding"; index: number } | null>(null);
  const [summaryOpen, setSummaryOpen] = useState(false);
  const [authVersion, setAuthVersion] = useState(0);
  const active = cached?.workspaceKey === key ? cached : null;
  const isTimeline = onTimelineChange ? timelineActive : localTimeline;

  useEffect(() => {
    const load = () => {
      setCached(getCachedRun(key));
      setSelection(null);
      setSummaryOpen(false);
    };
    load();
    return subscribeRunCache(load);
  }, [key]);

  useEffect(() => {
    const onAuthUpdated = () => {
      setAuthVersion((version) => version + 1);
      setRules(null);
      setSelection(null);
      setSummaryOpen(false);
    };
    window.addEventListener("yinzheng:api-auth-updated", onAuthUpdated);
    return () => window.removeEventListener("yinzheng:api-auth-updated", onAuthUpdated);
  }, []);

  useEffect(() => {
    let current = true;
    const crimeId = workspace.crimeId;
    setRules(null);
    if (crimeId) fetchRules(crimeId).then((data) => {
      if (current) setRules({ crimeId, data });
    }).catch(() => { /* 原始规则编号始终可核对，加载失败时不猜法条。 */ });
    return () => { current = false; };
  }, [workspace.crimeId, authVersion]);

  const findings = active ? reviewDisplayFindings(active) : [];
  const pairs = active?.corroboration ?? [];
  const closure = active?.closure;
  const selectedPair = selection?.kind === "pair" ? pairs[selection.index] : null;
  const selectedFinding = selection?.kind === "finding" ? findings[selection.index] : null;
  const materials = new Map(active?.materials.map((material) => [material.material_id, material]) ?? []);
  const searchLogs = new Map(active?.searchLogs.map((log) => [log.log_id, log]) ?? []);
  const currentRules = rules?.crimeId === workspace.crimeId ? rules?.data : null;
  const selectedElement = currentRules?.elements.find((element) => selectedPair
    ? element.element_id === selectedPair.element_id
    : selectedFinding?.rule_ref === element.element_id || selectedFinding?.rule_ref === `R-${workspace.crimeId}-${element.element_id}`);

  function changeView(value: string) {
    setSelection(null);
    setLocalTimeline(value === "timeline");
    onTimelineChange?.(value === "timeline");
    if (value === "pairs" || value === "findings") setView(value);
  }

  const elementCounts = closure?.element_counts ?? {};
  const countLines = Object.entries(elementCounts).map(([state, count]) => `${countStateLabel(state)} ${count}`).join(" · ");

  return <div className="wb-page">
    <PageIntro title="印证核验" actions={active && <button className="wb-button-quiet" onClick={() => setSummaryOpen(true)}>
      {closure ? `要件状态计数 ${closure.total_elements ?? active.coverage.length} 项` : "本轮核验信息"}<ChevronRight size={16} />
    </button>} />

    {active && <section className="wb-card flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-4" aria-label="本轮核验状态">
      <strong>{active.status === "done" ? `运行结束 · ${active.completion_status === "complete" ? "待人工核定" : active.completion_status === "unverified" ? "结果待核验" : "流程未完成"}` : active.status === "running" ? "运行进行中" : active.status === "interrupted" ? "运行已中断" : active.status === "error" ? "运行失败" : "运行状态未知"}</strong>
      <span className="wb-muted">候选关联 {pairs.length} 对 · 待核 {active.pending_review.length} 项</span>
      {active.mock && <span className="wb-badge">Mock 演示</span>}
    </section>}

    <div className="wb-toolbar">
      <SegmentedControl value={isTimeline ? "timeline" : view} onChange={changeView} label="核验内容" options={[
        { value: "pairs", label: "印证关系", ...(active ? { count: pairs.length } : {}) },
        { value: "findings", label: "审查结论", ...(active ? { count: findings.length } : {}) },
        { value: "timeline", label: "时间线" },
      ]} />
    </div>

    {!isTimeline && !active && <div className="wb-card flex-1 flex"><EmptyState icon={<FileSearch size={25} />} title="先完成一轮案件审查" description="本轮的印证关系、结论与材料原文会汇集在这里。" /></div>}

    {!isTimeline && active && view === "pairs" && <section className="wb-card" aria-label="印证关系列表">
      {pairs.length ? pairs.map((pair, index) => <button key={`${pair.element_id}:${pair.material_a}:${pair.material_b}:${index}`} type="button" className="wb-list-row" onClick={() => setSelection({ kind: "pair", index })}>
        <div className="min-w-0 flex-1 space-y-2">
          <span className="wb-badge">候选关联</span>
          <span className="wb-badge">材料类型{pair.doc_type_relation === "different" ? "不同" : pair.doc_type_relation === "same" ? "相同" : "未知"}</span>
          <span className="wb-badge">支持关系：{statusLabel(pair.support_status)}</span>
          <span className="wb-badge">来源独立性：{independenceLabel(pair.source_independence)}</span>
          <span className="wb-badge">文档关系：{relationshipLabel(pair.source_relationship)}</span>
          <p className="text-[16px] leading-7 font-medium line-clamp-2">{pair.proposition}</p>
          <p className="wb-muted flex items-center gap-2 flex-wrap"><span>{materials.get(pair.material_a)?.doc_type ?? pair.material_a}</span><ArrowRight size={14} /><span>{materials.get(pair.material_b)?.doc_type ?? pair.material_b}</span></p>
        </div>
        <ChevronRight size={19} className="shrink-0 text-[var(--wb-secondary)]" />
      </button>) : <EmptyState icon={<GitBranch size={25} />} title="本轮没有符合条件的印证对" description="这不代表材料之间没有联系，可继续核对审查结论和时间线。" />}
    </section>}

    {!isTimeline && active && view === "findings" && <section className="wb-card" aria-label="审查结论列表">
      {findings.length ? findings.map((finding, index) => <button key={finding.finding_id} type="button" className="wb-list-row" onClick={() => setSelection({ kind: "finding", index })}>
        <span className={`wb-badge self-start mt-1 ${TYPE_COLOR[finding.type]}`}>{TYPE_LABEL[finding.type]}</span>
        <div className="min-w-0 flex-1">{finding.display_kind === "mock_demo" && <span className="wb-badge mb-2">Mock 示例 · 待核</span>}<p className="text-[16px] leading-7 font-medium line-clamp-2">{finding.statement}</p></div>
        <ChevronRight size={19} className="shrink-0 text-[var(--wb-secondary)]" />
      </button>) : <EmptyState icon={<ShieldCheck size={25} />} title="本轮没有放行的审查结论" description="请结合原始材料复核，空结果不等于证据完整。" />}
    </section>}

    <div className={isTimeline ? "flex flex-col min-h-0 flex-1" : "hidden"}><TimelineView workspace={workspace} embedded /></div>

    <DetailSheet open={selection !== null} onClose={() => setSelection(null)} title={selectedPair ? "材料原文对照" : "结论依据"}>
      {selectedPair && <div className="space-y-6">
        <div className="space-y-3"><span className="wb-badge">候选关联 · {statusLabel(selectedPair.support_status)}</span><p className="text-[18px] font-medium leading-8">{selectedPair.proposition}</p></div>
        {[selectedPair.material_a, selectedPair.material_b].map((id) => <MaterialText key={id} id={id} material={materials.get(id)} />)}
        {!!selectedPair.shared_entities.length && <section className="space-y-2"><h3 className="wb-section-title">共享检索锚点（未核实）</h3><p className="wb-detail-copy">{selectedPair.shared_entities.join("、")}</p></section>}
        <details className="border-t border-[var(--wb-border)] pt-5"><summary className="text-[14px] font-medium cursor-pointer">候选筛选信息</summary><div className="space-y-3 mt-4"><p className="wb-detail-copy">要件线索：{selectedElement?.desc ?? selectedPair.element_id}</p>{selectedElement?.law_basis && <p className="wb-detail-copy">规则参考：{selectedElement.law_basis}</p>}<dl className="grid gap-3 text-sm sm:grid-cols-2"><div><dt className="wb-muted">关联状态</dt><dd className="mt-1">{statusLabel(selectedPair.association_status)}</dd></div><div><dt className="wb-muted">语义支持状态</dt><dd className="mt-1">{statusLabel(selectedPair.support_status)}</dd></div><div><dt className="wb-muted">来源文档关系</dt><dd className="mt-1">{relationshipLabel(selectedPair.source_relationship)}</dd></div><div><dt className="wb-muted">来源独立性</dt><dd className="mt-1">{independenceLabel(selectedPair.source_independence)}</dd></div><div><dt className="wb-muted">极性线索</dt><dd className="mt-1">{selectedPair.polarity_hint ?? "未知"}</dd></div><div><dt className="wb-muted">金额归一状态</dt><dd className="mt-1">{selectedPair.amount_normalization_status ?? "未知"}</dd></div></dl><p className="wb-muted">共享实体、文书类型和极性只用于筛选候选，不证明事实相互支持；不同来源文档也不自动证明来源独立。</p></div></details>
      </div>}

      {selectedFinding && <div className="space-y-6">
        {selectedFinding.display_kind === "mock_demo" && <p className="wb-muted">Mock 示例结论 · 未执行语义复核，引用定位仅用于对照原文。</p>}
        <div className="space-y-3"><span className={`wb-badge ${TYPE_COLOR[selectedFinding.type]}`}>{TYPE_LABEL[selectedFinding.type]}</span><p className="text-[18px] font-medium leading-8">{selectedFinding.statement}</p></div>
        {selectedFinding.remediation && <section className="space-y-2"><h3 className="wb-section-title">补证方向</h3><p className="wb-detail-copy">{selectedFinding.remediation}</p></section>}
        {!!selectedFinding.citations.length && <section className="space-y-4"><h3 className="wb-section-title">引用材料</h3>{selectedFinding.citations.map((citation, index) => {
          const material = materials.get(citation.material_id);
          return <article key={`${citation.material_id}:${index}`} className="wb-card space-y-4">
            <div className="flex items-center justify-between gap-3 flex-wrap"><h4 className="font-semibold text-[15px]">{material?.doc_type ?? "材料原文"}</h4><span className="wb-badge">{citation.state === "verified" ? <><ShieldCheck size={13} /> 已溯源</> : "待核验"}</span></div>
            <blockquote className="wb-detail-copy border-l-2 border-[var(--wb-accent)] pl-4">{citation.quoted_text}</blockquote>
            <details><summary className="text-[14px] font-medium cursor-pointer">查看完整段落</summary><p className="wb-detail-copy mt-4">{material?.text ?? "本轮缓存中没有这段材料原文。"}</p><code className="block mt-3 wb-muted">{citation.material_id}</code></details>
          </article>;
        })}</section>}
        <details className="border-t border-[var(--wb-border)] pt-5"><summary className="text-[14px] font-medium cursor-pointer">规则与法条依据</summary><div className="space-y-3 mt-4"><code className="wb-muted">{selectedFinding.rule_ref}</code>{selectedElement?.desc && <p className="wb-detail-copy">{selectedElement.desc}</p>}{selectedElement?.law_basis && <p className="wb-detail-copy">{selectedElement.law_basis}</p>}{!!selectedFinding.review_points?.length && <ul className="space-y-3">{selectedFinding.review_points.map((point, index) => <li className="wb-detail-copy" key={index}>{point}</li>)}</ul>}{!!selectedFinding.evidence_types?.length && <p className="wb-muted">证据类别：{selectedFinding.evidence_types.join("、")}</p>}</div></details>
        {!!selectedFinding.search_log_ids.length && <details className="border-t border-[var(--wb-border)] pt-5"><summary className="text-[14px] font-medium cursor-pointer">检索记录 · {selectedFinding.search_log_ids.length} 条</summary><div className="space-y-5 mt-4">{selectedFinding.search_log_ids.map((id) => {
          const log = searchLogs.get(id);
          return <article className="space-y-3" key={id}><code className="wb-muted">{id}</code>{log ? <><p className="wb-detail-copy">{log.query}</p>{log.hits.length ? <ul className="space-y-2">{log.hits.map((hit) => <li key={hit.material_id} className="text-[14px]">{hit.material_id} · 匹配度 {hit.score.toFixed(2)}</li>)}</ul> : <p className="wb-muted">已执行检索，在本次检索范围内未命中材料。</p>}</> : <p className="wb-muted">详细检索记录暂不可用。</p>}</article>;
        })}</div></details>}
      </div>}
    </DetailSheet>

    <DetailSheet open={summaryOpen} onClose={() => setSummaryOpen(false)} title="本轮核验信息">
      {active && <div className="space-y-6"><div className="wb-metrics"><div className="wb-metric"><strong>{closure?.total_elements ?? active.coverage.length}</strong><span>返回的要件状态数</span></div><div className="wb-metric"><strong>{pairs.length}</strong><span>候选关联</span></div><div className="wb-metric"><strong>{active.pending_review.length}</strong><span>待核事项</span></div></div>
        {closure && <section className="space-y-3"><h3 className="wb-section-title">要件状态描述统计</h3><p className="wb-detail-copy">已评估状态数 {closure.assessed_elements ?? "未返回"} · 待复核状态引用 {closure.review_elements?.length ?? 0}</p><p className="wb-detail-copy">{countLines || "未返回状态计数"}</p><p className="wb-muted">这里只展示规则状态的描述性计数，不计算证明链闭合度，也不代表证明充分或排除合理怀疑。</p>{!!closure.review_elements?.length && <p className="wb-detail-copy">待复核状态引用：{closure.review_elements.map((id) => id.replace(/\(([^)]+)\)$/, " · $1")).join("；")}</p>}</section>}
        <section className="space-y-3"><h3 className="wb-section-title">结果来源</h3><p className="wb-detail-copy">{active.mock === true ? "Mock 演示结果" : active.mock === false ? "模型案审结果" : "运行模式未知"}，材料应与同一轮案审快照对应。</p><code className="wb-muted">{active.runId}</code></section>
      </div>}
    </DetailSheet>
  </div>;
}
