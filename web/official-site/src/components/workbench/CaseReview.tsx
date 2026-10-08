import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Check, FileText, FolderOpen, ListChecks, Play, ShieldCheck } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";

import { DetailSheet, EmptyState, PageIntro, SegmentedControl } from "@/components/workbench/workbench-ui";

import { clearRunCache, getCachedRun, setCachedRun, rememberRun, rememberedRun } from "@/lib/runCache";
import { applyRunManagementEvent, latestProgressMessage, latestRunStage, isActiveRun, retrievalWarnings as getRetrievalWarnings } from "@/lib/runManagement";
import { reviewDisplayFindings, type ReviewFinding as Finding } from "@/lib/reviewPresentation";

import {
  cancelRun,
  fetchRunHistory,
  fetchHealth,
  fetchRunMaterials,
  fetchRunTimeline,
  fetchSessionDetail,
  fetchWorkspaceMaterials,
  fetchResult,
  fetchRules,
  hasApiAccessToken,
  setApiAccessToken,
  startRun,
  streamRunEvents,
  workspaceKey,
  type AuditRecord,
  type CoverageItem,
  type Material,
  type PipelineEvent,
  type RunResult,
  type RunSummary,
  type SessionWorkspace,
  type WorkspaceRef,
} from "@/api";

/* ---- 字典 ---- */
const TYPE_ZH: Record<string, string> = {
  gap: "要件证据缺口",
  conflict: "材料间事实冲突",
  procedure: "取证程序瑕疵",
};
const SEV_ZH: Record<string, string> = { high: "高", medium: "中", low: "低" };
const STAGE_ZH: Record<string, string> = {
  builder: "构建",
  reconciler: "核对",
  auditor: "审计",
  structural_auditor: "结构审计",
  scoped_review: "语义复核",
  adjudicator: "裁决",
  coverage_review: "覆盖复核",
  checkpoint_persistence: "检查点保存",
  corroboration: "正向印证",
  run: "整案",
  transport: "事件传输",
  jev: "判断门",
  done: "完成",
};
const EVT_ZH: Record<string, string> = {
  stage_started: "开始",
  finding_intercepted: "拦截",
  finding_released: "放行",
  stage_completed: "完成",
  run_completed: "流程返回",
  builder_progress: "产出",
  review_progress: "核对进度",
  jev_review: "复核",
  jev_degraded: "降级",
  sequence_gap: "事件缺口",
  run_terminal: "服务端终态",
  run_error: "运行异常",
  stream_error: "事件流异常",
};
const VERDICT_ZH: Record<string, string> = {
  covered: "已覆盖",
  partial: "部分覆盖",
  missing: "未覆盖",
  not_applicable: "不适用",
  disputed: "存在争议",
};
const VERDICT_COLOR: Record<string, string> = {
  covered: "bg-green-600",
  partial: "bg-amber-500",
  missing: "bg-red-500",
  disputed: "bg-orange-500",
  not_applicable: "bg-zinc-400",
};
const STATUS_ZH: Record<string, string> = {
  complete: "已完成",
  unverified: "待核验",
  incomplete: "未完成",
  in_progress: "进行中",
  running: "运行中",
  queued: "排队中",
  cancelling: "正在取消",
  cancelled: "已取消",
  interrupted: "已中断",
  error: "运行失败",
  done: "已结束",
  skipped_mock: "Mock 未执行",
  not_requested: "未请求",
  not_emitted: "未产生",
  draft: "草稿",
  semantic_review_complete: "语义复核完成",
  pending: "待人工确认",
  aggregated: "规则状态已聚合",
  failed: "失败",
  unknown: "未知",
};

/* elm → 中文短语（人话，来源规则表 desc 提炼） */
/* 事件时间戳：HH:MM:SS + 距首事件的秒差（真实耗时） */
const runStartRef = { t: 0 };
function formatTs(ts: string): string {
  try { const d = new Date(ts); return d.toLocaleTimeString("zh-CN", { hour12: false }); } catch { return ""; }
}
function elapsed(ts: string): string {
  try {
    const ms = new Date(ts).getTime();
    if (!runStartRef.t) runStartRef.t = ms;
    return ((ms - runStartRef.t) / 1000).toFixed(1);
  } catch { return "?"; }
}

function elementLabel(elementId: string): string {
  const match = elementId.match(/^elm(\d+)$/);
  return match ? `要件 ${match[1]}` : elementId;
}

function statusLabel(value?: string | null): string {
  if (!value) return "状态未知";
  return STATUS_ZH[value] ?? value;
}

function corroborationEventSummary(event: PipelineEvent): string {
  const candidateCount = event.payload?.candidate_items;
  const closure = event.payload?.closure;
  const counts = closure && typeof closure === "object"
    ? (closure as Record<string, unknown>).element_counts
    : null;
  const countText = counts && typeof counts === "object"
    ? Object.entries(counts as Record<string, unknown>).map(([key, value]) => `${statusLabel(key)} ${String(value)}`).join(" · ")
    : "尚无状态计数";
  return `候选材料关联 ${typeof candidateCount === "number" ? candidateCount : "未知"} 对 · 要件状态计数：${countText}`;
}

/* D27 证据三性：类型→三性（旧缓存无 dimension 字段时按类型兜底） */
const DIMENSION_ZH: Record<string, string> = {
  legality: "合法性",
  authenticity: "客观性",
  relevance: "关联性",
};
function dimOf(type: string, dimension?: string): string {
  return (
    DIMENSION_ZH[dimension ?? ""] ??
    (type === "procedure" ? "合法性" : type === "conflict" ? "客观性" : "关联性")
  );
}

/* D27 八类法定证据审查细则（前端展示副本，来源后端 data/standards/evidence_review_rules.yaml，
   蒋老师复核后以后端为准同步）——doc_type（契约九值）→ 刑诉法第50条八类 */
const EVIDENCE_REVIEW: Record<string, { cls: string; basis: string; points: string[]; risk?: string }> = {
  讯问笔录: {
    cls: "供述和辩解", basis: "刑诉法第50条(五)、第55条、第56条、第123条",
    points: [
      "程序：讯问是否二人以上侦查人员；笔录是否有侦查人员二人签名",
      "程序：有无传唤证/拘传证等手续；到案时间记载是否完整",
      "内容：供述是否自然（有无诱供、指供痕迹）；是否如实记录辩解",
      "补强：刑诉法第55条——只有被告人供述没有其他证据的，不能认定有罪",
    ],
    risk: "签名缺失/手续不全影响供述证据能力；关键事实仅凭口供不得认定",
  },
  询问笔录: {
    cls: "被害人陈述", basis: "刑诉法第50条(四)、第56条、第61条",
    points: [
      "程序：询问是否个别进行、是否告知权利",
      "内容：陈述的时间/金额/主体等关键要素是否具体明确",
      "印证：陈述与书证（合同/流水）在时间、金额上是否一致",
    ],
    risk: "陈述与客观证据（流水/审计）时间或金额不一致 → 需核实（冲突检测重点）",
  },
  司法审计报告: {
    cls: "鉴定意见", basis: "刑诉法第50条(六)、第146条、第56条；公通字〔2025〕10号第31/33/35条",
    points: [
      "主体资质：鉴定机构资质证书、鉴定人资格（公通字10号第33条）",
      "文书：是否载明鉴定人签名、机构盖章、资质证明附随（第33条）",
      "有效期：是否在鉴定时限内（第22条：30个工作日，可约定延长）",
      "内容：鉴定事项与委托事项是否一致；依据是否明显不足",
    ],
    risk: "资质不具备→应当重新鉴定（第31条(一)）；文书缺资质证明→证据能力待定",
  },
  价格认定书: {
    cls: "鉴定意见", basis: "刑诉法第50条(六)、第146条、第56条；公通字〔2025〕10号第31/33/35条",
    points: [
      "主体资质：价格认定机构资质与人员资格",
      "文书：是否载明签名、盖章、资质证明附随",
      "内容：认定事项与委托事项是否一致；依据是否明显不足",
    ],
    risk: "资质不具备→应当重新鉴定；文书缺资质证明→证据能力待定",
  },
  合同: {
    cls: "书证", basis: "刑诉法第50条(二)、第56条；程序规定第230条",
    points: [
      "来源：调取/提取是否有相应手续（调取证据通知书/提取笔录）",
      "程序：复制件是否有原件持有人签章确认与提取说明",
      "内容：是否为原件；复印件是否与原件核对无误",
    ],
    risk: "复制件无原件持有人签章或提取说明 → 证据能力存疑",
  },
  发票: {
    cls: "书证", basis: "刑诉法第50条(二)、第56条；程序规定第230条",
    points: [
      "来源：调取/提取是否有相应手续",
      "程序：复制件是否有原件持有人签章确认",
      "内容：是否为原件；与原件核对无误",
    ],
    risk: "复制件无原件持有人签章或提取说明 → 证据能力存疑",
  },
  银行流水: {
    cls: "书证", basis: "刑诉法第50条(二)、第56条；程序规定第230条",
    points: [
      "来源：银行调取手续是否完备（调取证据通知书）",
      "内容：是否银行原件或加盖业务章的复制件",
      "关联：与供述/陈述的金额、时间是否可交叉勾稽",
    ],
    risk: "无调取手续或非盖章复制件 → 证据能力存疑",
  },
  提取笔录: {
    cls: "视听资料电子数据", basis: "刑诉法第50条(八)；两高一部电子数据规定第5、7、22、23条",
    points: [
      "完整性：是否计算完整性校验值（MD5/SHA）；原始存储介质是否封存",
      "程序：是否由二名以上侦查人员收集提取（第7条）",
      "见证：是否有见证人签名或全程录像；封存状态与启封记录",
    ],
    risk: "完整性校验值缺失或非二名侦查人员提取 → 真实性与同一性缺陷，可能被排除",
  },
  其他: {
    cls: "物证", basis: "刑诉法第50条(一)、第56条；程序规定第230条",
    points: [
      "来源：是否附提取笔录/勘验笔录，记载提取时间地点方法与提取人",
      "程序：查封扣押清单是否二名侦查人员+见证人+持有人签名",
      "保管链：是否连续完整（提取—保管—送检—鉴定各环节有无交接记录）",
    ],
    risk: "保管链断裂导致同一性无法认定（刑诉法第56条：不能补正或合理解释的应当排除）",
  },
};
function reviewTooltip(docType: string): string {
  const r = EVIDENCE_REVIEW[docType];
  if (!r) return "";
  return [
    `【${r.cls} · ${r.basis}】`,
    ...r.points.map((p) => `· ${p}`),
    r.risk ? `⚠ 主要风险：${r.risk}` : "",
  ].filter(Boolean).join("\n");
}

