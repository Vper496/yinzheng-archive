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
