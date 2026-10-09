import { useEffect, useMemo, useState } from "react";
import {
  Banknote,
  CalendarDays,
  ChevronRight,
} from "lucide-react";
import { DetailSheet, EmptyState, MaterialSource, Notice, PageIntro } from "./workbench-ui";

const DATE_STATUS_LABEL: Record<string, string> = { source_date: "原文日期", year_inferred: "年份推定", year_unknown: "年份未知" };
const MATCH_STATUS_LABEL: Record<string, string> = { source_sentence: "摘自日期所在句", date_only_ambiguous_multiple_dates: "同句含多个日期，只保留日期本身" };
import { WorkbenchSelect } from "@/components/ui/workbench-select";
import {
  Timeline,
  TimelineContent,
  TimelineDot,
  TimelineHeading,
  TimelineItem,
  TimelineLine,
} from "@/components/ui/timeline";

import { getCachedRun, subscribeRunCache } from "@/lib/runCache";
import { fetchWorkspaceMaterials, workspaceKey, type Material, type RunTimelineEvent, type WorkspaceRef } from "@/api";

/* 案审完成后优先使用后端时间线；未案审时从材料生成日期预览。 */

interface TimelineEvent {
  date: string | null;
  dateText: string;
  datePrecision?: string;
  dateStatus?: string;
  yearInferredFrom?: string | null;
  sortKey: number | null;
  material_id: string;
  doc_type: string;
  text: string;         // 包含日期的句子
  amounts: string[];
  amountSource: "exact_yuan" | "source_text";
  amountStatus?: string;
  amountOmittedCount?: number | null;
  kind?: string;
  significance?: string;
  dateInferred?: boolean;
  eventMatchStatus?: string;
  conflictAssociationStatus?: string;
  significanceBasis?: string;
}

/* 本地预览只保留可见原文，不把日期补成首日，也不把金额转成浮点数。 */
const DATE_RE = /(\d{4})年(?:(\d{1,2})月(?:(\d{1,2})日)?)?/g;
const AMOUNT_RE = /(\d[\d,]*(?:\.\d+)?)\s*(万元|元)/g;
const FUND_AMOUNT_RE = /(\d[\d,]*(?:\.\d+)?)\s*(万|亿)?余?元/g;

function dateSortKey(date: string | null): number | null {
  if (!date) return null;
  const match = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(date);
  if (!match) return null;
  return Number(`${match[1]}${match[2] ?? "00"}${match[3] ?? "00"}`);
}

function normalizedDecimal(value: bigint, scale: number): string {
  const negative = value < 0n;
  const digits = (negative ? -value : value).toString().padStart(scale + 1, "0");
  const whole = scale ? digits.slice(0, -scale) : digits;
  const fraction = scale ? digits.slice(-scale).replace(/0+$/, "") : "";
  return `${negative ? "-" : ""}${whole}${fraction ? `.${fraction}` : ""}`;
}

function decimalParts(value: string): { units: bigint; scale: number } | null {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!match) return null;
  const fraction = match[3] ?? "";
  const units = BigInt(`${match[2]}${fraction}`) * (match[1] === "-" ? -1n : 1n);
  return { units, scale: fraction.length };
}

function exactYuanFromText(number: string, unit: string): { units: bigint; scale: number } | null {
  const normalized = number.replace(/,/g, "");
  if (normalized.length > 96) return null;
  const parts = decimalParts(normalized);
  if (!parts) return null;
  const multiplier = unit === "亿" ? 100000000n : unit === "万" || unit === "万元" ? 10000n : 1n;
  return { units: parts.units * multiplier, scale: parts.scale };
}

function addExactDecimals(values: { units: bigint; scale: number }[]): string {
  if (!values.length) return "0";
  const scale = Math.max(...values.map((value) => value.scale));
  const total = values.reduce(
    (sum, value) => sum + value.units * 10n ** BigInt(scale - value.scale), 0n,
  );
  return normalizedDecimal(total, scale);
}

function subtractExactDecimals(left: string, right: string): string {
  const a = decimalParts(left);
  const b = decimalParts(right);
  if (!a || !b) return "0";
  const scale = Math.max(a.scale, b.scale);
  return normalizedDecimal(
    a.units * 10n ** BigInt(scale - a.scale) - b.units * 10n ** BigInt(scale - b.scale),
    scale,
  );
}

