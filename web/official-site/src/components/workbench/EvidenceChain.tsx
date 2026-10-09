import { useEffect, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import { ChevronRight, FileSearch, GitBranch } from "lucide-react";

import { fetchRules, workspaceKey, type CorroborationPair, type CrimeRules, type Material, type WorkspaceRef } from "@/api";
import { getCachedRun, subscribeRunCache, type CachedRun } from "@/lib/runCache";
import { highlightPieces, runStatusSentence } from "@/lib/runStatus";
import { DetailSheet, EmptyState, MaterialSource, Notice, PageIntro, SegmentedControl } from "./workbench-ui";
import { TimelineView } from "./TimelineView";

function relationshipLabel(value?: string): string {
  if (value === "same_document") return "同一来源文档";
  if (value === "different_documents_independence_unverified") return "来源文档不同，独立性未核";
  if (value === "document_identity_unknown") return "来源文档身份未知";
  return "来源关系未返回";
}

function independenceLabel(value?: string): string {
  if (value === "not_independent") return "来源不独立";
  if (value === "unknown") return "独立性未知";
  return value ? "独立性待核" : "独立性未返回";
}

function supportLabel(value?: string): string {
  if (value === "candidate") return "候选关联";
  if (value === "unverified") return "待核验";
  if (value === "verified") return "已核验";
  return "未返回";
}

const POLARITY_LABEL: Record<string, string> = { consistent: "表述方向一致", mixed: "一方含否定表述" };
const AMOUNT_LABEL: Record<string, string> = { unparsed_amount: "有金额未能解析", exact_decimal_anchors_or_no_amount_text: "金额按原文精确比对" };

const STATE_LABEL: Record<string, string> = {
  covered: "规则标记已覆盖", partial: "部分覆盖", missing: "缺失", disputed: "存在争议",
  not_applicable: "不适用", unverified: "未核验",
};

// Only states that differ from the run-wide default are worth a flag on the row.
function pairFlags(pair: CorroborationPair): string[] {
  const flags: string[] = [];
  if (pair.source_relationship === "same_document" || pair.source_independence === "not_independent") flags.push("同一来源文档，不独立");
  if (pair.source_relationship === "document_identity_unknown") flags.push("来源文档身份未知");
  if (pair.polarity_hint === "mixed") flags.push("一方含否定表述");
  if (pair.amount_normalization_status === "unparsed_amount") flags.push("有金额未能解析");
  return flags;
}

function MaterialText({ material, id, entities }: { material?: Material; id: string; entities: string[] }) {
  return <article>
    <h3>{material?.doc_type ?? "材料原文"}</h3>
    <code className="wb-muted block mb-3">{id}</code>
    <MaterialSource material={material} />
    <p className="wb-detail-copy text-[14px] leading-7">{material
      ? highlightPieces(material.text, entities).map((piece, index) => piece.hit ? <mark key={index} className="wb-mark">{piece.text}</mark> : <span key={index}>{piece.text}</span>)
      : "本轮缓存中没有这段原文，请返回案件审查重新载入卷宗。"}</p>
  </article>;
}
export function EvidenceChain({ workspace, timelineActive = false, onTimelineChange }: {
  workspace: WorkspaceRef;
  timelineActive?: boolean;
  onTimelineChange?: (active: boolean) => void;
}) {
  const key = workspaceKey(workspace);
  const reduced = useReducedMotion();
  const [cached, setCached] = useState<CachedRun | null>(() => getCachedRun(key));
  const [rules, setRules] = useState<{ crimeId: string; data: CrimeRules } | null>(null);
  const [localTimeline, setLocalTimeline] = useState(false);
  const [selection, setSelection] = useState<number | null>(null);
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

  const pairs = active?.corroboration ?? [];
  const closure = active?.closure;
  const selectedPair = selection !== null ? pairs[selection] ?? null : null;
  const materials = new Map(active?.materials.map((material) => [material.material_id, material]) ?? []);
  const currentRules = rules?.crimeId === workspace.crimeId ? rules?.data : null;
  const elementOf = (id: string) => currentRules?.elements.find((element) => element.element_id === id);
  const selectedElement = selectedPair ? elementOf(selectedPair.element_id) : undefined;

  // Group by 要件 so the same material pair under two elements reads as two distinct questions.
  const groups: { elementId: string; items: { pair: CorroborationPair; index: number }[] }[] = [];
  pairs.forEach((pair, index) => {
    const group = groups.find((item) => item.elementId === pair.element_id);
    if (group) group.items.push({ pair, index });
    else groups.push({ elementId: pair.element_id, items: [{ pair, index }] });
  });

  function changeView(value: string) {
    setSelection(null);
    setLocalTimeline(value === "timeline");
    onTimelineChange?.(value === "timeline");
  }

  const elementCounts = closure?.element_counts ?? {};
  const countLines = Object.entries(elementCounts).map(([state, count]) => `${STATE_LABEL[state] ?? state} ${count}`).join(" · ");
  const label = (id: string) => {
    const material = materials.get(id);
    return material ? `${material.doc_type} · ${id}` : id;
  };

  return <div className="wb-page">
    <PageIntro title="印证核验" actions={active && <button className="wb-button-quiet" onClick={() => setSummaryOpen(true)}>本轮核验信息<ChevronRight size={16} /></button>} />

    {active && <div className="wb-statusline" aria-label="本轮核验状态">
      <span className="inline-flex items-center gap-2" data-tone={active.status === "done" ? undefined : "active"}><span className="wb-dot" /><strong>{runStatusSentence(active.status, active.completion_status)}</strong></span>
      {active.mock && <><span className="wb-statusline-sep" /><span>Mock 演示</span></>}
      <span className="wb-statusline-sep" /><span>待核 {active.pending_review.length} 项</span>
    </div>}

    <div className="wb-toolbar">
      <SegmentedControl value={isTimeline ? "timeline" : "pairs"} onChange={changeView} label="核验内容" options={[
        { value: "pairs", label: "印证关系", ...(active ? { count: pairs.length } : {}) },
        { value: "timeline", label: "时间线" },
      ]} />
    </div>

    {!isTimeline && !active && <div className="wb-card flex-1 flex"><EmptyState icon={<FileSearch size={25} />} title="先完成一轮案件审查" description="本轮的候选印证关系与材料原文会汇集在这里。" /></div>}

    {!isTimeline && active && <section className="wb-panel" aria-label="印证关系列表">
      {pairs.length ? <>
        <div className="wb-panel-head"><h2>候选印证关系</h2><span className="text-[12px] text-[var(--wb-secondary)]">按要件分组 · {groups.length} 个要件</span></div>
        <div className="px-5 pt-4"><Notice>以下均为共享实体筛出的候选关联：语义是否相互支持、来源是否独立都未自动认定，需对照原文核验。仅在来源不独立、表述方向相反或金额无法解析时单独标注。</Notice></div>
        <div className="wb-panel-body pb-3">
          {groups.map((group, groupIndex) => {
            const element = elementOf(group.elementId);
            return <div key={group.elementId}>
              <h3 className="wb-group-title m-0">{element?.desc ?? group.elementId}<span>{group.items.length} 对</span></h3>
              {group.items.map(({ pair, index }, itemIndex) => {
                const flags = pairFlags(pair);
                return <motion.button key={`${pair.element_id}:${pair.material_a}:${pair.material_b}:${index}`} type="button" className="wb-row" onClick={() => setSelection(index)}
                  initial={{ opacity: 0, y: reduced ? 0 : 4 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: reduced ? .1 : .2, delay: reduced ? 0 : Math.min((groupIndex * 3 + itemIndex) * .03, .3) }}>
                  <div className="min-w-0">
                    <p className="text-[14px] leading-6 font-medium m-0 break-words">{label(pair.material_a)}<span className="mx-2 text-[var(--wb-secondary)]" aria-label="与">⇄</span>{label(pair.material_b)}</p>
                    {(!!pair.shared_entities.length || !!flags.length) && <div className="wb-chips">
                      {pair.shared_entities.map((entity) => <span key={entity} className="wb-chip">{entity}</span>)}
                      {flags.map((flag) => <span key={flag} className="wb-tag" data-tone="warn">{flag}</span>)}
                    </div>}
                  </div>
                  <ChevronRight size={18} className="wb-row-chevron" />
                </motion.button>;
              })}
            </div>;
          })}
        </div>
      </> : <EmptyState icon={<GitBranch size={25} />} title="本轮没有符合条件的印证对" description="这不代表材料之间没有联系，可在案件审查页核对结论，或查看时间线。" />}
    </section>}

    <div className={isTimeline ? "flex flex-col min-h-0 flex-1" : "hidden"}><TimelineView workspace={workspace} embedded /></div>

    <DetailSheet open={selectedPair !== null} onClose={() => setSelection(null)} title="材料原文对照">
      {selectedPair && <div className="space-y-6">
        <section className="space-y-2">
          <p className="wb-muted m-0">要件</p>
          <p className="text-[16px] font-medium leading-7 m-0">{selectedElement?.desc ?? selectedPair.element_id}</p>
          {selectedElement?.law_basis && <p className="wb-muted m-0">规则参考：{selectedElement.law_basis}</p>}
        </section>
        {!!selectedPair.shared_entities.length && <section className="space-y-2"><p className="wb-muted m-0">共享检索锚点（未核实，已在原文中标出）</p><div className="wb-chips mt-0">{selectedPair.shared_entities.map((entity) => <span key={entity} className="wb-chip">{entity}</span>)}</div></section>}
        <div className="wb-pair-cols">
          {[selectedPair.material_a, selectedPair.material_b].map((id) => <MaterialText key={id} id={id} material={materials.get(id)} entities={selectedPair.shared_entities} />)}
        </div>
        <dl className="grid gap-3 text-sm sm:grid-cols-2 border-t border-[var(--wb-border)] pt-5">
          <div><dt className="wb-muted">语义支持</dt><dd className="mt-1">{supportLabel(selectedPair.support_status)}</dd></div>
          <div><dt className="wb-muted">来源文档</dt><dd className="mt-1">{relationshipLabel(selectedPair.source_relationship)}{selectedPair.source_independence === "not_independent" || (selectedPair.source_independence !== "unknown" && !/独立性/.test(relationshipLabel(selectedPair.source_relationship))) ? ` · ${independenceLabel(selectedPair.source_independence)}` : ""}</dd></div>
          <div><dt className="wb-muted">表述方向</dt><dd className="mt-1">{POLARITY_LABEL[selectedPair.polarity_hint ?? ""] ?? "未返回"}</dd></div>
          <div><dt className="wb-muted">金额比对</dt><dd className="mt-1">{AMOUNT_LABEL[selectedPair.amount_normalization_status ?? ""] ?? "未返回"}</dd></div>
          {!!selectedPair.builder_fact_ids?.length && <div className="sm:col-span-2"><dt className="wb-muted">关联事实</dt><dd className="mt-1"><code>{selectedPair.builder_fact_ids.join("、")}</code></dd></div>}
          {!!(selectedPair.verbatim_witness_ids_a?.length || selectedPair.verbatim_witness_ids_b?.length) && <div className="sm:col-span-2"><dt className="wb-muted">逐字见证</dt><dd className="mt-1"><code>{[...(selectedPair.verbatim_witness_ids_a ?? []), ...(selectedPair.verbatim_witness_ids_b ?? [])].join("、")}</code></dd></div>}
        </dl>
        <p className="wb-muted">共享实体、文书类型和表述方向只用于筛选候选，不证明事实相互支持；不同来源文档也不自动证明来源独立。</p>
      </div>}
    </DetailSheet>

    <DetailSheet open={summaryOpen} onClose={() => setSummaryOpen(false)} title="本轮核验信息">
      {active && <div className="space-y-6"><div className="wb-metrics"><div className="wb-metric"><strong>{closure?.total_elements ?? active.coverage.length}</strong><span>返回的要件状态数</span></div><div className="wb-metric"><strong>{pairs.length}</strong><span>候选关联</span></div><div className="wb-metric"><strong>{active.pending_review.length}</strong><span>待核事项</span></div></div>
        {closure && <section className="space-y-3"><h3 className="wb-section-title">要件状态描述统计</h3><p className="wb-detail-copy">已评估状态数 {closure.assessed_elements ?? "未返回"} · 待复核状态引用 {closure.review_elements?.length ?? 0}</p><p className="wb-detail-copy">{countLines || "未返回状态计数"}</p><p className="wb-muted">这里只展示规则状态的描述性计数，不计算证明链闭合度，也不代表证明充分或排除合理怀疑。</p>{!!closure.review_elements?.length && <p className="wb-detail-copy">待复核状态引用：{closure.review_elements.map((ref) => { const m = ref.match(/^(.*?)\(([^)]+)\)$/); const id = m ? m[1] : ref; const state = m ? STATE_LABEL[m[2]] ?? m[2] : ""; return `${elementOf(id)?.desc ?? id}${state ? ` · ${state}` : ""}`; }).join("；")}</p>}</section>}
        <section className="space-y-3"><h3 className="wb-section-title">结果来源</h3><p className="wb-detail-copy">{active.mock === true ? "Mock 演示结果" : active.mock === false ? "模型案审结果" : "运行模式未知"}，材料应与同一轮案审快照对应。</p><code className="wb-muted">{active.runId}</code></section>
      </div>}
    </DetailSheet>
  </div>;
}