const SEV_COLOR: Record<string, string> = {
  high: "#dc2626",
  medium: "#d97706",
  low: "#16a34a",
};

/* 卡片身份键：去空白取前 12 字——放行事件的 statement_head 是结论前缀，
   跑完前后同一条结论算出同 key，React 原地换状态不重建卡片 */
const norm = (s: string) => s.replace(/[\s…]/g, "").slice(0, 12);

function eventReviewTypes(event: PipelineEvent): string[] {
  const basis = event.payload?.review_basis as { evidence_types?: unknown } | undefined;
  return Array.isArray(basis?.evidence_types) ? basis.evidence_types.map(String) : [];
}

function isDuplicatePipelineEvent(savedEvents: PipelineEvent[], event: PipelineEvent): boolean {
  if (event.transport_id) return savedEvents.some((saved) => saved.transport_id === event.transport_id);
  if (event.seq === undefined) return false;
  return savedEvents.some((saved) => !saved.transport_id && saved.seq === event.seq);
}

export function CaseReview({ workspace }: { workspace: WorkspaceRef }) {
  const reduceMotion = useReducedMotion();
  const [sheet, setSheet] = useState<"materials" | "process" | "coverage" | "finding" | "history" | null>(null);
  const [selectedFinding, setSelectedFinding] = useState<Finding | null>(null);
  const [mockEnabled, setMockEnabled] = useState(true);
  const [apiTokenInput, setApiTokenInput] = useState("");
  const [apiTokenConfigured, setApiTokenConfigured] = useState(() => hasApiAccessToken());
  const [authVersion, setAuthVersion] = useState(0);
  const [resultMock, setResultMock] = useState<boolean | null>(null);
  const [realModelsReady, setRealModelsReady] = useState(false);
  const [healthMessage, setHealthMessage] = useState("正在读取服务模式…");
  const [running, setRunning] = useState(false);
  const selectedRunRef = useRef<string | null>(null);
  const [history, setHistory] = useState<RunSummary[]>([]);
  const [historyError, setHistoryError] = useState("");
  const [historyLoading, setHistoryLoading] = useState(false);
  const [cancelBusy, setCancelBusy] = useState(false);
  const [clockNow, setClockNow] = useState(Date.now());
  /* 当前目录只驱动运行前待审列表，不能给历史候选自动分配法律依据。 */
  const [ruleElms, setRuleElms] = useState<{ id: string; label: string }[]>([]);
  useEffect(() => {
    let active = true;
    setRuleElms([]);
    fetchRules(workspace.crimeId || "crime224")
      .then((rules) => {
        if (!active) return;
        setRuleElms(rules.elements.map((e) => ({ id: e.element_id, label: e.desc || elementLabel(e.element_id) })));
      })
      .catch(() => { if (active) setRuleElms([]); });
    return () => { active = false; };
  }, [workspace.crimeId, authVersion]);
  const [events, setEvents] = useState<PipelineEvent[]>([]);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [coverage, setCoverage] = useState<CoverageItem[]>([]);
  const [record, setRecord] = useState<AuditRecord | null>(null);
  const [runResult, setRunResult] = useState<RunResult | null>(null);
  const [loadError, setLoadError] = useState("");
  const [materials, setMaterials] = useState<Material[]>([]);
  const [filter, setFilter] = useState("");
  const [tab, setTab] = useState("all");
  const [highlight, setHighlight] = useState("");
  /* 流式结论占位卡：finding_released 事件实时驱动（AgentB 建议，答辩演示多智能体观感） */
  const [liveFindings, setLiveFindings] = useState<
    { seq: number; type: string; head: string }[]
  >([]);
  const matRefs = useRef<Map<string, HTMLElement>>(new Map());
  const streamRef = useRef<AbortController | null>(null);
  const restoreStreamRef = useRef<AbortController | null>(null);
  const restorationRef = useRef(0);
  const eventsRef = useRef<PipelineEvent[]>([]);
  /* 回放节奏器：Mock 复放后端毫秒级吐完，按 180ms/条放行才有"逐条浮现"观感；真实跑事件天然稀疏，不受影响 */
  const queueRef = useRef<PipelineEvent[]>([]);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    const onAuthUpdated = (event: Event) => {
      const configured = (event as CustomEvent<{ configured?: boolean }>).detail?.configured;
      setApiTokenConfigured(configured ?? hasApiAccessToken());
      setApiTokenInput("");
      streamRef.current?.abort();
      streamRef.current = null;
      restoreStreamRef.current?.abort();
      restoreStreamRef.current = null;
      restorationRef.current += 1;
      clearPacer();
      clearRunCache();
      eventsRef.current = [];
      setRunning(false);
      setEvents([]);
      setFindings([]);
      setCoverage([]);
      setRecord(null);
      setRunResult(null);
      setResultMock(null);
      setLiveFindings([]);
      setMaterials([]);
      setLoadError("");
      setRealModelsReady(false);
      setHealthMessage("正在重新读取服务配置状态。");
      setSelectedFinding(null);
      setSheet(null);
      setHighlight("");
      setAuthVersion((version) => version + 1);
    };
    window.addEventListener("yinzheng:api-auth-updated", onAuthUpdated);
    return () => window.removeEventListener("yinzheng:api-auth-updated", onAuthUpdated);
  }, []);

  useEffect(() => {
    let active = true;
    fetchHealth().then((health) => {
      if (!active) return;
      const readiness = health.model_readiness;
      const ready = typeof readiness?.review_ready_for_real === "boolean"
        ? readiness.review_ready_for_real
        : ["builder", "auditor"].every((role) => health.models?.[role] === true);
      const documentReady = readiness?.document_ready;
      setRealModelsReady(ready);
      setHealthMessage(`${ready
        ? "Builder 与 Auditor 案审角色已配置。"
        : "Builder 或 Auditor 案审角色未配置，当前只能使用 Mock。"} 文书角色${documentReady === true ? "已配置" : documentReady === false ? "未配置" : "状态未知"}，仅在生成文书时单独检查。`);
    }).catch(() => {
      if (active) {
        setRealModelsReady(false);
        setHealthMessage("无法读取服务状态，暂不能确认真实模型是否可用。");
      }
    });
    return () => { active = false; };
  }, [authVersion]);

  function clearPacer() {
    if (timerRef.current != null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    queueRef.current = [];
  }

  function applyEvent(e: PipelineEvent) {
    if (isDuplicatePipelineEvent(eventsRef.current, e)) return;
    eventsRef.current = [...eventsRef.current, e];
    setRunResult((previous) => applyRunManagementEvent(previous, e));
    setEvents((prev) => [...prev, e]);
    if (e.event_type === "sequence_gap") {
      const gap = e.payload as RunResult["seq_gaps"][number] | undefined;
      setRunResult((prev) => prev ? {
        ...prev,
        seq_gaps: [...prev.seq_gaps, gap ?? {}],
      } : prev);
    }
    if (e.event_type === "finding_released") {
      setLiveFindings((prev) => [
        ...prev,
        {
          seq: e.seq ?? -1,
          type: (e.payload?.type as string) ?? "gap",
          head: (e.payload?.statement_head as string) ?? e.message ?? "",
        },
      ]);
    }
    /* 不强制拉滚动条：新事件只在下方追加，滚动位置归用户（与审查结论区一致） */
  }

  function applyResult(result: RunResult) {
    setRunResult(result);
    if (result.run_id) rememberRun(workspaceKey(workspace), result.run_id);
    setFindings(reviewDisplayFindings(result));
    setCoverage(result.coverage);
    setRecord(result.record);
    setResultMock(result.mock);
  }

  function cacheResult(
    result: RunResult,
    runId: string,
    runWorkspaceKey: string,
    runEvents: PipelineEvent[],
    timeline: Awaited<ReturnType<typeof fetchRunTimeline>>,
    runMaterials: Material[],
  ) {
    const gaps = runEvents
      .filter((event) => event.event_type === "sequence_gap")
      .map((event) => (event.payload ?? {}) as RunResult["seq_gaps"][number]);
    const completeResult = { ...result, run_id: runId, seq_gaps: gaps };
    applyResult(completeResult);
    setMaterials(runMaterials);
    setCachedRun({
      ...completeResult,
      runId,
      workspaceKey: runWorkspaceKey,
      events: runEvents,
      timeline,
      materials: runMaterials,
      timestamp: Date.now(),
    });
  }

  function enqueue(e: PipelineEvent, isCurrent: () => boolean) {
    if (!isCurrent()) return;
    queueRef.current.push(e);
    if (timerRef.current == null) {
      timerRef.current = window.setInterval(() => {
        if (!isCurrent()) {
          clearPacer();
          return;
        }
        const next = queueRef.current.shift();
        if (next) applyEvent(next);
        else {
          window.clearInterval(timerRef.current!);
          timerRef.current = null;
        }
      }, 180);
    }
  }

  const activeWorkspaceKey = workspaceKey(workspace);
  const workspaceKeyRef = useRef(activeWorkspaceKey);
  workspaceKeyRef.current = activeWorkspaceKey;

  /* 切换卷宗时按唯一工作区恢复；匿名会话凭口令从后端取材料和最近一次结果。 */
  useEffect(() => {
    let active = true;
    const restorationVersion = ++restorationRef.current;
    const canRestore = () => active && restorationRef.current === restorationVersion;
    streamRef.current?.abort();
    streamRef.current = null;
    restoreStreamRef.current?.abort();
    restoreStreamRef.current = null;
    clearPacer();
    setRunning(false);
    setLoadError("");
    setEvents([]);
    eventsRef.current = [];
    setFindings([]);
    setCoverage([]);
    setRecord(null);
    setRunResult(null);
    setResultMock(null);
    setLiveFindings([]);
    setHighlight("");
    setSelectedFinding(null);
    setSheet(null);

    function watchRun(
      runId: string,
      initial: RunResult,
      runMaterials: Material[],
      initialEvents: PipelineEvent[],
      initialTimeline: Awaited<ReturnType<typeof fetchRunTimeline>>,
    ) {
      const eventBuffer = [...initialEvents];
      let syncBusy = false;
      let syncPending = false;
      const syncResult = async () => {
        if (syncBusy) { syncPending = true; return; }
        syncBusy = true;
        try {
          do {
            syncPending = false;
            try {
              const result = await fetchResult(runId, workspace);
              if (!canRestore()) return;
              const terminalSeen = eventBuffer.some((saved) => saved.event_type === "run_terminal" || saved.event_type === "run_error");
              if (terminalSeen && (result.status === "queued" || result.status === "running" || result.status === "cancelling" || result.status === "unknown")) return;
              let timeline: Awaited<ReturnType<typeof fetchRunTimeline>> = [];
              if (result.status === "done") {
                try { timeline = await fetchRunTimeline(runId, workspace); } catch { /* 时间线暂不可用时保留本轮快照。 */ }
              }
              if (!canRestore()) return;
              cacheResult(result, runId, activeWorkspaceKey, eventBuffer.slice(), timeline, runMaterials);
              setRunning(result.status === "queued" || result.status === "running" || result.status === "cancelling");
            } catch (error) {
              if (canRestore()) setLoadError(error instanceof Error ? error.message : String(error));
            }
          } while (syncPending && canRestore());
        } finally {
          syncBusy = false;
          if (syncPending && canRestore()) void syncResult();
        }
      };
      const appendEvent = (event: PipelineEvent) => {
        if (!canRestore()) return;
        if (isDuplicatePipelineEvent(eventBuffer, event)) return;
        eventBuffer.push(event);
        setRunResult((previous) => applyRunManagementEvent(previous, event));
        eventsRef.current = [...eventBuffer];
        setEvents([...eventBuffer]);
        if (event.event_type === "sequence_gap") {
          const gap = event.payload as RunResult["seq_gaps"][number] | undefined;
          setRunResult((previous) => previous ? { ...previous, seq_gaps: [...previous.seq_gaps, gap ?? {}] } : previous);
          void syncResult();
        }
      };

      if (!canRestore()) return;
      setEvents(eventBuffer);
      eventsRef.current = eventBuffer;
      cacheResult(initial, runId, activeWorkspaceKey, eventBuffer.slice(), initialTimeline, runMaterials);
      setRunning(initial.status === "queued" || initial.status === "running" || initial.status === "cancelling");
      const controller = new AbortController();
      restoreStreamRef.current = controller;
      void (async () => {
        try {
          await streamRunEvents(runId, workspace, appendEvent, controller.signal);
        } catch (error) {
          if (canRestore() && (error as Error)?.name !== "AbortError") {
            setLoadError(`事件流未完整恢复：${(error as Error)?.message ?? String(error)}。当前运行状态已按后端结果重新读取。`);
          }
        }
        if (controller.signal.aborted || !canRestore()) return;
        await syncResult();
        if (restoreStreamRef.current === controller) restoreStreamRef.current = null;
      })();
    }

    const cached = selectedRunRef.current ? null : getCachedRun(activeWorkspaceKey);
    if (cached) {
      setEvents(cached.events);
      eventsRef.current = cached.events;
      setFindings(reviewDisplayFindings(cached));
      setCoverage(cached.coverage);
      setRecord(cached.record);
      setRunResult(cached);
      setResultMock(cached.mock);
      setMaterials(cached.materials);
      if (cached.status === "queued" || cached.status === "running" || cached.status === "cancelling" || cached.status === "unknown") {
        void (async () => {
          try {
            const [frozen, result] = await Promise.all([
              fetchRunMaterials(cached.runId, workspace),
              fetchResult(cached.runId, workspace),
            ]);
            if (!canRestore()) return;
            if (frozen.run_id !== cached.runId) throw new Error("冻结材料与案审轮次不一致。");
            let timeline: Awaited<ReturnType<typeof fetchRunTimeline>> = [];
            if (result.status === "done") {
              try { timeline = await fetchRunTimeline(cached.runId, workspace); } catch { /* 时间线暂不可用时仍可恢复案审结果。 */ }
            }
            if (!canRestore()) return;
            watchRun(cached.runId, result, frozen.items, cached.events, timeline);
          } catch (error) {
            if (canRestore()) setLoadError(error instanceof Error ? error.message : String(error));
          }
        })();
      } else if (!cached.materials.length) {
        void (async () => {
          try {
            const frozen = await fetchRunMaterials(cached.runId, workspace);
            if (!canRestore()) return;
            if (frozen.run_id !== cached.runId) throw new Error("冻结材料与案审轮次不一致。");
            setMaterials(frozen.items);
            setCachedRun({ ...cached, materials: frozen.items, timestamp: Date.now() });
          } catch (error) {
            if (canRestore()) setLoadError("本轮冻结原文暂不可读取；没有用当前工作区材料替代案审来源。");
          }
        })();
      }
      return () => {
        active = false;
        if (restoreStreamRef.current) { restoreStreamRef.current.abort(); restoreStreamRef.current = null; }
      };
    }

    setMaterials([]);
    const loadWorkspace = async () => {
      try {
        const loadedMaterials = await fetchWorkspaceMaterials(workspace);
        if (!canRestore()) return;
        const session = workspace.kind === "session" ? await fetchSessionDetail(workspace as SessionWorkspace) : null;
        if (!canRestore()) return;
        const pointer = workspace.kind === "case" ? rememberedRun(activeWorkspaceKey) : null;
        const runIds = selectedRunRef.current ? [selectedRunRef.current] : session?.run_ids ?? (pointer ? [pointer] : []);
        selectedRunRef.current = null;
        let restored = false;
        let restoreError: unknown;
        for (const runId of runIds) {
          try {
            const [frozen, result] = await Promise.all([
              fetchRunMaterials(runId, workspace),
              fetchResult(runId, workspace),
            ]);
            if (frozen.run_id !== runId) throw new Error("冻结材料与案审轮次不一致。");
            if (result.status === "unknown") continue;
            if (!canRestore()) return;
            let timeline: Awaited<ReturnType<typeof fetchRunTimeline>> = [];
            if (result.status === "done") {
              try { timeline = await fetchRunTimeline(runId, workspace); } catch { /* 时间线暂不可用时仍保留案审快照。 */ }
            }
            if (!canRestore()) return;
            watchRun(runId, result, frozen.items, [], timeline);
            restored = true;
            break;
          } catch (error) {
            if (!canRestore()) return;
            restoreError = error;
          }
        }
        if (!restored) {
          setMaterials(loadedMaterials);
          if (runIds.length && restoreError) {
            setLoadError("历史案审轮次或其冻结原文暂不可读取；当前仅显示工作区材料，没有用它替代历史运行来源。");
          }
        }
      } catch (error) {
        if (canRestore()) {
          setLoadError(error instanceof Error ? error.message : String(error));
          if (workspace.kind === "session") {
            fetchWorkspaceMaterials(workspace).then((items) => { if (canRestore()) setMaterials(items); }).catch(() => {});
          }
        }
      }
    };
    void loadWorkspace();
    return () => {
      active = false;
      if (restoreStreamRef.current) {
        restoreStreamRef.current.abort();
        restoreStreamRef.current = null;
      }
    };
  }, [activeWorkspaceKey, authVersion]);

  /* 正式案例上传会整体替换材料：仅清理对应案例缓存，再从后端重载。 */
  useEffect(() => {
    if (workspace.kind !== "case") return;
    const onUpdated = (e: Event) => {
      const cid = (e as CustomEvent<{ caseId: string }>).detail?.caseId;
      if (cid !== workspace.id) return;
      streamRef.current?.abort();
      streamRef.current = null;
      restorationRef.current += 1;
      clearPacer();
      setRunning(false);
      clearRunCache(activeWorkspaceKey);
      setEvents([]);
      eventsRef.current = [];
      setFindings([]);
      setCoverage([]);
      setRecord(null);
      setRunResult(null);
      setResultMock(null);
      setLiveFindings([]);
      setSelectedFinding(null);
      setSheet(null);
      setHighlight("");
      fetchWorkspaceMaterials(workspace).then(setMaterials).catch((error) => setLoadError(String(error)));
    };
    window.addEventListener("yinzheng:case-updated", onUpdated);
    return () => window.removeEventListener("yinzheng:case-updated", onUpdated);
  }, [activeWorkspaceKey]);

  useEffect(() => () => {
    streamRef.current?.abort();
    clearPacer();
  }, []);

  const tabs = useMemo(
    () => [
      { key: "all", label: "全部", count: findings.length },
      { key: "gap", label: "缺口", count: findings.filter((f) => f.type === "gap").length },
      { key: "conflict", label: "冲突", count: findings.filter((f) => f.type === "conflict").length },
      { key: "procedure", label: "瑕疵", count: findings.filter((f) => f.type === "procedure").length },
    ],
    [findings],
  );
  const filteredFindings = useMemo(
    () => (tab === "all" ? findings : findings.filter((f) => f.type === tab)),
    [tab, findings],
  );
  const filteredMaterials = useMemo(() => {
    const kw = filter.trim();
    return kw
      ? materials.filter((m) => m.text.includes(kw) || m.material_id.includes(kw))
      : materials;
  }, [filter, materials]);
  const filteredLive = useMemo(
    () => (tab === "all" ? liveFindings : liveFindings.filter((t) => t.type === tab)),
    [tab, liveFindings],
  );
  const coverageCounts = useMemo(() => {
    const aggregated = coverage.filter((item) => item.coverage_state === "aggregated" && item.verdict);
    return {
      aggregated: aggregated.length,
      covered: aggregated.filter((item) => item.verdict === "covered").length,
      partial: aggregated.filter((item) => item.verdict === "partial").length,
      missing: aggregated.filter((item) => item.verdict === "missing").length,
      disputed: aggregated.filter((item) => item.verdict === "disputed").length,
      notApplicable: aggregated.filter((item) => item.verdict === "not_applicable").length,
      unverified: coverage.length - aggregated.length,
      total: coverage.length,
    };
  }, [coverage]);
  /* 规则表固定要件集合与标签；模型结果只补判定，漏返回的要件不能从底栏消失。 */
  const coverageDisplay = useMemo(() => {
    if (runResult?.result_snapshot) return coverage.map((item) => ({
      id: item.element_id,
      label: item.requirements?.desc || item.element_id,
      detail: item.requirements?.desc || item.element_id,
      result: item,
    }));
    const byElement = new Map(coverage.map((item) => [item.element_id, item]));
    const ruleIds = new Set(ruleElms.map((item) => item.id));
    return [
      ...ruleElms.map((rule) => ({
        id: rule.id,
        label: rule.label,
        detail: rule.label,
        result: byElement.get(rule.id),
      })),
      ...coverage
        .filter((item) => !ruleIds.has(item.element_id))
        .map((item) => ({
          id: item.element_id,
          label: elementLabel(item.element_id),
          detail: elementLabel(item.element_id),
          result: item,
        })),
    ];
  }, [coverage, ruleElms, runResult?.result_snapshot]);

  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setClockNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [running]);
  useEffect(() => {
    const runId = runResult?.run_id;
    if (!running || !runId) return;
    let active = true;
    let busy = false;
    const timer = window.setInterval(async () => {
      if (busy) return;
      busy = true;
      try {
        const result = await fetchResult(runId, workspace);
        if (!active) return;
        applyResult(result);
        if (!["queued", "running", "cancelling"].includes(result.status)) setRunning(false);
      } catch { /* 流连接继续；失败不能伪装为服务端已经结束。 */ }
      finally { busy = false; }
    }, 5000);
    return () => { active = false; window.clearInterval(timer); };
  }, [running, runResult?.run_id, activeWorkspaceKey, authVersion]);

  /* ---- 起跑 + 带会话口令的 SSE ---- */
  async function run() {
    if (running) return;
    runStartRef.t = 0;
    streamRef.current?.abort();
    const controller = new AbortController();
    const runWorkspaceKey = activeWorkspaceKey;
    const runWorkspace = workspace;
    let runMaterials: Material[] = [];
    const runMock = mockEnabled;
    streamRef.current = controller;
    restoreStreamRef.current?.abort();
    restoreStreamRef.current = null;
    restorationRef.current += 1;
    const isCurrentRun = () => streamRef.current === controller
      && !controller.signal.aborted
      && workspaceKeyRef.current === runWorkspaceKey;
    clearRunCache(runWorkspaceKey);
    setRunning(true);
    setLoadError("");
    setEvents([]);
    eventsRef.current = [];
    setFindings([]);
    setCoverage([]);
    setRecord(null);
    setRunResult({
      run_id: "",
      mock: runMock,
      status: "running",
      completion_status: "incomplete",
      stage_statuses: {},
      pending_review: [],
      retrieval_hints: [],
      model_observations: [],
      checkpoint: null,
      checkpoint_status: "not_requested",
      seq_gaps: [],
      findings: [],
      coverage: [],
      record: null,
      closure: null,
      corroboration: [],
      searchLogs: [],
    });
    setResultMock(null);
    setLiveFindings([]);
    setSelectedFinding(null);
    setSheet(null);
    clearPacer();
    let runId: string | null = null;
    try {
      runId = await startRun(runWorkspace, runMock);
      if (!isCurrentRun()) return;
      rememberRun(runWorkspaceKey, runId);
      setRunResult((previous) => previous ? { ...previous, run_id: runId ?? "", created_at: new Date().toISOString() } : previous);
      const initial = await fetchResult(runId, runWorkspace);
      if (!isCurrentRun()) return;
      applyResult(initial);
      setRunning(isActiveRun(initial.status));
      const frozen = await fetchRunMaterials(runId, runWorkspace);
      if (frozen.run_id !== runId) throw new Error("服务端返回的冻结材料与案审轮次不一致。");
      runMaterials = frozen.items;
      if (isCurrentRun()) setMaterials(runMaterials);
      await streamRunEvents(runId, runWorkspace, (event) => {
        if (!isCurrentRun()) return;
        if (["sequence_gap", "run_terminal", "run_error"].includes(event.event_type)) {
          while (queueRef.current.length) {
            const queued = queueRef.current.shift();
            if (queued) applyEvent(queued);
          }
          clearPacer();
          applyEvent(event);
        } else enqueue(event, isCurrentRun);
        if (event.event_type === "sequence_gap") {
          void (async () => {
            try {
              const result = await fetchResult(runId!, runWorkspace);
              if (!isCurrentRun()) return;
              const terminalSeen = eventsRef.current.some((saved) => saved.event_type === "run_terminal" || saved.event_type === "run_error");
              if (terminalSeen && (result.status === "queued" || result.status === "running" || result.status === "cancelling" || result.status === "unknown")) return;
              let timeline: Awaited<ReturnType<typeof fetchRunTimeline>> = [];
              if (result.status === "done") {
                try { timeline = await fetchRunTimeline(runId!, runWorkspace); } catch { /* 缺口后保留运行状态，即使时间线暂时不可用。 */ }
              }
              if (isCurrentRun()) cacheResult(result, runId!, runWorkspaceKey, eventsRef.current, timeline, runMaterials);
            } catch (error) {
              if (isCurrentRun()) setLoadError(`事件缺口后的状态重读失败：${(error as Error)?.message ?? String(error)}`);
            }
          })();
        }
      }, controller.signal);
      if (!isCurrentRun()) return;

      if (timerRef.current != null) {
        await new Promise<void>((resolve) => {
          const check = window.setInterval(() => {
            if (!isCurrentRun() || timerRef.current == null) {
              window.clearInterval(check);
              resolve();
            }
          }, 100);
        });
      }
      if (!isCurrentRun()) return;
      const [result, timeline] = await Promise.all([
        fetchResult(runId, runWorkspace),
        fetchRunTimeline(runId, runWorkspace),
      ]);
      if (!isCurrentRun()) return;
      setLiveFindings([]);
      cacheResult(result, runId, runWorkspaceKey, eventsRef.current, timeline, runMaterials);
    } catch (e) {
      if (isCurrentRun() && (e as Error).name !== "AbortError") {
        const message = String((e as Error).message || e);
        setLoadError(message);
        while (queueRef.current.length) {
          const queued = queueRef.current.shift();
          if (queued) applyEvent(queued);
        }
        if (runId) {
          try {
            const [partial, frozen] = await Promise.all([
              fetchResult(runId, runWorkspace),
              fetchRunMaterials(runId, runWorkspace),
            ]);
            if (isCurrentRun()) {
              if (frozen.run_id !== runId) throw new Error("冻结材料与案审轮次不一致。");
              runMaterials = frozen.items;
              cacheResult(partial, runId, runWorkspaceKey, eventsRef.current, [], runMaterials);
            }
          } catch {
            if (!isCurrentRun()) return;
            setMaterials([]);
            setRunResult((prev) => prev ? { ...prev, status: "unknown" } : prev);
            setLoadError((previous) => previous || "本轮冻结原文不可读取；未使用当前工作区材料替代案审来源。");
          }
        } else {
          setRunResult((prev) => prev ? { ...prev, status: "error" } : prev);
        }
        clearPacer();
      }
    } finally {
      if (isCurrentRun()) {
        if (runId) {
          try {
            const latest = await fetchResult(runId, runWorkspace);
            if (isCurrentRun()) { applyResult(latest); setRunning(isActiveRun(latest.status)); }
          } catch { if (isCurrentRun()) setRunning(true); }
        } else setRunning(false);
        streamRef.current = null;
      }
    }
  }

  /* ---- 溯源互跳 ---- */
  function jumpToMaterial(materialId: string) {
    setHighlight(materialId);
    setSheet('materials');
    setFilter("");
    requestAnimationFrame(() => {
      matRefs.current.get(materialId)?.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "center" });
    });
  }

  async function openHistory() {
    const key = activeWorkspaceKey;
    setSheet("history"); setHistoryError(""); setHistory([]); setHistoryLoading(true);
    try { const items = await fetchRunHistory(workspace); if (workspaceKeyRef.current === key) setHistory(items); }
    catch (error) { if (workspaceKeyRef.current === key) setHistoryError(`历史运行读取失败：${(error as Error).message}`); }
    finally { if (workspaceKeyRef.current === key) setHistoryLoading(false); }
  }
  async function requestCancel() {
    if (!runResult?.run_id || cancelBusy) return;
    const key = activeWorkspaceKey;
    setCancelBusy(true);
    try {
      await cancelRun(runResult.run_id, workspace);
      const result = await fetchResult(runResult.run_id, workspace);
      if (workspaceKeyRef.current !== key) return;
      applyResult(result);
      setRunning(["queued", "running", "cancelling"].includes(result.status));
    } catch (error) { if (workspaceKeyRef.current === key) setLoadError(`取消失败：${(error as Error).message}`); }
    finally { setCancelBusy(false); }
  }
  const startTime = Date.parse(runResult?.created_at || events[0]?.ts || "");
  const waitSeconds = Number.isFinite(startTime) ? Math.max(0, Math.floor((clockNow - startTime) / 1000)) : 0;
  const lastTime = Date.parse(events.at(-1)?.ts || runResult?.created_at || "");
  const quietSeconds = Number.isFinite(lastTime) ? Math.max(0, Math.floor((clockNow - lastTime) / 1000)) : 0;
  const currentStage = STAGE_ZH[latestRunStage(events, runResult)] || "等待服务端阶段消息";
  const progressMessage = latestProgressMessage(events);
  const retrievalWarnings = getRetrievalWarnings(events, runResult);

  const status = runResult?.status === "queued"
      ? "案审排队中"
    : runResult?.status === "cancelling"
      ? "正在取消，等待当前请求结束"
    : runResult?.status === "cancelled"
      ? "运行已取消"
    : running
      ? "案审进行中"
    : runResult?.status === "interrupted"
      ? "运行已中断"
      : runResult?.status === "error"
        ? "运行失败"
        : runResult?.status === "running"
          ? "案审进行中"
          : runResult?.status === "done"
            ? runResult.completion_status === "complete"
              ? "流程结束 · 待人工核定"
              : runResult.completion_status === "unverified"
                ? "结果待核验"
                : "流程未完成"
            : runResult?.status === "unknown"
              ? "运行状态未知"
              : "准备就绪";
  const phases: { id: string; label: string; eventStage?: string }[] = [
    { id: "builder", label: "证据构建" },
    { id: "structural_auditor", eventStage: "auditor", label: "结构审计" },
    { id: "reconciler", label: "事实核对" },
    { id: "scoped_review", label: "语义复核" },
    { id: "adjudicator", label: "综合裁决" },
    { id: "coverage_review", label: "覆盖复核" },
    { id: "corroboration", label: "候选关联" },
    { id: "checkpoint_persistence", label: "检查点保存" },
    { id: "run", label: "整案状态" },
  ];
  const findingRows = findings.length
    ? filteredFindings.map((finding) => ({
        key: `${finding.type}:${norm(finding.statement)}`,
        finding,
        live: null as null | { type: string; head: string },
      }))
    : filteredLive.map((live) => ({
        key: `${live.type}:${norm(live.head)}`,
        finding: null as Finding | null,
        live,
      }));
  const selectedRuleAssociationUnverified = selectedFinding?.rule_ref.startsWith("R-") ?? false;

  return (
    <div className="wb-page">
      <PageIntro
        title="案件审查"
        description="从卷宗发现问题，让每一条结论都有据可查。"
        actions={<div className="flex items-center gap-2">
          <details className="relative">
            <summary className="wb-button-quiet cursor-pointer list-none">服务访问口令 · {apiTokenConfigured ? "已设置" : "未设置"}</summary>
            <form className="absolute right-0 z-20 mt-2 w-[min(88vw,360px)] rounded-xl border border-border bg-background p-4 shadow-xl" onSubmit={(event) => {
              event.preventDefault();
              setApiAccessToken(apiTokenInput);
              setApiTokenInput("");
            }}>
              <label className="block text-sm font-medium" htmlFor="api-access-token">API 访问口令</label>
              <input id="api-access-token" type="password" value={apiTokenInput} onChange={(event) => setApiTokenInput(event.target.value)} autoComplete="off" autoCapitalize="none" spellCheck={false} className="mt-2 w-full rounded-lg border border-border bg-background px-3 py-2 text-sm" placeholder="按需输入服务访问口令" />
              <p className="wb-muted mt-2">仅保留在本次页面内存，刷新后清空；不会保存或放入链接。</p>
              <div className="mt-3 flex justify-end gap-2">
                <button type="button" className="wb-button-quiet" onClick={() => setApiAccessToken("")}>清除</button>
                <button type="submit" className="wb-button">应用口令</button>
              </div>
            </form>
          </details>
          {running && runResult?.run_id && <button type="button" className="wb-button-quiet" disabled={cancelBusy || runResult.status === "cancelling"} onClick={requestCancel}>{cancelBusy || runResult.status === "cancelling" ? "正在取消" : "取消本次运行"}</button>}
          <button type="button" onClick={run} disabled={running || !materials.length} className="wb-button">
            <Play size={16} fill="currentColor" aria-hidden="true" />
            {running ? "正在案审" : record ? "重新案审" : "开始案审"}
          </button>
        </div>}
      />

      <div className="wb-toolbar">
        <div className="wb-mode-control">
          <span id="review-mode-label" className="wb-mode-label">案审模式</span>
          <div className="wb-mode-switch" role="group" aria-labelledby="review-mode-label">
            <button type="button" onClick={() => setMockEnabled(true)} disabled={running} aria-pressed={mockEnabled} className="wb-mode-option">
              <span className="wb-mode-dot wb-mode-dot-mock" aria-hidden="true" />Mock 演示
            </button>
            <button
              type="button"
              onClick={() => { if (realModelsReady) setMockEnabled(false); }}
              disabled={running || !realModelsReady}
              title={healthMessage}
              aria-pressed={!mockEnabled}
              aria-describedby={!realModelsReady ? "review-mode-help" : undefined}
              className="wb-mode-option"
            >
              <span className="wb-mode-dot wb-mode-dot-real" aria-hidden="true" />真实大模型
            </button>
          </div>
          {running && <span className="wb-mode-help" role="status">本轮运行使用启动时的模式；结束或取消后可切换。</span>}
          {!realModelsReady && <span id="review-mode-help" className="wb-mode-help" role="status">{healthMessage}</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2 sm:ml-auto">
          <button type="button" onClick={() => { setSelectedFinding(null); setSheet("materials"); }} className="wb-button-quiet">
            <FolderOpen size={17} aria-hidden="true" />卷宗原文 <span className="tabular-nums">{materials.length}</span>
          </button>
          <button type="button" onClick={openHistory} className="wb-button-quiet">历史运行</button>
          <button type="button" onClick={() => setSheet("process")} className="wb-button-quiet">
            <ShieldCheck size={17} aria-hidden="true" />审查记录
          </button>
        </div>
      </div>

      {loadError && (
        <p role="alert" className="rounded-2xl border border-destructive/25 bg-destructive/5 px-5 py-4 text-sm text-destructive">
          {loadError}
        </p>
      )}

      {runResult && (
        <section className="wb-card space-y-3 px-5 py-4" aria-label="运行结果状态">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <strong role="status">{status}</strong>
            <span className="wb-muted">服务状态：{statusLabel(runResult.status)}</span>
            <span className="wb-muted">案审完整性：{statusLabel(runResult.completion_status)}</span>
            <span className="wb-muted">待核：{runResult.pending_review.length} 项</span>
            {runResult.mock && <span className="wb-badge">Mock 演示</span>}
          </div>
          <p className="wb-muted">运行编号：{runResult.run_id || "正在创建"}{running && ` · 已等待 ${waitSeconds} 秒`} {runResult.status === "queued" && `· 等待执行${typeof runResult.queue_position === "number" ? `，队列第 ${runResult.queue_position} 位` : ""}`}</p>
          {running && <p className="wb-muted">当前阶段：{currentStage}。真实模式耗时取决于模型响应，暂不能给出准确预计时间；刷新后可恢复本轮。</p>}
          {running && progressMessage && <p role="status" className="text-sm">{progressMessage}</p>}
          {running && quietSeconds >= 60 && <p role="status" className="text-sm text-amber-700">已有 {quietSeconds} 秒没有新阶段消息，模型可能仍在响应。可继续等待或取消；这不代表运行已经完成。</p>}
          {runResult.status === "cancelling" && <p role="status" className="text-sm text-amber-700">已请求取消，当前模型请求结束或超时后停止；不会继续后续阶段。</p>}
          <p className="wb-muted">{runResult.mock ? "下方展示预置的 Mock 示例结论，可查看引用原文与补证方向；示例未执行语义复核，仍保留为待核事项。" : "案审记录与规则覆盖状态仍需办案人员核定；结果存在或服务端运行结束都不代表全部结论已确认。"}</p>
          {!!runResult.seq_gaps.length && (
            <p role="status" className="text-sm text-amber-700 dark:text-amber-300">
              事件流发现 {runResult.seq_gaps.length} 处序号缺口。已按服务端游标继续，当前状态来自运行快照；如事件过程不完整，请重新读取本轮结果。
            </p>
          )}
          {runResult.checkpoint && (
            <p className="wb-muted">检查点：{statusLabel(runResult.checkpoint_status)}{runResult.checkpoint_error_type ? `（${runResult.checkpoint_error_type}）` : ""}</p>
          )}
        </section>
      )}

      {!!retrievalWarnings.length && <section role="status" className="rounded-2xl border border-amber-500/30 bg-amber-500/5 p-5 text-sm"><strong>部分检索没有找到材料</strong><p className="mt-2">{retrievalWarnings.join("；")}。没有命中不等于卷宗中没有证据，请结合原文人工检查。</p></section>}

      <section className="wb-card p-5 sm:p-6" aria-label="多角色协同进度">
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
          <h2 className="wb-section-title">多角色协同</h2>
          <span role="status" className="wb-badge">{status}</span>
        </div>
        <ol className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {phases.map((phase, index) => {
            const stageEvents = events.filter((event) => event.stage === (phase.eventStage ?? phase.id));
            const stageCompleted = stageEvents.some((event) => event.event_type === "stage_completed");
            const persisted = runResult?.stage_statuses[phase.id];
            const phaseStatus = persisted ?? (stageCompleted ? "complete" : running && stageEvents.length ? "in_progress" : "unknown");
            const skipped = phaseStatus === "skipped_mock";
            const complete = phaseStatus === "complete";
            const active = phaseStatus === "in_progress" || (running && stageEvents.length > 0 && !complete);
            return (
              <li key={phase.id} className="flex items-center gap-3">
                <div
                  title={phaseStatus === "unknown" ? "服务端尚未提供该阶段状态" : statusLabel(phaseStatus)}
                  className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-sm font-semibold ${complete ? "bg-emerald-600/10 text-emerald-700 dark:text-emerald-400" : active ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground"}`}
                >
                  <AnimatePresence initial={false} mode="popLayout">
                    <motion.span
                      key={skipped ? "skipped" : complete ? "complete" : active ? "active" : "pending"}
                      initial={{ opacity: 0, scale: reduceMotion ? 1 : 0.8 }}
                      animate={{ opacity: 1, scale: 1 }}
                      exit={{ opacity: 0, scale: reduceMotion ? 1 : 0.8 }}
                      transition={{ duration: 0.16 }}
                    >
                      {skipped ? "–" : complete ? <Check size={17} aria-label="已完成" /> : index + 1}
                    </motion.span>
                  </AnimatePresence>
                </div>
                <div>
                  <p className="text-sm font-medium">{phase.label}</p>
                  {active && <p className="mt-0.5 text-xs text-primary">{statusLabel(phaseStatus)}</p>}
                  {!complete && !active && <p className="mt-0.5 text-xs text-muted-foreground">{statusLabel(phaseStatus)}</p>}
                </div>
              </li>
            );
          })}
        </ol>
      </section>

      <section className="wb-card overflow-hidden p-0">
        <header className="flex flex-wrap items-center justify-between gap-4 px-5 py-5 sm:px-6">
          <div className="flex items-center gap-3">
            <h2 className="wb-section-title">{resultMock ? "Mock 示例结论" : "审查结论"}</h2>
            {record && <span className="wb-badge">{resultMock ? "Mock 复演 · " : ""}待人工核定</span>}
          </div>
          <SegmentedControl
            value={tab}
            onChange={setTab}
            label="筛选审查结论"
            options={tabs.map((item) => ({ value: item.key, label: item.label, count: item.count }))}
          />
        </header>
        {findingRows.length === 0 ? (
          <EmptyState
            icon={<ListChecks size={28} strokeWidth={1.5} />}
            title={running ? "正在核对卷宗" : record ? (tab === "all" ? "本轮未输出审查结论" : "没有此类结论") : "准备好，开始审查"}
            description={running ? "通过审计的结论会逐条出现在这里。" : record ? (tab === "all" ? "仍需结合卷宗由办案人员复核。" : undefined) : "审查结果将按缺口、冲突和程序瑕疵整理。"}
          />
        ) : (
          <div className="divide-y divide-border/70">
            {findingRows.map(({ key, finding, live }) => (
              <motion.div key={key} initial={{ opacity: 0, y: reduceMotion ? 0 : 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.18 }}>
                <button
                  type="button"
                  disabled={!finding}
                  onClick={() => { setSelectedFinding(finding); setSheet("finding"); }}
                  className="wb-list-row flex w-full items-start gap-4 px-5 py-5 text-left disabled:opacity-100 sm:px-6"
                >
                  <span className={`mt-2 h-2 w-2 shrink-0 rounded-full ${(finding?.type ?? live?.type) === "gap" ? "bg-primary" : (finding?.type ?? live?.type) === "conflict" ? "bg-amber-500" : "bg-violet-500"}`} aria-hidden="true" />
                  <span className="min-w-0 flex-1">
                    <span className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs font-medium">
                      <span>{TYPE_ZH[finding?.type ?? live?.type ?? ""]}</span>
                      {finding?.display_kind === "mock_demo" && <span className="wb-badge">演示 · 待核</span>}
                      {finding ? <span style={{ color: SEV_COLOR[finding.severity] }}>{SEV_ZH[finding.severity]}风险</span> : <span className="text-primary">核实中</span>}
                    </span>
                    <span className="line-clamp-2 text-[15px] leading-7">{finding?.statement ?? live?.head}</span>
                  </span>
                  {finding && <ArrowRight size={18} className="mt-4 shrink-0 text-muted-foreground" aria-hidden="true" />}
                </button>
              </motion.div>
            ))}
          </div>
        )}
        <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-border/70 px-5 py-3 sm:px-6">
          <button type="button" onClick={() => setSheet("coverage")} className="wb-button-quiet">
            <ListChecks size={17} aria-hidden="true" />
            {coverage.length ? `要件状态 ${coverageCounts.aggregated}/${coverageCounts.total} 已聚合` : "要件覆盖"}
            <ArrowRight size={15} aria-hidden="true" />
          </button>
          {record && <button type="button" onClick={() => setSheet("process")} className="wb-button-quiet">护栏拦截 {record.intercepted} 条</button>}
        </footer>
      </section>

      <DetailSheet
        open={sheet !== null}
        onClose={() => setSheet(null)}
        title={sheet === "materials" ? "卷宗原文" : sheet === "process" ? "审查记录" : sheet === "coverage" ? "要件覆盖" : sheet === "history" ? "历史运行" : "结论详情"}
      >
      {sheet === "history" && <section className="wb-card space-y-3 p-5" aria-label="历史运行"><div className="flex justify-between"><h2 className="wb-section-title">当前卷宗的历史运行</h2><button className="wb-button-quiet" onClick={() => setSheet(null)}>关闭</button></div>{historyLoading && <p role="status">正在读取历史运行…</p>}{historyError && <p role="alert">{historyError}</p>}{!history.length && !historyError && !historyLoading && <p className="wb-muted">还没有历史运行。</p>}{history.map((item) => <button key={item.run_id} className="block w-full rounded-lg border border-border p-3 text-left" onClick={() => { clearRunCache(activeWorkspaceKey); selectedRunRef.current = item.run_id; setAuthVersion((v) => v + 1); }}><strong>{item.run_id}</strong> · {item.mock ? "Mock 演示" : "真实模型"} · {statusLabel(item.status)}<span className="wb-muted ml-2">{new Date(item.created_at).toLocaleString("zh-CN")}</span></button>)}</section>}
        {sheet === "finding" && selectedFinding && (
          <div className="space-y-6">
            <div className="flex flex-wrap gap-2">
              {selectedFinding.display_kind === "mock_demo" && <span className="wb-badge">Mock 示例 · 待核</span>}
              <span className="wb-badge">{TYPE_ZH[selectedFinding.type]}</span>
              <span className="wb-badge">{dimOf(selectedFinding.type, selectedFinding.dimension)}</span>
              <span className="wb-badge" style={{ color: SEV_COLOR[selectedFinding.severity] }}>{SEV_ZH[selectedFinding.severity]}风险</span>
            </div>
            <p className="text-lg font-medium leading-8">{selectedFinding.statement}</p>
            {selectedFinding.display_kind === "mock_demo" && <p className="wb-muted">这是预置的演示结论，未执行语义复核；引用定位仅用于对照原文。</p>}
            {selectedFinding.citations.length > 0 && (
              <section className="space-y-3">
                <h3 className="wb-section-title">引用依据</h3>
                {selectedFinding.citations.map((citation, index) => (
                  <button key={`${citation.material_id}-${index}`} type="button" onClick={() => jumpToMaterial(citation.material_id)} className="wb-card wb-list-row w-full flex-col items-stretch p-4 text-left">
                    <span className="mb-2 flex items-center justify-between gap-3 text-sm font-medium">
                      <span>{citation.material_id}</span>
                      <span className={citation.state === "verified" ? "text-emerald-700 dark:text-emerald-400" : "text-amber-700 dark:text-amber-400"}>{citation.state === "verified" ? "已溯源" : "待核对"}</span>
                    </span>
                    <span className="wb-detail-copy block">{citation.quoted_text}</span>
                    <span className="mt-3 flex items-center gap-2 text-sm font-medium text-primary">对照原文 <ArrowRight size={15} /></span>
                  </button>
                ))}
              </section>
            )}
            {selectedFinding.remediation && <section className="space-y-2"><h3 className="wb-section-title">补证方向</h3><p className="wb-detail-copy">{selectedFinding.remediation}</p></section>}
            {selectedRuleAssociationUnverified && <section className="space-y-2"><h3 className="wb-section-title">要件归属待核</h3><p className="wb-detail-copy">候选来源任务不代表已经核准的要件关联，不能据此指定法律依据或降级覆盖状态。</p></section>}
            {!!selectedFinding.review_points?.length && <section className="space-y-2"><h3 className="wb-section-title">审查要点</h3><ul className="list-disc space-y-2 pl-5 text-sm leading-7">{selectedFinding.review_points.map((point, index) => <li key={index}>{point}</li>)}</ul></section>}
            <details className="border-t border-border pt-4">
              <summary className="cursor-pointer text-sm font-medium">规则与检索记录</summary>
              <dl className="mt-4 space-y-3 text-sm">
                <div><dt className="wb-muted">结论编号</dt><dd className="mt-1 break-all">{selectedFinding.finding_id}</dd></div>
                <div><dt className="wb-muted">{selectedRuleAssociationUnverified ? "候选来源任务 · 要件归属待核" : "核对项参考"}</dt><dd className="mt-1 break-all">{selectedFinding.rule_ref}</dd></div>
                {!!selectedFinding.search_log_ids.length && <div><dt className="wb-muted">检索日志</dt><dd className="mt-1 break-all">{selectedFinding.search_log_ids.join("、")}</dd></div>}
              </dl>
            </details>
          </div>
        )}

        {sheet === "materials" && (
          <div className="space-y-5">
            {selectedFinding && <button type="button" className="wb-button-quiet" onClick={() => setSheet("finding")}><ArrowLeft size={16} />返回结论</button>}
            <input aria-label="检索卷宗原文" value={filter} onChange={(event) => setFilter(event.target.value)} placeholder="输入关键词或材料编号" className="h-12 w-full rounded-xl border border-border bg-background px-4 text-sm" />
            {filteredMaterials.length === 0 && <EmptyState icon={<FileText size={26} />} title={materials.length ? "没有匹配的材料" : "暂无卷宗材料"} />}
            {filteredMaterials.map((material) => {
              const quote = selectedFinding?.citations.find((citation) => citation.material_id === material.material_id)?.quoted_text;
              const quoteStart = quote ? material.text.indexOf(quote) : -1;
              const review = EVIDENCE_REVIEW[material.doc_type];
              return (
                <article
                  key={material.material_id}
                  ref={(element) => {
                    if (element) matRefs.current.set(material.material_id, element);
                    else matRefs.current.delete(material.material_id);
                  }}
                  className={`rounded-2xl border p-5 ${highlight === material.material_id ? "border-primary/50 bg-primary/[0.04]" : "border-border"}`}
                >
                  <div className="mb-4 flex flex-wrap items-center gap-3 text-sm"><span className="font-semibold">{material.material_id}</span><span className="wb-badge">{material.doc_type}</span></div>
                  {(!!material.page || material.meta?.source_region || material.meta?.requires_original_check) && <p className="wb-muted mb-3">{material.page ? `第 ${material.page} 页` : ""}{material.meta?.source_region ? ` · ${material.meta.source_region}` : ""}{material.meta?.sheet ? ` · ${material.meta.sheet} 第${material.meta.table_row}行` : ""}{material.meta?.requires_original_check ? " · 请对照原件核对" : ""}</p>}
                  <p className="wb-detail-copy whitespace-pre-wrap">
                    {quote && quoteStart >= 0 ? <>{material.text.slice(0, quoteStart)}<mark className="rounded bg-amber-200/65 px-0.5 text-foreground dark:bg-amber-600/30">{quote}</mark>{material.text.slice(quoteStart + quote.length)}</> : material.text}
                  </p>
                  {review && <details className="mt-5 border-t border-border pt-4"><summary className="cursor-pointer text-sm font-medium">此类证据的审查要点</summary><p className="wb-muted mt-4">{review.cls} · {review.basis}</p><ul className="mt-3 list-disc space-y-2 pl-5 text-sm leading-7">{review.points.map((point, index) => <li key={index}>{point}</li>)}</ul>{review.risk && <p className="mt-3 text-sm leading-7">{review.risk}</p>}</details>}
                </article>
              );
            })}
          </div>
        )}

        {sheet === "coverage" && (
          <div className="space-y-6">
            <div className="flex items-baseline gap-3"><span className="text-4xl font-semibold tracking-tight tabular-nums">{coverage.length ? `${coverageCounts.aggregated}/${coverageCounts.total}` : "—"}</span><span className="wb-muted">{coverage.length ? "项规则状态已聚合" : "等待案审"}</span></div>
            <p className="wb-muted">仅展示后端返回的规则状态计数，不计算覆盖率。{coverage.length ? `已聚合 ${coverageCounts.covered} 项覆盖、${coverageCounts.partial} 项部分、${coverageCounts.missing} 项缺失、${coverageCounts.disputed} 项争议、${coverageCounts.notApplicable} 项不适用；${coverageCounts.unverified} 项未知或未完成。人工确认状态逐项显示。` : ""}</p>
            {coverageDisplay.map(({ id, detail, result }) => {
              const verdict = result?.verdict;
              const aggregated = result?.coverage_state === "aggregated" && verdict != null;
              const humanStatus = result?.human_approval?.status;
              return (
                <article key={id} className="wb-card p-5">
                  <div className="mb-3 flex items-center gap-2 text-sm font-medium"><span className={`h-2 w-2 rounded-full ${aggregated && verdict ? VERDICT_COLOR[verdict] : "bg-zinc-400"}`} /><span>{aggregated && verdict ? VERDICT_ZH[verdict] : runResult?.status === "running" ? "审查中 / 状态未定" : "未知 / 未完成"}</span></div>
                  <p className="text-base font-medium leading-7">{detail}</p>
                  {result?.note && <p className="wb-detail-copy mt-3">{result.note}</p>}
                  <dl className="mt-4 grid gap-2 text-sm sm:grid-cols-2">
                    <div><dt className="wb-muted">覆盖状态</dt><dd className="mt-1">{statusLabel(result?.coverage_state)}</dd></div>
                    <div><dt className="wb-muted">复核状态</dt><dd className="mt-1">{statusLabel(result?.review_status)}</dd></div>
                    <div><dt className="wb-muted">规则审核状态</dt><dd className="mt-1">{statusLabel(result?.review_rule_status ?? result?.rule_status)}</dd></div>
                    <div><dt className="wb-muted">人工确认</dt><dd className="mt-1">{humanStatus ? statusLabel(humanStatus) : "未返回，状态未知"}{result?.human_approval?.required ? " · 需要人工确认" : ""}</dd></div>
                  </dl>
                </article>
              );
            })}
          </div>
        )}

        {sheet === "process" && (
          <div className="space-y-6">
            <p className="wb-muted">{healthMessage}</p>
            {runResult && <section className="wb-card p-5"><h3 className="wb-section-title">本轮状态</h3><p className="wb-detail-copy mt-3">运行：{statusLabel(runResult.status)} · 完整性：{statusLabel(runResult.completion_status)} · 人工审定：待确认</p><p className="wb-muted mt-2">待核 {runResult.pending_review.length} 项 · 检索线索 {runResult.retrieval_hints.length} 项 · 模型观察 {runResult.model_observations.length} 项 · 事件缺口 {runResult.seq_gaps.length} 处</p>{runResult.checkpoint && <p className="wb-muted mt-2">检查点保存状态：{statusLabel(runResult.checkpoint_status)}{runResult.checkpoint_error_type ? `（${runResult.checkpoint_error_type}）` : ""}</p>}</section>}
            {!!runResult?.stage_statuses && Object.keys(runResult.stage_statuses).length > 0 && <section className="space-y-3"><h3 className="wb-section-title">阶段状态</h3><div className="flex flex-wrap gap-2">{Object.entries(runResult.stage_statuses).map(([stage, value]) => <span key={stage} className="wb-badge">{STAGE_ZH[stage] ?? stage} · {statusLabel(value)}</span>)}</div></section>}
            {!!runResult?.pending_review.length && <section className="space-y-3"><h3 className="wb-section-title">待核事项 · {runResult.pending_review.length}</h3>{runResult.pending_review.map((item, index) => <article key={String(item.candidate_id ?? item.finding_id ?? index)} className="wb-card p-4"><p className="font-medium">{String(item.candidate_id ?? item.finding_id ?? `待核 ${index + 1}`)}</p><p className="wb-muted mt-2">状态：{statusLabel(typeof item.status === "string" ? item.status : typeof item.verdict === "string" ? item.verdict : "unverified")}</p>{typeof item.reason === "string" && <p className="wb-detail-copy mt-2">{item.reason}</p>}</article>)}</section>}
            {!!runResult?.retrieval_hints.length && <details className="wb-card p-5"><summary className="cursor-pointer text-sm font-semibold">检索线索 · {runResult.retrieval_hints.length}</summary><ul className="mt-4 space-y-3">{runResult.retrieval_hints.map((hint, index) => <li key={String(hint.hint_id ?? hint.id ?? index)} className="wb-detail-copy">{Object.entries(hint).map(([name, value]) => `${name}: ${typeof value === "string" ? value : JSON.stringify(value)}`).join(" · ")}</li>)}</ul></details>}
            {!!runResult?.model_observations.length && <details className="wb-card p-5"><summary className="cursor-pointer text-sm font-semibold">模型运行观察 · {runResult.model_observations.length}</summary><div className="mt-4 space-y-4">{runResult.model_observations.map((observation, index) => <pre key={String(observation.observation_id ?? index)} className="overflow-x-auto whitespace-pre-wrap break-all text-xs leading-6">{JSON.stringify(observation, null, 2)}</pre>)}</div></details>}
            {record && (
              <details className="wb-card p-5">
                <summary className="cursor-pointer text-sm font-semibold">审计留痕 · 拦截 {record.intercepted} 条</summary>
                <dl className="mt-5 space-y-4 text-sm">
                  {Object.entries(record.models).map(([role, model]) => <div key={role}><dt className="wb-muted">{STAGE_ZH[role] ?? role}</dt><dd className="mt-1 break-all">{model}</dd></div>)}
                  <div><dt className="wb-muted">结论集 SHA-256</dt><dd className="mt-1 break-all font-mono text-xs leading-6">{record.conclusions_sha256}</dd></div>
                </dl>
              </details>
            )}
            {!!findings.length && <div className="flex flex-wrap gap-2">{["合法性", "客观性", "关联性"].map((dimension) => <span key={dimension} className="wb-badge">{dimension} {findings.filter((finding) => dimOf(finding.type, finding.dimension) === dimension).length}</span>)}</div>}
            {!events.length && <EmptyState icon={<ShieldCheck size={28} />} title="还没有审查记录" description="开始案审后，实际运行事件会保存在这里。" />}
            <ol className="space-y-4">
              {events.map((event, index) => (
                <li key={event.transport_id ?? event.seq ?? `event-${index}`} className="border-l-2 border-border pl-4">
                  <div className="mb-2 flex flex-wrap items-center gap-2 text-sm"><span className="font-semibold">{STAGE_ZH[event.stage] ?? event.stage}</span><span className="wb-badge">{EVT_ZH[event.event_type] ?? event.event_type}</span></div>
                  <p className="wb-detail-copy">{event.message ?? `${event.action ?? ""} ${event.detail ?? ""}`}</p>
                  {event.stage === "auditor" && eventReviewTypes(event).length > 0 && <p className="wb-muted mt-2">审查材料：{eventReviewTypes(event).join("、")}</p>}
                  {Array.isArray(event.payload?.review_points) && event.payload.review_points.length > 0 && <p className="wb-muted mt-2">审查要点：{(event.payload.review_points as string[]).join("；")}</p>}
                  {event.stage === "corroboration" && event.event_type === "stage_completed" && <p className="mt-2 text-sm">{corroborationEventSummary(event)}</p>}
                  <p className="mt-2 text-xs text-muted-foreground">{event.ts ? `${formatTs(event.ts)} · +${elapsed(event.ts)}s · ` : ""}{event.seq === undefined ? "事件序号未提供" : `事件 ${event.seq}`}</p>
                </li>
              ))}
            </ol>
          </div>
        )}
      </DetailSheet>
    </div>
  );
}
