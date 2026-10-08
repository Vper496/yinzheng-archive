type Props = {
  status: string; mock: boolean; stage: string; seconds: number;
  quietSeconds: number; message: string; queuePosition?: number | null;
  progress: { completed: number; total: number } | null;
};

export function RunWaitingState({ status, mock, stage, seconds, quietSeconds, message, queuePosition, progress }: Props) {
  const queued = status === "queued";
  const cancelling = status === "cancelling";
  const numeric = !queued && !cancelling ? progress : null;
  const title = cancelling ? "正在停止本轮审查" : queued ? "正在排队，等待开始" : mock ? "正在生成演示结果" : "真实大模型审查中";
  return <div className="wb-run-waiting" aria-label="审查等待进度" aria-busy="true">
    <div className="wb-run-waiting-heading">
      <span className="wb-run-spinner" aria-hidden="true" />
      <div className="wb-run-waiting-copy">
        <strong role="status">{title}</strong>
        <p>{queued ? `等待执行${typeof queuePosition === "number" ? `，队列第 ${queuePosition} 位` : ""}` : `当前阶段：${stage}`}</p>
      </div>
      <span className="wb-run-clock">已等待 {Math.floor(seconds / 60)} 分 {String(seconds % 60).padStart(2, "0")} 秒</span>
    </div>
    <div className={`wb-run-track ${numeric ? "" : "wb-run-track-indeterminate"}`}
      role="progressbar" aria-label={numeric ? "候选核对进度" : "等待服务端进度"}
      aria-valuemin={numeric ? 0 : undefined} aria-valuemax={numeric?.total}
      aria-valuenow={numeric?.completed}>
      <span style={numeric ? { transform: `scaleX(${numeric.completed / numeric.total})` } : undefined} />
    </div>
    <div className="wb-run-waiting-note" role="status">
      {cancelling ? "已请求取消，当前模型请求结束或超时后停止；不会继续后续阶段。"
        : queued ? "还未开始调用模型，轮到本轮后会自动继续。"
        : numeric ? `已核对 ${numeric.completed} / ${numeric.total} 项候选${numeric.completed === numeric.total ? "，仍在继续审查与汇总" : "，正在继续审查"}。这只是候选处理进度，不代表整案完成。`
        : "正在等待下一条阶段消息，收到后会自动更新。"}
    </div>
    {!queued && !cancelling && message && <p className="wb-run-waiting-message">{message}</p>}
    {!queued && !cancelling && quietSeconds >= 60 && <p className="wb-run-waiting-warning" role="status">已有 {quietSeconds} 秒没有新阶段消息，暂不能确认模型响应进展。可继续等待或取消本轮。</p>}
    <p className="wb-muted">{mock ? "演示结果生成后会显示在下方。" : "真实模型可能需要较长时间，暂不能给出准确预计时间。"}刷新页面可恢复本轮；等待动画不代表模型已返回结果。</p>
  </div>;
}
