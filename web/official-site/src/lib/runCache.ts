/* 模块级案审结果缓存——切模块不丢数据，下游模块共享同一份结果。
   常驻挂载（keep-alive）后下游模块不再随切换重挂，写入时主动广播通知重读 */
import type {
  Material,
  PipelineEvent,
  RunResult,
  RunTimelineEvent,
} from "@/api";

export interface CachedRun extends RunResult {
  runId: string;
  workspaceKey: string;
  events: PipelineEvent[];
  timeline: RunTimelineEvent[];
  materials: Material[];
  timestamp: number;
}

const _cache = new Map<string, CachedRun>();
const _listeners = new Set<() => void>();

// 仅保存运行编号，不保存卷宗、结果或口令。匿名会话沿用其独立口令恢复。
const POINTER_PREFIX = "yinzheng:recent-run:";
export function rememberRun(workspaceKey: string, runId: string): void {
  if (!workspaceKey.startsWith("case:")) return;
  try { window.localStorage.setItem(POINTER_PREFIX + workspaceKey, runId); } catch { /* 禁用存储时仍可查历史。 */ }
}
export function rememberedRun(workspaceKey: string): string | null {
  if (!workspaceKey.startsWith("case:")) return null;
  try { return window.localStorage.getItem(POINTER_PREFIX + workspaceKey); } catch { return null; }
}

export function getCachedRun(workspaceKey: string): CachedRun | null {
  return _cache.get(workspaceKey) ?? null;
}

export function setCachedRun(data: CachedRun): void {
  _cache.set(data.workspaceKey, data);
  rememberRun(data.workspaceKey, data.runId);
  _listeners.forEach((fn) => fn());
}

export function clearRunCache(workspaceKey?: string): void {
  if (workspaceKey) _cache.delete(workspaceKey);
  else _cache.clear();
  _listeners.forEach((fn) => fn());
}

/* 订阅缓存变更（案审完成/清空时触发），返回退订函数 */
export function subscribeRunCache(fn: () => void): () => void {
  _listeners.add(fn);
  return () => {
    _listeners.delete(fn);
  };
}
