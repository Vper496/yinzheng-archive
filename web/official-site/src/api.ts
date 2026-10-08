/* 印证 API 数据层 —— 与后端契约 /api/v1（印证/app/api/app.py）对齐。 */

const API = "/api/v1";
let memoryApiToken = "";

export function setApiAccessToken(token: string): void {
  const next = token.trim();
  if (next === memoryApiToken) return;
  memoryApiToken = next;
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("yinzheng:api-auth-updated", {
      detail: { configured: memoryApiToken.length > 0 },
    }));
  }
}

export function hasApiAccessToken(): boolean {
  return memoryApiToken.length > 0;
}

export interface CaseInfo {
  case_id: string;
  crime_id?: string;
  material_count: number;
  doc_types: Record<string, number>;
  has_mock_fixture: boolean;
}

export interface CaseWorkspace {
  kind: "case";
  id: string;
  label: string;
  crimeId?: string;
}

export interface SessionWorkspace {
  kind: "session";
  id: string;
  label: string;
  crimeId: string;
  sessionToken: string;
  materialIds: string[];
}

export type WorkspaceRef = CaseWorkspace | SessionWorkspace;

export function workspaceKey(workspace: WorkspaceRef): string {
  return `${workspace.kind}:${workspace.id}`;
}

export interface Material {
  material_id: string;
  doc_type: string;
  seq: number;
  text: string;
  page?: number;
  meta?: { text_origin?: string; requires_original_check?: boolean; source_region?: string; sheet?: string; table_row?: number } | null;
}

export interface MaterialPreview {
  material_id: string;
  doc_type: string;
  seq: number;
  preview: string;
  page?: number;
  text_origin?: "docx_text" | "pdf_text" | "ocr" | "text" | "spreadsheet";
  source_file?: string;
  source_region?: string;
  requires_original_check?: boolean;
}

export interface UploadFileReport {
  filename: string;
  material_count: number;
  character_count: number;
  pages: number[];
  doc_types: string[];
  regions: string[];
  ocr: boolean;
  warnings: string[];
}

export interface CrimeInfo {
  crime_id: string;
  crime_name: string;
  element_count: number;
}

export interface ApiHealth {
  status: string;
  mock: boolean;
  models: Record<string, boolean>;
  model_readiness?: {
    review_required_roles?: string[];
    review_configured?: Record<string, boolean>;
    review_ready_for_real?: boolean;
    document_required_role?: string;
    document_ready?: boolean;
    reachability?: string;
  };
  disclosure?: Record<string, unknown>;
}

export interface SessionDetail {
  session: {
    session_id: string;
    case_id: "BLIND";
    crime_id: string;
    label: string;
    anonymous: boolean;
    created_at: string;
    source_files: string[];
  };
  material_count: number;
  run_ids: string[];
}

export type FindingType = "gap" | "conflict" | "procedure";
export type Severity = "high" | "medium" | "low";

export interface Finding {
  finding_id: string;
  type: FindingType;
  dimension?: "legality" | "authenticity" | "relevance";
  severity: Severity;
  statement: string;
  citations: Citation[];
  rule_ref: string;
  search_log_ids: string[];
  remediation?: string;
  review_points?: string[];
  evidence_types?: string[];
}

export interface Citation {
  material_id: string;
  quoted_text: string;
  state: string;
  locator?: Record<string, unknown>;
}

export type Verdict = "covered" | "partial" | "missing" | "not_applicable" | "disputed";

export interface CoverageItem {
  element_id: string;
  requirements?: { desc?: string; law_basis?: string; [key: string]: unknown };
  verdict?: Verdict | null;
  coverage_state?: string;
  review_status?: string;
  review_rule_status?: string;
  rule_status?: string;
  human_approval?: { status?: string; required?: boolean };
  aggregation_status?: string;
  complete?: boolean;
  note?: string;
}

export interface AuditRecord {
  models: Record<string, string>;
  intercepted: number;
  conclusions_sha256: string;
}

