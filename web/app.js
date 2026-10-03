/* 本地 Vue 工作台：状态和原文绑定同一 run，访问令牌只保存在内存。 */
"use strict";
const { createApp, ref, reactive, computed, nextTick, watch, onBeforeUnmount } = Vue;
const API = "/api/v1";
const TYPE_ZH = { gap: "要件证据缺口", conflict: "材料间事实冲突", procedure: "取证程序瑕疵" };
const SEV_ZH = { high: "高", medium: "中", low: "低" };
const STAGE_ZH = { builder: "事实与候选", structural_auditor: "来源结构审核", reconciler: "确定性核对",
  auditor: "语义复核", scoped_review: "逐候选复核", coverage_review: "覆盖审核", adjudicator: "去重与排序",
  corroboration: "候选关联", checkpoint_persistence: "检查点保存", jev: "可选路由", done: "流程终态",
  run: "案审完整性", transport: "事件传输" };
const VERDICT_ZH = { covered: "已覆盖（待人工审定）", partial: "部分覆盖", missing: "未覆盖",
  not_applicable: "不适用", disputed: "存在争议" };
const EVT_ZH = { stage_started: "开始", finding_intercepted: "拦截", finding_released: "结构放行",
  stage_completed: "阶段结束", run_completed: "结果形成", builder_progress: "进度", jev_review: "路由记录",
  jev_degraded: "路由保留", sequence_gap: "事件缺口", run_terminal: "运行结束", run_error: "运行中断/失败" };
const STATUS_ZH = { queued: "排队中", running: "运行中", done: "运行结束", interrupted: "已中断",
  error: "失败", complete: "流程完整（待人工审定）", incomplete: "未完成", unverified: "待核验",
  unknown: "未知", in_progress: "进行中", partial: "部分", pending: "待确认", mock: "Mock 示例",
  skipped_mock: "Mock 未执行", not_requested: "未请求", not_emitted: "未提供", saved: "已保存" };

