/* 印证 · 阅卷工作台前端（W-1）—— Vue3 CDN 版，无构建链。
 * 数据源全部来自 /api/v1（app/api/app.py）；SSE 直播流水线事件，
 * done 后拉全量结果渲染结论/覆盖/审计条；引用↔原文互跳为核心交互。
 */
"use strict";

const { createApp, ref, reactive, computed, nextTick } = Vue;

const API = "/api/v1";
const TYPE_ZH = { gap: "要件证据缺口", conflict: "材料间事实冲突", procedure: "取证程序瑕疵" };
const SEV_ZH = { high: "高", medium: "中", low: "低" };
const STAGE_ZH = { builder: "构建", auditor: "审计", reconciler: "核对",
                   adjudicator: "裁决", corroboration: "印证", jev: "判断门", done: "完成" };
const VERDICT_ZH = { covered: "已覆盖", partial: "部分覆盖", missing: "未覆盖",
                     not_applicable: "无需考察", disputed: "存在争议" };
const EVT_ZH = { stage_started: "开始", finding_intercepted: "拦截", finding_released: "放行",
                 stage_completed: "完成", run_completed: "终局", builder_progress: "生成中",
                 jev_review: "判断门复核", jev_degraded: "判断门降级" };

createApp({
  setup() {
    // ---- 状态 ----
    const cases = ref([]);
    const caseId = ref("A");
    const mockEnabled = ref(true);
    const running = ref(false);
    const events = ref([]);
    const findings = ref([]);
    const coverage = ref([]);
    const record = ref(null);
    const materials = ref([]);
    const matFilter = ref("");
    const tab = ref("all");
    const highlightId = ref("");
    const eventsBox = ref(null);
    const matEls = reactive({});
    let es = null;          // EventSource（组件级，不进响应式）

    // ---- 字典 ----
    const typeZh = TYPE_ZH, sevZh = SEV_ZH, stageZh = STAGE_ZH, verdictZh = VERDICT_ZH;

    // ---- 派生 ----
    const tabs = computed(() => [
      { key: "all", label: "全部", count: findings.value.length },
      { key: "gap", label: "缺口", count: findings.value.filter(f => f.type === "gap").length },
      { key: "conflict", label: "冲突", count: findings.value.filter(f => f.type === "conflict").length },
      { key: "procedure", label: "瑕疵", count: findings.value.filter(f => f.type === "procedure").length },
    ]);
    const filteredFindings = computed(() =>
      tab.value === "all" ? findings.value : findings.value.filter(f => f.type === tab.value));
    const filteredMaterials = computed(() => {
      const kw = matFilter.value.trim();
      return kw ? materials.value.filter(m => m.text.includes(kw) || m.material_id.includes(kw))
                : materials.value;
    });
    const coveragePct = computed(() => {          // 环形进度：已覆盖要件占比
      if (!coverage.value.length) return 0;
      const c = coverage.value.filter(cv => cv.verdict === "covered").length;
      return Math.round((c / coverage.value.length) * 100);
    });

    // ---- 初始化 ----
    async function init() {
      try {
        const flag = await (await fetch(`${API}/mock/enabled`)).json();
        mockEnabled.value = true;  // 公网安全默认：Mock 复演（真实模式手动勾选）
        await loadCases();
        await loadMaterials();
      } catch (e) {
        console.error("初始化失败（后端未启动？）", e);
      }
    }

    async function loadCases() {
      const data = await (await fetch(`${API}/cases`)).json();
      cases.value = data.items;
      if (!cases.value.find(c => c.case_id === caseId.value) && cases.value.length) {
        caseId.value = cases.value[0].case_id;
      }
    }

    async function loadMaterials() {
      const data = await (await fetch(`${API}/cases/${caseId.value}/materials?limit=500`)).json();
      materials.value = data.items;
    }

    // ---- 起跑 + SSE ----
    async function startRun() {
      if (running.value) return;
      running.value = true;
      events.value = [];
      findings.value = [];
      coverage.value = [];
      record.value = null;
      try {
        const resp = await fetch(`${API}/cases/${caseId.value}/runs`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mock: mockEnabled.value }),
        });
        if (!resp.ok) throw new Error(`起跑失败 ${resp.status}: ${(await resp.json()).detail}`);
        const { run_id } = await resp.json();
        openStream(run_id);
      } catch (e) {
        events.value.push({ seq: 0, stage: "done", action: "起跑失败", detail: String(e.message || e) });
        running.value = false;
      }
    }

    function openStream(runId) {
      if (es) es.close();
      es = new EventSource(`${API}/runs/${runId}/events`);
      es.addEventListener("pipeline", (ev) => {
        events.value.push(JSON.parse(ev.data));
        nextTick(() => {                       // 事件区自动滚底
          const box = eventsBox.value;
          if (box) box.scrollTop = box.scrollHeight;
        });
      });
      es.addEventListener("done", async () => {
        es.close(); es = null;
        await loadResult(runId);
        running.value = false;
      });
      es.addEventListener("error", (ev) => {
        if (!ev.data) return;                  // 原生断连（浏览器将带 Last-Event-ID 自动重连）
        es.close(); es = null;                 // 服务端 error 事件：运行失败，终止
        const payload = JSON.parse(ev.data);
        events.value.push({ seq: events.value.length, stage: "done",
                            action: "运行失败", detail: payload.detail });
        running.value = false;
      });
    }

    async function loadResult(runId) {
      // D20：findings 专用端点 + 全量端点（coverage/audit/search_logs）分头取
      const [f, d] = await Promise.all([
        fetch(`${API}/runs/${runId}/findings`).then(r => r.json()),
        fetch(`${API}/runs/${runId}`).then(r => r.json()),
      ]);
      findings.value = f.items;
      coverage.value = d.coverage;
      record.value = d.audit;
    }

    // ---- 溯源互跳 ----
    function jumpToMaterial(materialId) {
      highlightId.value = materialId;
      matFilter.value = "";                    // 清过滤，确保目标可见
      nextTick(() => {
        const el = matEls[materialId];
        if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
      });
    }
    function selectFinding() { /* 卡片整体点击留给折叠/详情（P1），当前空操作 */ }

    init();                                  // 挂载即拉案例列表/Mock 开关/卷宗材料

    return {
      cases, caseId, mockEnabled, running, events, findings, coverage, record,
      materials, matFilter, tab, highlightId, eventsBox, matEls,
      typeZh, sevZh, stageZh, verdictZh, evtZh: EVT_ZH,
      tabs, filteredFindings, filteredMaterials, coveragePct,
      startRun, jumpToMaterial, selectFinding,
    };
  },
}).mount("#app");