export interface SearchLog {
  log_id: string;
  run_id: string;
  query: string;
  hits: { material_id: string; score: number }[];
  ts: string;
}

export interface ClosureSummary {
  closure_score?: number | null;
  closure_level?: string | null;
  deprecated_fields?: string[];
  total_elements?: number;
  assessed_elements?: number;
  element_counts?: Record<string, number>;
  elements_by_state?: Record<string, string[]>;
  review_elements?: string[];
  broken_elements?: string[];
  interpretation?: string;
}

export interface CorroborationPair {
  schema_version?: string;
  element_id: string;
  proposition: string;
  material_a: string;
  material_b: string;
  cross_type: boolean;
  strength?: string | null;
  deprecated_fields?: string[];
  shared_entities: string[];
  association_status?: string;
  support_status?: string;
  source_relationship?: string;
  source_independence?: string;
  doc_type_relation?: string;
  polarity_hint?: string;
  amount_normalization_status?: string;
  candidate_basis?: string[];
  builder_fact_ids?: string[];
  verbatim_witness_ids_a?: string[];
  verbatim_witness_ids_b?: string[];
}

export interface PipelineEvent {
  seq?: number;
  stage: string;
  event_type: string;
  transport_id?: string;
  payload?: Record<string, unknown>;
  message?: string;
  ts?: string;
  action?: string;
  detail?: string;
}

export interface RuleElement {
  element_id: string;
  desc?: string;
  law_basis?: string;
}

export interface ProcCheck {
  check: string;
  legal_basis?: string;
  consequence?: string;
}

export interface CrimeRules {
  crime_name?: string;
  law_ref?: string;
  elements: RuleElement[];
  procedure_checks?: ProcCheck[];
}

export interface RunTimelineEvent {
  schema_version?: string;
  date: string | null;
  date_precision?: string;
  date_status?: string;
  date_inferred?: boolean;
  year_inferred_from?: string | null;
  date_text?: string;
  kind: string;
  significance: string;
  significance_basis?: string;
  conflict_association_status?: string;
  material_id: string;
  quoted_text: string;
  quoted_text_status?: string;
  event_match_status?: string;
  amounts: string[];
  amount_status?: string;
  amount_omitted_count?: number | null;
}

export type RunLifecycleStatus = "queued" | "running" | "cancelling" | "cancelled" | "done" | "interrupted" | "error" | "unknown";
export type CompletionStatus = "complete" | "unverified" | "incomplete" | "unknown";

export interface SequenceGap {
  after_seq?: number;
  next_available_seq?: number;
  oldest_available_seq?: number | null;
  latest_available_seq?: number | null;
  resync_url?: string;
  missing_from?: number;
  missing_to?: number;
}

export interface RunResult {
  created_at?: string;
  started_at?: string;
  queue_position?: number | null;
  current_stage?: string;
  timeout_seconds?: number;
  run_id?: string;
  mock: boolean | null;
  status: RunLifecycleStatus;
  completion_status: CompletionStatus;
  stage_statuses: Record<string, string>;
  pending_review: Record<string, unknown>[];
  retrieval_hints: Record<string, unknown>[];
  model_observations: Record<string, unknown>[];
  checkpoint: Record<string, unknown> | null;
  checkpoint_status?: string;
  checkpoint_error_type?: string | null;
  seq_gaps: SequenceGap[];
  result_snapshot?: Record<string, unknown> | null;
  fact_registry?: Record<string, unknown> | null;
  findings: Finding[];
  coverage: CoverageItem[];
  record: AuditRecord | null;
  closure: ClosureSummary | null;
  corroboration: CorroborationPair[];
  searchLogs: SearchLog[];
}

export interface DocumentCitation {
  token: string;
  material_id: string;
  quoted_text: string;
  locator?: Record<string, unknown> | null;
  source_binding?: string;
  context_limit?: string;
}