function formatYuan(value: string): string {
  const [whole, fraction] = value.split(".");
  const negative = whole.startsWith("-");
  const digits = negative ? whole.slice(1) : whole;
  const grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${negative ? "-" : ""}${grouped}${fraction === undefined ? "" : `.${fraction}`} 元`;
}

function datePrecisionLabel(value?: string): string {
  if (value === "year") return "精度：年";
  if (value === "month") return "精度：月";
  if (value === "day") return "精度：日";
  return value ? `日期状态：${value}` : "日期精度未返回";
}

function amountStatusLabel(value?: string): string {
  const labels: Record<string, string> = {
    exact_decimal_strings: "精确 Decimal 字符串",
    no_amount_text: "原文未检出金额",
    not_assessed_ambiguous_date_mapping: "多日期片段无法安全归属金额",
    unparsed_amount: "存在无法完整解析的金额",
    too_many_amounts_unparsed: "金额数量超出解析上限",
    source_text_only: "本地预览保留原文金额文本",
  };
  return labels[value ?? ""] ?? value ?? "金额状态未返回";
}

function extractEvents(materials: Material[]): TimelineEvent[] {
  const events: TimelineEvent[] = [];
  for (const m of materials) {
    // 按句号/分号切句
    const sentences = m.text.split(/[。；;]/);
    for (const sent of sentences) {
      const dates = [...sent.matchAll(DATE_RE)];
      if (!dates.length) continue;
      for (const dm of dates) {
      const [, y, mo, d] = dm;
        const date = mo
          ? d ? `${y}-${mo.padStart(2, "0")}-${d.padStart(2, "0")}` : `${y}-${mo.padStart(2, "0")}`
          : y;
        const precision = mo ? d ? "day" : "month" : "year";
        const amounts = [...sent.matchAll(AMOUNT_RE)].map(([, number, unit]) => `${number}${unit}`);
        events.push({
          date,
          dateText: dm[0],
          datePrecision: precision,
          dateStatus: "source_date",
          sortKey: dateSortKey(date),
          material_id: m.material_id,
          doc_type: m.doc_type,
          text: sent.trim(),
          amounts,
          amountSource: "source_text",
          amountStatus: "source_text_only",
        });
      }
    }
  }
  return events.sort((a, b) => (a.sortKey ?? Number.POSITIVE_INFINITY) - (b.sortKey ?? Number.POSITIVE_INFINITY));
}

export function TimelineView({ workspace, embedded = false }: { workspace: WorkspaceRef; embedded?: boolean }) {
  const [materials, setMaterials] = useState<Material[]>([]);
  const [backendEvents, setBackendEvents] = useState<RunTimelineEvent[]>([]);
  const [backendTimelineReady, setBackendTimelineReady] = useState(false);
  const [filter, setFilter] = useState<string>("all");
  const [selectedEvent, setSelectedEvent] = useState<TimelineEvent | null>(null);
  const [fundsOpen, setFundsOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  /* 缓存版本号：常驻挂载后案审完成写入缓存时 bump，驱动红标/材料重算 */
  const [cacheVer, setCacheVer] = useState(0);
  useEffect(() => subscribeRunCache(() => setCacheVer((v) => v + 1)), []);
  /* 红标只采用服务端明确标注的材料关联，不把整份被引用材料的所有事件都解释为冲突。 */
  const redMats = useMemo(() => {
    const cached = getCachedRun(workspaceKey(workspace));
    const reds = new Set<string>();
    if (!cached) return reds;
    for (const event of cached.timeline) {
      if (event.conflict_association_status === "material_link_only") reds.add(event.material_id);
    }
    return reds;
  }, [workspace.kind, workspace.id, cacheVer]);

  useEffect(() => {
    let active = true;
    setSelectedEvent(null);
    setFilter("all");
    setFundsOpen(false);
    setLoadError("");
    const cached = getCachedRun(workspaceKey(workspace));
    if (cached) {
      setMaterials(cached.materials);
      setBackendEvents(cached.timeline);
      setBackendTimelineReady(cached.status === "done");
      setLoading(false);
    } else {
      setMaterials([]);
      setBackendEvents([]);
      setBackendTimelineReady(false);
      setLoading(true);
      fetchWorkspaceMaterials(workspace).then((items) => {
        if (active) setMaterials(items);
      }).catch((error) => {
        if (active) setLoadError(error instanceof Error ? error.message : String(error));
      }).finally(() => { if (active) setLoading(false); });
    }
    return () => { active = false; };
  }, [workspace.kind, workspace.id, cacheVer]);

  const events = useMemo(() => {
    if (!backendTimelineReady) return extractEvents(materials);
    const docTypes = new Map(materials.map((material) => [material.material_id, material.doc_type]));
    return backendEvents.map((event) => ({
      date: event.date,
      dateText: event.date_text ?? event.date ?? "",
      datePrecision: event.date_precision,
      dateStatus: event.date_status,
      yearInferredFrom: event.year_inferred_from,
      sortKey: dateSortKey(event.date),
      material_id: event.material_id,
      doc_type: docTypes.get(event.material_id) ?? "材料",
      text: event.quoted_text,
      amounts: event.amounts ?? [],
      amountSource: "exact_yuan" as const,
      amountStatus: event.amount_status,
      amountOmittedCount: event.amount_omitted_count,
      kind: event.kind,
      significance: event.significance,
      dateInferred: event.date_inferred,
      eventMatchStatus: event.event_match_status,
      conflictAssociationStatus: event.conflict_association_status,
      significanceBasis: event.significance_basis,
    })).sort((a, b) => (a.sortKey ?? Number.POSITIVE_INFINITY) - (b.sortKey ?? Number.POSITIVE_INFINITY));
  }, [backendEvents, backendTimelineReady, materials]);
  const docTypes = useMemo(() => {
    const set = new Set(events.map(e => e.doc_type));
    return ["all", ...Array.from(set)];
  }, [events]);

  const filtered = useMemo(() =>
    filter === "all" ? events : events.filter(e => e.doc_type === filter),
  [events, filter]);

  /* 本地关键词分类估算；金额使用整数十进制运算，展示结果仍需逐项核对原文。 */
  const fund = useMemo(() => {
    const inflowValues: { units: bigint; scale: number }[] = [];
    const outflowValues: { units: bigint; scale: number }[] = [];
    let nIn = 0, nOut = 0;
    const IN_KW = /入账|收到|汇款|转入|缴纳|收取|吸收|充值|贷方|集资|投资款/;
    const OUT_KW = /转出|支出|支付|取出|取现|提现|兑付|还本|付息|返利|借方|转至/;
    const SKIP_KW = /注册资本|冻结|余额|合同金额/;
    for (const m of materials) {
      if (m.doc_type !== "银行流水" && m.doc_type !== "司法审计报告") continue;
      for (const sent of m.text.split(/[。；]/)) {
        for (const cl of sent.split(/[，、]/)) {
          if (SKIP_KW.test(cl)) continue;
          const amounts = [...cl.matchAll(FUND_AMOUNT_RE)]
            .map(([, number, unit]) => exactYuanFromText(number, unit ?? "元"))
            .filter((amount): amount is { units: bigint; scale: number } => Boolean(amount))
            .filter((amount) => amount.units >= 10000n * 10n ** BigInt(amount.scale));
          if (!amounts.length) continue;
          if (IN_KW.test(cl) && !OUT_KW.test(cl)) {
            inflowValues.push(...amounts);
            nIn++;
          } else if (OUT_KW.test(cl)) {
            outflowValues.push(...amounts);
            nOut++;
          }
        }
      }
    }
    const inflow = addExactDecimals(inflowValues);
    const outflow = addExactDecimals(outflowValues);
    return { inflow, outflow, net: subtractExactDecimals(inflow, outflow), count: nIn + nOut };
  }, [materials]);
  const selectedMaterial = selectedEvent
    ? materials.find((material) => material.material_id === selectedEvent.material_id)
    : null;
  const sourceMaterials = materials.filter((material) => material.doc_type === "银行流水" || material.doc_type === "司法审计报告");

  return (
    <div className="wb-page">
      {!embedded && <PageIntro title="时间线" />}
      <div className="wb-toolbar">
        <div className="flex items-center gap-3 flex-wrap">
          <span className="text-sm font-medium">{events.length} 个时间节点</span>
          {!backendTimelineReady && <span className="wb-tag" data-tone="warn">本地日期预览 · 需人工核对</span>}
          {redMats.size > 0 && <span className="wb-tag" data-tone="accent">{redMats.size} 份材料被冲突结论引用（仅材料关联）</span>}
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          {fund.count > 0 && (
            <button type="button" className="wb-button-quiet" onClick={() => setFundsOpen(true)}>
              <Banknote size={17} /> 资金估算 <ChevronRight size={15} />
            </button>
          )}
          <WorkbenchSelect ariaLabel="按材料类型筛选时间线" size="compact" value={filter} onValueChange={setFilter}
            options={docTypes.map((type) => ({ value: type, label: type === "all" ? "全部材料" : type }))} />
        </div>
      </div>

      <section className="wb-card flex-1 min-h-0 overflow-y-auto" aria-label="案件时间线">
        {loading ? (
          <EmptyState icon={<CalendarDays size={28} />} title="正在读取材料…" />
        ) : loadError ? (
          <div role="alert"><Notice tone="warn">{loadError}</Notice></div>
        ) : !filtered.length ? (
          <EmptyState icon={<CalendarDays size={28} />} title="暂无时间节点" description={filter === "all" ? "当前材料中没有可提取的日期事件。" : "此类材料没有日期事件，可切换其他类型。"} />
        ) : (
          <Timeline positions="left" aria-label="按日期排列的案件事件">
            {filtered.map((event, index) => {
              const isConflict = event.conflictAssociationStatus === "material_link_only";
              const dateLabel = event.date ?? "年份未能确认";
              return (
                <TimelineItem key={`${event.material_id}-${event.date}-${index}`} className="gap-x-4 text-foreground">
                  <TimelineHeading aria-level={3} className="mr-0 min-w-0 overflow-visible whitespace-normal line-clamp-none text-foreground">
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-[15px] tabular-nums">{dateLabel}</span>
                      {event.dateText && event.dateText !== event.date && <span className="wb-muted">原文日期：{event.dateText}</span>}
                      {isConflict && <span className="wb-tag" data-tone="accent">材料被冲突结论引用</span>}
                      {event.dateInferred && <span className="wb-tag" data-tone="warn">年份推定</span>}
                    </span>
                  </TimelineHeading>
                  <TimelineDot status={isConflict ? "error" : "default"} aria-hidden="true" className={isConflict ? "" : "text-muted-foreground/60"} />
                  {index < filtered.length - 1 && <TimelineLine aria-hidden="true" className="min-h-0 w-px border-0 bg-border" />}
                  <TimelineContent className={`mr-0 min-w-0 w-full ${index === filtered.length - 1 ? "pb-0" : "pb-6"}`}>
                    <button type="button" className="wb-list-row !items-start !py-2 !border-0 rounded-lg" onClick={() => setSelectedEvent(event)} aria-label={`${dateLabel}，${event.doc_type}，查看原文`}>
                      <span className="flex-1 min-w-0">
                        <span className="block text-[15px] leading-7 line-clamp-2">{event.text}</span>
                        <span className="block mt-1 text-xs text-muted-foreground">{event.doc_type}</span>
                      </span>
                      <ChevronRight aria-hidden="true" size={18} className="shrink-0 mt-1 text-muted-foreground" />
                    </button>
                  </TimelineContent>
                </TimelineItem>
              );
            })}
          </Timeline>
        )}
      </section>

      <DetailSheet open={selectedEvent !== null} onClose={() => setSelectedEvent(null)} title="时间节点原文">
        {selectedEvent && <div className="space-y-6">
          <div>
            <p className="text-2xl font-semibold tracking-tight tabular-nums">{selectedEvent.date ?? "年份未能确认"}</p>
            <p className="wb-muted mt-2">原文日期：{selectedEvent.dateText || "未返回"} · {datePrecisionLabel(selectedEvent.datePrecision)}</p>
            <div className="mt-3 flex items-center gap-2 flex-wrap">
              <span className="wb-badge">{selectedEvent.doc_type}</span>
              {selectedEvent.kind && <span className="wb-badge">{selectedEvent.kind}</span>}
              {selectedEvent.dateStatus && <span className="wb-badge">{DATE_STATUS_LABEL[selectedEvent.dateStatus] ?? "日期状态待核"}</span>}
              {selectedEvent.dateInferred && <span className="wb-tag" data-tone="warn">年份推定，需核对</span>}
              {selectedEvent.yearInferredFrom && <span className="wb-muted">推定依据原文：{selectedEvent.yearInferredFrom}</span>}
              {!backendTimelineReady && <span className="wb-badge">本地预览，日期事件需人工确认</span>}
            </div>
          </div>
          <section>
            <h3 className="wb-section-title">事件摘录</h3>
            <blockquote className="wb-detail-copy mt-3 border-l-2 border-[var(--wb-accent)] pl-4">{selectedEvent.text}</blockquote>
            {selectedEvent.eventMatchStatus && <p className="wb-muted mt-3">摘录方式：{MATCH_STATUS_LABEL[selectedEvent.eventMatchStatus] ?? "待核"}</p>}
          </section>
          <section className="space-y-2"><h3 className="wb-section-title">金额文本</h3><p className="wb-muted">金额状态：{amountStatusLabel(selectedEvent.amountStatus)}</p>{selectedEvent.amounts.length > 0 && <p className="wb-detail-copy">{selectedEvent.amountSource === "exact_yuan" ? `精确 Decimal 金额：${selectedEvent.amounts.map(formatYuan).join("、")}` : `原文金额文本（预览线索）：${selectedEvent.amounts.join("、")}`}</p>}{(selectedEvent.amountOmittedCount ?? 0) > 0 && <p className="wb-muted">有 {selectedEvent.amountOmittedCount} 处金额未纳入返回列表。</p>}</section>
          {selectedEvent.conflictAssociationStatus === "material_link_only" && <p className="wb-muted">冲突标记仅表示这份材料被冲突结论引用，不表示本时间节点本身存在冲突。</p>}
          <section>
            <h3 className="wb-section-title">来源材料</h3>
            <p className="mt-2 mb-2 text-xs text-muted-foreground">{selectedEvent.material_id} · {selectedEvent.doc_type}</p>
            <MaterialSource material={selectedMaterial} />
            <p className="wb-detail-copy whitespace-pre-wrap">{selectedMaterial?.text ?? "当前缓存没有这份材料全文，请重新读取卷宗。"}</p>
          </section>
        </div>}
      </DetailSheet>
      <DetailSheet open={fundsOpen} onClose={() => setFundsOpen(false)} title="资金摘要">
        <p className="wb-muted mb-6">本地关键词规则形成的估算值，仅供定位材料线索，需逐项回看原文；不表示实际收支或认定金额。</p>
        <dl className="divide-y divide-border">
          {[
            ["估算流入", formatYuan(fund.inflow)],
            ["估算流出", formatYuan(fund.outflow)],
            ["估算净差额", formatYuan(fund.net)],
            ["命中关键词的小句", `${fund.count} 处`],
          ].map(([name, value]) => <div key={name} className="flex items-center justify-between gap-4 py-4 text-sm"><dt className="text-muted-foreground">{name}</dt><dd className="text-lg font-semibold tabular-nums">{value}</dd></div>)}
        </dl>
        <details className="mt-6">
          <summary className="cursor-pointer text-sm font-medium py-2">查看统计口径</summary>
          <p className="wb-detail-copy mt-3">仅计入两类材料中含流入或流出关键词、单个金额不少于 1 万元的小句，跳过注册资本、冻结、余额、合同金额；不使用浮点数，但关键词归类仍是估算。不同材料可能记载同一笔资金，此处未做逐笔去重，不作为认定金额。</p>
        </details>
        <section className="mt-8">
          <h3 className="wb-section-title">来源材料</h3>
          {sourceMaterials.map((material) => <details key={material.material_id} className="border-b border-border py-4">
            <summary className="cursor-pointer text-sm font-medium">{material.doc_type} <span className="ml-2 text-xs text-muted-foreground">{material.material_id}</span></summary>
            <div className="mt-4"><MaterialSource material={material} /><p className="wb-detail-copy whitespace-pre-wrap">{material.text}</p></div>
          </details>)}
        </section>
      </DetailSheet>
    </div>
  );
}
