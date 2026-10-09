import type { Finding, RunResult } from "../api";

export type ReviewFinding = Finding & { display_kind?: "mock_demo" };

function isFinding(value: unknown): value is Finding {
  if (!value || typeof value !== "object") return false;
  const item = value as Record<string, unknown>;
  return ["gap", "conflict", "procedure"].includes(String(item.type))
    && ["high", "medium", "low"].includes(String(item.severity))
    && typeof item.statement === "string" && item.statement.trim().length > 0
    && typeof item.rule_ref === "string"
    && Array.isArray(item.search_log_ids) && item.search_log_ids.every((id) => typeof id === "string")
    && Array.isArray(item.citations) && item.citations.every((citation) =>
      citation && typeof citation === "object"
      && typeof citation.material_id === "string"
      && typeof citation.quoted_text === "string"
      && typeof citation.state === "string");
}

export type PendingCase = { id: string; issue: string; preserve?: string; reason?: string; proposedType?: string; notShown: string[] };
export type PendingDiagnostic = { id: string; reason: string; count: number };

// pending_review mixes case questions with pipeline-completeness notices;办案人员 needs them apart.
export function pendingReviewGroups(result: Pick<RunResult, "mock" | "status" | "pending_review">): { cases: PendingCase[]; diagnostics: PendingDiagnostic[] } {
  const cases: PendingCase[] = [];
  const diagnostics: PendingDiagnostic[] = [];
  result.pending_review.forEach((item, index) => {
    const id = String(item.candidate_id ?? item.finding_id ?? `pending-${index + 1}`);
    const reason = typeof item.reason === "string" ? item.reason : "";
    if (result.mock === true && result.status === "done" && id.startsWith("mock-candidate-") && isFinding(item.original_finding)) return;
    const code = typeof item.reason_code === "string" ? item.reason_code : "";
    if (code.startsWith("builder_") || id.startsWith("builder-incomplete")) {
      const ids = [item.missing_element_ids, item.candidate_ids, item.fact_ids].find(Array.isArray) as unknown[] | undefined;
      diagnostics.push({ id, reason: reason || "部分构建结果不完整，相关要件需人工补查。", count: ids?.length ?? 0 });
      return;
    }
    const issue = [item.narrow_issue, item.statement, isFinding(item.original_finding) ? item.original_finding.statement : undefined, reason]
      .find((value): value is string => typeof value === "string" && value.trim().length > 0) ?? id;
    cases.push({
      id, issue,
      preserve: typeof item.preserve_point === "string" && item.preserve_point !== issue ? item.preserve_point : undefined,
      reason: reason && reason !== issue ? reason : undefined,
      proposedType: typeof item.proposed_type === "string" ? item.proposed_type : undefined,
      notShown: Array.isArray(item.not_shown_claims) ? item.not_shown_claims.map(String) : [],
    });
  });
  return { cases, diagnostics };
}

// Mock samples remain pending in the stored result; only their presentation changes.
export function reviewDisplayFindings(result: Pick<RunResult, "mock" | "status" | "findings" | "pending_review">): ReviewFinding[] {
  if (result.mock !== true || result.status !== "done") return result.findings;
  const rows: ReviewFinding[] = result.findings.map((finding) => ({ ...finding, display_kind: "mock_demo" }));
  for (const item of result.pending_review) {
    if (typeof item.candidate_id !== "string" || !item.candidate_id.startsWith("mock-candidate-")) continue;
    if (!isFinding(item.original_finding)) continue;
    rows.push({ ...item.original_finding, finding_id: item.candidate_id, display_kind: "mock_demo" });
  }
  return rows;
}