export interface DocumentSubmission {
  document_id: string;
  run_id?: string;
  crime_id?: string;
  doc_type: string;
  status?: string;
  completion_status?: string;
  source_bound?: boolean;
  blocked_clauses?: Record<string, unknown>[];
  human_approval_status?: string;
  mock?: boolean;
  draft_qualification?: string;
  anchor_stats?: { total: number; verified: number; stripped: number };
}

export interface DocumentDetail extends DocumentSubmission {
  case_id: string;
  content_md: string;
  meta: {
    provider?: string;
    model?: string;
    status?: string;
    completion_status?: string;
    run_completion_status?: string;
    mock?: boolean;
    source_bound?: boolean;
    source_binding_status?: string;
    snapshot_integrity_status?: string;
    human_approval_required?: boolean;
    blocked_clauses?: Record<string, unknown>[];
    human_approval_status?: string;
    draft_qualification?: string;
    pending_review_count?: number;
    citations?: DocumentCitation[];
    anchor_stats?: { total: number; verified: number; stripped: number };
    [key: string]: unknown;
  };
}

function headersFor(workspace?: WorkspaceRef, headers?: HeadersInit): Headers {
  const result = new Headers(headers);
  if (memoryApiToken) result.set("Authorization", `Bearer ${memoryApiToken}`);
  if (workspace?.kind === "session") result.set("X-Session-Token", workspace.sessionToken);
  return result;
}

async function requestJson<T>(
  path: string,
  workspace?: WorkspaceRef,
  init: RequestInit = {},
): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    ...init,
    headers: headersFor(workspace, init.headers),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(body.detail ?? `请求失败：${response.status}`);
  }
  return response.json() as Promise<T>;
}

export async function fetchHealth(): Promise<ApiHealth> {
  return requestJson<ApiHealth>("/health");
}

export async function fetchCases(): Promise<CaseInfo[]> {
  const data = await requestJson<{ items?: CaseInfo[] }>("/cases");
  return data.items ?? [];
}

export async function fetchCrimeList(): Promise<CrimeInfo[]> {
  const data = await requestJson<{ items?: CrimeInfo[] }>("/rules");
  return data.items ?? [];
}

export async function fetchMaterials(caseId: string): Promise<Material[]> {
  const data = await requestJson<{ items?: Material[] }>(
    `/cases/${encodeURIComponent(caseId)}/materials?limit=500`,
  );
  return data.items ?? [];
}

export async function fetchMaterial(materialId: string, workspace: WorkspaceRef): Promise<Material> {
  return requestJson<Material>(`/materials/${encodeURIComponent(materialId)}`, workspace);
}

export async function fetchWorkspaceMaterials(workspace: WorkspaceRef): Promise<Material[]> {
  if (workspace.kind === "case") return fetchMaterials(workspace.id);
  if (!workspace.materialIds.length) return [];

  const materials: Material[] = [];
  for (let start = 0; start < workspace.materialIds.length; start += 8) {
    const batch = workspace.materialIds.slice(start, start + 8);
    materials.push(...await Promise.all(batch.map((id) => fetchMaterial(id, workspace))));
  }
  return materials; // 保留上传返回的文件/段落数值顺序，BLIND 编号不可按字符串排序。
}

export interface RunMaterialsSnapshot {
  run_id: string;
  case_id: string;
  crime_id: string;
  items: Material[];
}

export async function fetchRunMaterials(
  runId: string,
  workspace: WorkspaceRef,
): Promise<RunMaterialsSnapshot> {
  return requestJson<RunMaterialsSnapshot>(
    `/runs/${encodeURIComponent(runId)}/materials`, workspace,
  );
}

export async function fetchRules(crimeId: string): Promise<CrimeRules> {
  const data = await requestJson<CrimeRules>(`/rules/${encodeURIComponent(crimeId)}`);
  return {
    crime_name: data.crime_name ?? "",
    law_ref: data.law_ref ?? "",
    elements: data.elements ?? [],
    procedure_checks: data.procedure_checks ?? [],
  };
}

export async function fetchSessionDetail(workspace: SessionWorkspace): Promise<SessionDetail> {
  return requestJson<SessionDetail>(`/sessions/${encodeURIComponent(workspace.id)}`, workspace);
}

