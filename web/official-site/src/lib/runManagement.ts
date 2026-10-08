import type { PipelineEvent, RunResult } from "@/api";

export function retrievalWarnings(events: PipelineEvent[], result: RunResult | null): string[] {
  return [...new Set([
    ...events.filter((event) => /没有命中|零命中|no.?hits|zero.?hits/i.test(event.message || "")).map((event) => event.message || ""),
    ...(result?.searchLogs || []).filter((log) => !log.hits.length).map((log) => `检索“${log.query}”未命中材料`),
    ...(result?.retrieval_hints || []).flatMap((hint) => {
      const terms = Array.isArray(hint.terms) ? hint.terms : [];
      return terms.filter((term) => term?.status === "not_found_in_parsed_materials")
        .map((term) => `${String(hint.element_id || "未知要件")}：关键词“${String(term.term)}”未命中材料`);
    }),
  ])];
}

export function isActiveRun(status: string): boolean {
  return ["queued", "running", "cancelling"].includes(status);
}

export function isExecutionEvent(event: PipelineEvent): boolean {
  return event.event_type === "execution_started"
    || (!['run', 'transport', 'done'].includes(event.stage)
      && !['run_queued', 'sequence_gap', 'stream_error'].includes(event.event_type));
}

export function applyRunManagementEvent(result: RunResult | null, event: PipelineEvent): RunResult | null {
  if (!result || !isActiveRun(result.status) || !isExecutionEvent(event)) return result;
  return {
    ...result,
    status: result.status === "queued" ? "running" : result.status,
    queue_position: null,
    current_stage: event.stage === "run" ? result.current_stage : event.stage,
  };
}

export function latestRunStage(events: PipelineEvent[], result: RunResult | null): string {
  const stageEvent = [...events].reverse().find((event) => isExecutionEvent(event) && event.stage !== "run");
  return stageEvent?.stage || result?.current_stage || "";
}

export function latestProgressMessage(events: PipelineEvent[]): string {
  return [...events].reverse().find((event) =>
    ["builder_progress", "review_progress", "stage_started"].includes(event.event_type)
    && typeof event.message === "string" && event.message.trim())?.message || "";
}