createApp({
  setup() {
    const cases = ref([]), caseId = ref("A"), mockEnabled = ref(true), running = ref(false);
    const events = ref([]), findings = ref([]), coverage = ref([]), record = ref(null);
    const materials = ref([]), matFilter = ref(""), tab = ref("all"), highlightId = ref("");
    const eventsBox = ref(null), matEls = reactive({});
    const health = ref(null), detail = ref(null), runId = ref(""), error = ref("");
    const seqGaps = ref([]), eventsTruncated = ref(0), tokenInput = ref(""), tokenConfigured = ref(false);
    let memoryToken = "", version = 0, activeController = null;
    const statusZh = (value) => STATUS_ZH[value] || value || "未返回";
    const selectedCase = computed(() => cases.value.find((item) => item.case_id === caseId.value));
    const reviewReady = computed(() => health.value?.model_readiness?.review_ready_for_real === true);
    const documentReady = computed(() => health.value?.model_readiness?.document_ready === true);
    const pending = computed(() => detail.value?.pending_review || []);
    const stageStatuses = computed(() => detail.value?.stage_statuses || {});
    const coverageReviewed = computed(() => coverage.value.filter((item) =>
      item.verdict != null && item.coverage_state === "aggregated").length);
    const coverageLabel = (item) => item.verdict == null || item.coverage_state !== "aggregated"
      ? "待核验" : VERDICT_ZH[item.verdict] || "未知状态";
    const tabs = computed(() => [
      { key: "all", label: "全部", count: findings.value.length },
      ...["gap", "conflict", "procedure"].map((key) => ({ key,
        label: ({ gap: "缺口", conflict: "冲突", procedure: "瑕疵" })[key],
        count: findings.value.filter((item) => item.type === key).length })),
    ]);
    const filteredFindings = computed(() => tab.value === "all" ? findings.value
      : findings.value.filter((item) => item.type === tab.value));
    const filteredMaterials = computed(() => {
      const keyword = matFilter.value.trim();
      return keyword ? materials.value.filter((item) => item.text.includes(keyword)
        || item.material_id.includes(keyword)) : materials.value;
    });
    const runStatus = computed(() => !detail.value ? (running.value ? "案审进行中" : "待命")
      : statusZh(detail.value.status) + " · " + statusZh(detail.value.completion_status) + " · 待人工核定");
    const inspection = computed(() => JSON.stringify({
      pending_review: pending.value, retrieval_hints: detail.value?.retrieval_hints || [],
      model_observations: detail.value?.model_observations || [], checkpoint: detail.value?.checkpoint || null,
      checkpoint_status: detail.value?.checkpoint_status, checkpoint_error_type: detail.value?.checkpoint_error_type,
      seq_gaps: seqGaps.value, result_snapshot: detail.value?.result_snapshot || null,
      fact_registry: detail.value?.fact_registry || null,
    }, null, 2));

    function headers(extra = {}) {
      const result = new Headers(extra);
      if (memoryToken) result.set("Authorization", "Bearer " + memoryToken);
      return result;
    }
    async function request(path, options = {}) {
      const response = await fetch(API + path, { ...options, headers: headers(options.headers) });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "请求失败：" + response.status);
      return body;
    }
    function reset() {
      version += 1;
      if (activeController) activeController.abort();
      activeController = null;
      running.value = false; events.value = []; findings.value = []; coverage.value = [];
      record.value = null; detail.value = null; runId.value = ""; materials.value = [];
      seqGaps.value = []; eventsTruncated.value = 0; highlightId.value = ""; error.value = "";
    }
    async function loadMaterials() {
      const currentVersion = version, currentCase = caseId.value;
      try {
        const body = await request("/cases/" + encodeURIComponent(currentCase) + "/materials?limit=500");
        if (version === currentVersion && !runId.value) materials.value = body.items || [];
      } catch (cause) {
        if (version === currentVersion) error.value = String(cause.message || cause);
      }
    }
    async function init() {
      const currentVersion = version;
      try {
        const [service, catalog] = await Promise.all([request("/health"), request("/cases")]);
        if (version !== currentVersion) return;
        health.value = service; cases.value = catalog.items || [];
        if (!selectedCase.value && cases.value.length) caseId.value = cases.value[0].case_id;
        else await loadMaterials();
      } catch (cause) {
        if (version === currentVersion) error.value = String(cause.message || cause);
      }
    }
    function applyToken() {
      memoryToken = tokenInput.value.trim(); tokenInput.value = "";
      tokenConfigured.value = Boolean(memoryToken); health.value = null; cases.value = [];
      reset(); void init();
    }
    function clearToken() { tokenInput.value = ""; applyToken(); }
    watch(caseId, () => { reset(); void loadMaterials(); });
    onBeforeUnmount(() => { version += 1; if (activeController) activeController.abort(); memoryToken = ""; });

    function appendEvent(event) {
      if (events.value.some((saved) => event.transport_id
        ? saved.transport_id === event.transport_id
        : !saved.transport_id && saved.seq === event.seq)) return;
      events.value.push(event);
      if (events.value.length > 2000) { events.value.shift(); eventsTruncated.value += 1; }
      nextTick(() => {
        const box = eventsBox.value;
        if (box && box.scrollHeight - box.scrollTop - box.clientHeight < 180) box.scrollTop = box.scrollHeight;
      });
    }
    async function startRun() {
      if (running.value || !selectedCase.value) return;
      reset(); running.value = true;
      const currentVersion = version, controller = new AbortController();
      activeController = controller;
      const isCurrent = () => version === currentVersion && activeController === controller && !controller.signal.aborted;
      let id = "", syncing = null, syncAgain = false;
      const syncResult = async () => {
        if (syncing) { syncAgain = true; return syncing; }
        syncing = (async () => {
          do {
            syncAgain = false;
            const encoded = encodeURIComponent(id);
            const [data, source] = await Promise.all([
              request("/runs/" + encoded, { signal: controller.signal }),
              request("/runs/" + encoded + "/materials", { signal: controller.signal }),
            ]);
            if (!isCurrent()) return;
            if (source.run_id !== id || data.run_id !== id) throw new Error("运行与冻结原文身份不一致。");
            let released = [];
            if (data.status === "done") released = (await request("/runs/" + encoded + "/findings", { signal: controller.signal })).items || [];
            if (!isCurrent()) return;
            detail.value = data; materials.value = source.items || [];
            findings.value = released; coverage.value = data.coverage || []; record.value = data.audit || null;
          } while (syncAgain && isCurrent());
        })();
        try { await syncing; } finally { syncing = null; }
      };
      try {
        const started = await request("/cases/" + encodeURIComponent(caseId.value) + "/runs", {
          method: "POST", signal: controller.signal, headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mock: mockEnabled.value, ...(selectedCase.value.crime_id ? { crime_id: selectedCase.value.crime_id } : {}) }),
        });
        if (!isCurrent()) return;
        id = started.run_id; runId.value = id;
        await syncResult();
        await streamEvents(id, controller.signal, isCurrent, async (name, transportId, payload) => {
          if (!isCurrent()) return;
          if (name === "pipeline") appendEvent(payload);
          else if (name === "gap") {
            seqGaps.value.push(payload);
            appendEvent({ transport_id: "gap:" + id + ":" + transportId + ":" + payload.after_seq + ":" + payload.next_available_seq,
              stage: "transport", event_type: "sequence_gap", payload,
              message: "事件已超出保留窗口；正在重读本轮状态，缺失事件不会补造。" });
            await syncResult();
          } else if (name === "done" || name === "error") {
            appendEvent({ transport_id: "terminal:" + id + ":" + name, stage: "transport",
              event_type: name === "done" ? "run_terminal" : "run_error", payload,
              message: name === "done" ? "服务端运行结束；请核对完整性与待核事项。" : String(payload.detail || "运行已中断或失败。") });
          }
        });
        await syncResult();
      } catch (cause) {
        if (isCurrent()) {
          error.value = String(cause.message || cause);
          if (id) {
            try { await syncResult(); } catch { if (isCurrent()) materials.value = []; }
          }
        }
      } finally {
        if (isCurrent()) { running.value = false; activeController = null; }
      }
    }
    async function streamEvents(id, signal, isCurrent, onFrame) {
      let cursor = "";
      for (let attempt = 0; attempt < 8; attempt += 1) {
        if (!isCurrent()) return;
        const extra = { Accept: "text/event-stream" };
        if (cursor) extra["Last-Event-ID"] = cursor;
        const response = await fetch(API + "/runs/" + encodeURIComponent(id) + "/events", { signal, headers: headers(extra) });
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          throw new Error(typeof body.detail === "string" ? body.detail : "事件流连接失败：" + response.status);
        }
        if (!response.body) throw new Error("浏览器无法读取事件流。");
        const reader = response.body.getReader(), decoder = new TextDecoder();
        let buffer = "";
        try {
          while (isCurrent()) {
            const chunk = await reader.read();
            buffer += decoder.decode(chunk.value, { stream: !chunk.done });
            if (buffer.length > 2_000_000) throw new Error("事件帧超过页面读取上限，请重新读取运行状态。");
            const frames = buffer.split(/\r?\n\r?\n/); buffer = frames.pop() || "";
            for (const frame of frames) {
              let name = "message", transportId = ""; const data = [];
              for (const line of frame.split(/\r?\n/)) {
                if (line.startsWith("event:")) name = line.slice(6).trim();
                else if (line.startsWith("id:")) transportId = line.slice(3).trim();
                else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
              }
              if (transportId) cursor = transportId;
              if (!data.length) continue;
              const payload = JSON.parse(data.join("\n"));
              if (name === "pipeline" && Number.isInteger(payload.seq)) cursor = String(payload.seq);
              await onFrame(name, transportId, payload);
              if (name === "done") return;
              if (name === "error") throw new Error(String(payload.detail || "运行中断或失败。"));
            }
            if (chunk.done) break;
          }
        } finally { await reader.cancel().catch(() => {}); reader.releaseLock(); }
        if (!isCurrent()) return;
        await new Promise((resolve, reject) => {
          const cancelled = () => { clearTimeout(timer); reject(new DOMException("已停止读取", "AbortError")); };
          const timer = setTimeout(() => { signal.removeEventListener("abort", cancelled); resolve(); }, Math.min(250 * (attempt + 1), 1500));
          signal.addEventListener("abort", cancelled, { once: true });
        });
      }
      throw new Error("事件流多次中断；已保留本轮信息，请重新读取状态。");
    }
    function jumpToMaterial(id) {
      highlightId.value = id; matFilter.value = "";
      nextTick(() => { const element = matEls[id]; if (element) element.scrollIntoView({
        behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center" }); });
    }
    void init();
    return { cases, caseId, mockEnabled, running, events, findings, coverage, record, materials,
      matFilter, tab, highlightId, eventsBox, matEls, health, detail, runId, error, pending,
      seqGaps, eventsTruncated, stageStatuses, runStatus, reviewReady, documentReady,
      tokenInput, tokenConfigured, applyToken, clearToken, coverageReviewed, coverageLabel, statusZh, inspection,
      typeZh: TYPE_ZH, sevZh: SEV_ZH, stageZh: STAGE_ZH, verdictZh: VERDICT_ZH, evtZh: EVT_ZH,
      tabs, filteredFindings, filteredMaterials, startRun, jumpToMaterial };
  },
}).mount("#app");