export async function deleteSession(workspace: SessionWorkspace): Promise<void> {
  await requestJson(`/sessions/${encodeURIComponent(workspace.id)}`, workspace, { method: "DELETE" });
}

export async function updateFileType(workspace: SessionWorkspace, filename: string, docType: string): Promise<UploadFileReport> {
  const result = await requestJson<{ file: UploadFileReport }>(`/sessions/${encodeURIComponent(workspace.id)}/file-type`, workspace, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ filename, doc_type: docType }),
  });
  return result.file;
}

export async function createSession(
  crimeId: string,
  label: string,
  files: File[],
): Promise<{ workspace: SessionWorkspace; total: number; materials: MaterialPreview[]; files: UploadFileReport[] }> {
  const form = new FormData();
  form.append("crime_id", crimeId);
  form.append("label", label);
  for (const file of files) form.append("files", file);

  const data = await requestJson<{
    session_id: string;
    session_token: string;
    crime_id: string;
    label: string;
    total: number;
    materials: MaterialPreview[];
    files?: UploadFileReport[];
  }>("/sessions", undefined, { method: "POST", body: form });
  const workspace: SessionWorkspace = {
    kind: "session",
    id: data.session_id,
    label: data.label || `匿名卷宗 ${new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })}`,
    crimeId: data.crime_id,
    sessionToken: data.session_token,
    materialIds: data.materials.map((m) => m.material_id),
  };
  return { workspace, total: data.total, materials: data.materials, files: data.files ?? [] };
}

export async function startRun(workspace: WorkspaceRef, mock: boolean): Promise<string> {
  const path = workspace.kind === "session"
    ? `/sessions/${encodeURIComponent(workspace.id)}/runs`
    : `/cases/${encodeURIComponent(workspace.id)}/runs`;
  const data = await requestJson<{ run_id: string }>(path, workspace, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mock, ...(workspace.crimeId ? { crime_id: workspace.crimeId } : {}) }),
  });
  return data.run_id;
}

export async function fetchResult(runId: string, workspace: WorkspaceRef): Promise<RunResult> {
  const encodedRunId = encodeURIComponent(runId);
  const detail = await requestJson<{
    run_id?: string;
    status?: string;
    created_at?: string;
    started_at?: string;
    queue_position?: number | null;
    current_stage?: string;
    timeout_seconds?: number;
    completion_status?: string;
    stage_statuses?: Record<string, string>;
    mock?: boolean;
    coverage?: CoverageItem[];
    audit?: AuditRecord | null;
    closure?: ClosureSummary;
    corroboration?: CorroborationPair[];
    search_logs?: SearchLog[];
    pending_review?: Record<string, unknown>[];
    retrieval_hints?: Record<string, unknown>[];
    model_observations?: Record<string, unknown>[];
    checkpoint?: Record<string, unknown> | null;
    checkpoint_status?: string;
    checkpoint_error_type?: string | null;
    result_snapshot?: Record<string, unknown> | null;
    fact_registry?: Record<string, unknown> | null;
  }>(`/runs/${encodedRunId}`, workspace);
  const base = {
    created_at: detail.created_at,
    started_at: detail.started_at,
    queue_position: detail.queue_position,
    current_stage: detail.current_stage,
    timeout_seconds: detail.timeout_seconds,
    run_id: detail.run_id ?? runId,
    mock: detail.mock ?? null,
    status: (detail.status as RunLifecycleStatus | undefined) ?? "unknown",
    completion_status: (detail.completion_status as CompletionStatus | undefined) ?? "incomplete",
    stage_statuses: detail.stage_statuses ?? {},
    pending_review: detail.pending_review ?? [],
    retrieval_hints: detail.retrieval_hints ?? [],
    model_observations: detail.model_observations ?? [],
    checkpoint: detail.checkpoint ?? null,
    checkpoint_status: detail.checkpoint_status,
    checkpoint_error_type: detail.checkpoint_error_type,
    result_snapshot: detail.result_snapshot ?? null,
    fact_registry: detail.fact_registry ?? null,
    seq_gaps: [] as SequenceGap[],
  };

  if (base.status !== "done") {
    return {
      ...base,
      findings: [],
      coverage: detail.coverage ?? [],
      record: detail.audit ?? null,
      closure: detail.closure ?? null,
      corroboration: detail.corroboration ?? [],
      searchLogs: detail.search_logs ?? [],
    };
  }

  const [findings, corroboration] = await Promise.all([
    requestJson<{
      items?: Finding[];
      pending_review?: Record<string, unknown>[];
      completion_status?: string;
      stage_statuses?: Record<string, string>;
    }>(`/runs/${encodedRunId}/findings`, workspace),
    requestJson<{ items?: CorroborationPair[]; closure?: ClosureSummary }>(
      `/runs/${encodedRunId}/corroboration`, workspace,
    ),
  ]);
  return {
    ...base,
    pending_review: findings.pending_review ?? base.pending_review,
    completion_status: (findings.completion_status as CompletionStatus | undefined) ?? base.completion_status,
    stage_statuses: findings.stage_statuses ?? base.stage_statuses,
    findings: findings.items ?? [],
    coverage: detail.coverage ?? [],
    record: detail.audit ?? null,
    closure: corroboration.closure ?? detail.closure ?? null,
    corroboration: corroboration.items ?? [],
    searchLogs: detail.search_logs ?? [],
  };
}

