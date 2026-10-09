// One human sentence per run state. done is not complete: completion_status decides the wording.
export function runStatusSentence(status?: string, completion?: string): string {
  switch (status) {
    case "queued": return "案审排队中";
    case "running": return "案审进行中";
    case "cancelling": return "正在取消";
    case "cancelled": return "运行已取消";
    case "interrupted": return "运行已中断";
    case "error": return "运行失败";
    case "done":
      return completion === "complete" ? "流程结束 · 待人工核定"
        : completion === "unverified" ? "结果待核验"
        : "流程未完成";
    default: return "运行状态未知";
  }
}

export function isActiveStatus(status?: string): boolean {
  return status === "queued" || status === "running" || status === "cancelling";
}

// Shared anchors are exact amounts (¥ prefix), ISO dates or names; also try the usual Chinese spellings.
export function anchorVariants(entity: string): string[] {
  const variants = new Set<string>([entity]);
  const amount = /^¥(\d+(?:\.\d+)?)$/.exec(entity);
  if (amount) {
    variants.add(amount[1]);
    const [whole, frac] = amount[1].split(".");
    variants.add(whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (frac ? `.${frac}` : ""));
    if (!frac && Number(whole) % 10000 === 0 && Number(whole) > 0) variants.add(`${Number(whole) / 10000}万`);
  }
  const date = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(entity);
  if (date) {
    const [, y, m, d] = date;
    variants.add(d ? `${y}年${Number(m)}月${Number(d)}日` : `${y}年${Number(m)}月`);
    variants.add(d ? `${y}年${m}月${d}日` : `${y}年${m}月`);
  }
  return [...variants].filter((item) => item.length > 1);
}

export type TextPiece = { text: string; hit: boolean };

export function highlightPieces(text: string, entities: string[]): TextPiece[] {
  const terms = [...new Set(entities.flatMap(anchorVariants))].sort((a, b) => b.length - a.length);
  if (!terms.length || !text) return [{ text, hit: false }];
  const pattern = new RegExp(`(${terms.map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "g");
  return text.split(pattern).filter((piece) => piece !== "").map((piece) => ({ text: piece, hit: terms.includes(piece) }));
}