export interface RunSummary {
  run_id: string;
  status: RunLifecycleStatus;
  mock: boolean;
  created_at: string;
  completion_status?: string;
}
export async function fetchRunHistory(workspace: WorkspaceRef): Promise<RunSummary[]> {
  const query = new URLSearchParams({ [workspace.kind === "case" ? "case_id" : "session_id"]: workspace.id, limit: "50" });
  const data = await requestJson<{ items?: RunSummary[] }>(`/runs?${query}`, workspace);
  return data.items ?? [];
}
export async function cancelRun(runId: string, workspace: WorkspaceRef): Promise<void> {
  await requestJson(`/runs/${encodeURIComponent(runId)}/cancel`, workspace, { method: "POST" });
}

export async function fetchRunTimeline(
  runId: string,
  workspace: WorkspaceRef,
): Promise<RunTimelineEvent[]> {
  const data = await requestJson<{ events?: RunTimelineEvent[] }>(
    `/runs/${encodeURIComponent(runId)}/timeline`, workspace,
  );
  return data.events ?? [];
}

export async function streamRunEvents(
  runId: string,
  workspace: WorkspaceRef,
  onEvent: (event: PipelineEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  let lastEventId = "";
  let completed = false;
  let attempt = 0;
  const url = `${API}/runs/${encodeURIComponent(runId)}/events`;

  while (!completed && attempt < 8) {
    if (signal.aborted) throw new DOMException("案审已取消", "AbortError");
    const headers = headersFor(workspace, { Accept: "text/event-stream" });
    if (lastEventId) headers.set("Last-Event-ID", lastEventId);
    const response = await fetch(url, { headers, signal });
    if (!response.ok) {
      const body = await response.json().catch(() => ({ detail: response.statusText }));
      throw new Error(body.detail ?? `事件流连接失败：${response.status}`);
    }
    if (!response.body) throw new Error("浏览器不支持读取案审事件流");

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let terminalFrame = false;
    try {
      while (true) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value, { stream: !done });
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop() ?? "";
        for (const frame of frames) {
          let eventName = "message";
          let eventId = "";
          const dataLines: string[] = [];
          for (const line of frame.split(/\r?\n/)) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("id:")) eventId = line.slice(3).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
          }
          const raw = dataLines.join("\n");
          if (eventId) lastEventId = eventId;
          if (eventName === "pipeline" && raw) {
            const event = JSON.parse(raw) as PipelineEvent;
            if (event.seq !== undefined) lastEventId = String(event.seq);
            onEvent(event);
          } else if (eventName === "gap") {
            const payload = (raw ? JSON.parse(raw) : {}) as SequenceGap;
            const after = payload.after_seq;
            const next = payload.next_available_seq ?? (
              payload.oldest_available_seq == null ? undefined : payload.oldest_available_seq
            );
            const missingFrom = typeof after === "number" ? after + 1 : undefined;
            const missingTo = typeof next === "number" ? next - 1 : undefined;
            const message = typeof missingFrom === "number" && typeof missingTo === "number" && missingTo >= missingFrom
              ? `事件序号 ${missingFrom}–${missingTo} 缺失；已按后端游标继续，需重新读取运行状态。`
              : "事件序号与后端保留窗口不一致；需重新读取运行状态。";
            onEvent({
              seq: /^\d+$/.test(eventId) ? Number(eventId) : undefined,
              transport_id: `gap:${runId}:${eventId || `${after ?? "?"}:${next ?? "?"}`}`,
              stage: "transport",
              event_type: "sequence_gap",
              payload: { ...payload, missing_from: missingFrom, missing_to: missingTo },
              message,
            });
          } else if (eventName === "done") {
            const payload = (raw ? JSON.parse(raw) : {}) as Record<string, unknown>;
            const completion = String(payload.completion_status ?? "incomplete");
            onEvent({
              seq: /^\d+$/.test(eventId) ? Number(eventId) : undefined,
              transport_id: `terminal:${runId}:done`,
              stage: "done",
              event_type: "run_terminal",
              payload: { ...payload, status: payload.status ?? "done" },
              message: `服务端运行结束；结果状态：${completion}，仍需人工核定。`,
            });
            completed = true;
            terminalFrame = true;
            break;
          } else if (eventName === "error") {
            if (!raw) continue;
            const payload = JSON.parse(raw) as Record<string, unknown>;
            const status = String(payload.status ?? "error");
            const detail = String(payload.detail ?? "案审运行失败");
            if (status === "cancelled") {
              onEvent({ stage: "run", event_type: "run_terminal", transport_id: `terminal:${runId}:cancelled`, payload, message: "本轮运行已取消。" });
              completed = true; terminalFrame = true; break;
            }
            onEvent({
              seq: /^\d+$/.test(eventId) ? Number(eventId) : undefined,
              transport_id: `terminal:${runId}:${status}`,
              stage: "transport",
              event_type: "run_error",
              payload,
              message: status === "interrupted" ? `运行已中断：${detail}` : `运行失败：${detail}`,
            });
            throw new Error(detail);
          }
        }
        if (done || terminalFrame) break;
      }
    } finally {
      reader.releaseLock();
    }
    if (!completed) {
      attempt += 1;
      await new Promise<void>((resolve, reject) => {
        const timer = window.setTimeout(resolve, Math.min(250 * attempt, 1500));
        signal.addEventListener("abort", () => {
          window.clearTimeout(timer);
          reject(new DOMException("案审已取消", "AbortError"));
        }, { once: true });
      });
    }
  }
  if (!completed) throw new Error("案审事件流中断，请重新查看案件审查并重试");
}

/* 上传并替换正式案例 A/B/C 的材料；动态卷宗必须使用 createSession。 */
export async function uploadCase(
  caseId: string,
  files: File[],
): Promise<{ total: number; materials: MaterialPreview[]; files?: UploadFileReport[] }> {
  const form = new FormData();
  form.append("case_id", caseId);
  for (const file of files) form.append("files", file);
  return requestJson("/cases", undefined, { method: "POST", body: form });
}

export async function generateDocument(runId: string, workspace: WorkspaceRef): Promise<DocumentSubmission> {
  return requestJson<DocumentSubmission>(
    `/runs/${encodeURIComponent(runId)}/document`, workspace, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ doc_type: "起诉意见书" }),
    },
  );
}

export async function fetchDocument(documentId: string, workspace: WorkspaceRef): Promise<DocumentDetail> {
  return requestJson<DocumentDetail>(`/documents/${encodeURIComponent(documentId)}`, workspace);
}
