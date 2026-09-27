# 毕鑫 · progress（三件套）

> ZCode 每次开工读此文件续上下文，收工更新。最近在上，旧的往下沉。

## task_plan（当前）

> **优先级纪律（D13/D14）：P0 数据地基 → API+Mock → Jev 门 → web 视图。数据没出完不写页面。**
> **框架定稿（2026-09-22 头脑风暴）：两条外部依赖链全部解耦——语料自备 3 部核心法先打通管线；
> 罪名 YAML 先 crime224 走通送审全流程；Mock 与 P0 后半段并行（全队解耦器）；Jev 只做可插后端不进关键路径。**

### P0 数据地基（主线，9/22–9/30）

- [~] **P0-1 Material 契约定稿**（Task1+2 完成于 2026-09-22 夜，ce7b3b2）：
      ✅ Task1 ruff 工程化+全仓 lint 清零（顺手清了刘政骨架 6 处机械问题，非 P1 项）；
      ✅ Task2 Material 加固（case_id 三值冻结/编号三段校验/source_file 目录/page/seq/text 拒收制，
      tests/test_material_contract.py 8 用例先红后绿，全量 12 passed，CLI 冒烟不变）；
      ✅ Task3 刘政仲裁通过（D18）：五条规则全批+不定长裁定；§1 已定稿 v1.0（b40811c）。
      ingest 适配登记（P0-3 执行时遵守）：分段落号不补零、禁 material_id 字符串排序（按数值段比较）。
- [x] **P0-2 核心法 RAG 链路**（688d619，2026-09-23）：bootstrap 语料（刑法452+刑诉法308，CC0 ce5e48b
      镜像取档）→ article 整条切分 → BM25 真实检索（jieba+rank_bm25）→ orchestrator Stage0 要件日志
      真分数入 SearchLog——**P1-② 假检索坑已填**（CLI 冒烟：elm3 命中审计报告 0.82 分）。
      notes：①程序规定不在语料库（部门规章），待补录；②chromadb+BGE 以 vector_backend 可插预留
      （YINZHENG_VECTOR=1，P2 演示站阶段启用）——BM25 已是真检索，向量是增强不是前提；
      ③**已修复上游缺陷**：raw 刑法快照实际为 2009-08-27 版本；LawIndex 改用国家法律法规数据库 2020 整编文本
      并叠加刑法修正案（十二）（2024-03-01 生效），raw 快照仍原样保留，详见本日志 2026-09-27。
- [x] **P0-3 卷宗解析 ingest**（4b7eed1，2026-09-23）：parse_docx/ingest_dir——段落级切分（空白段
      跳过不占号）、不定长编号（D18）、文件名→九值类型映射（被害人陈述→询问笔录）、meta 加权槽位
      （金额/日期/问答角色）；红线：text 不清洗不改写（怪字符保真已测）。5 用例，33 passed 全绿。
      局限：v1 只读正文段落（五册模板均段落式），表格型 P1 按需扩展
- [x] **P0-4 案例生成器+缺陷注入**：三案例 JSON+ground truth 刘政线交付；docx 合成生成器补完
      （713409b）——A8/B14/C13 份真 Word 卷宗入仓 data/cases/*/docx/，与解析器互为逆变换、
      对账全过（编号按 D18 数值等价）。重生成：python -m app.ingest.generator --all
- [ ] **P0-5 规则表首批**：crime224 YAML 走通「符景源资料卡→定稿→蒋南飞送审」全流程；crime266/crime176 并行补

### P0.5 API 与 Mock（与 P0-3~5 并行，9/27–10/3）

- [x] **A-1 FastAPI 骨架+Mock 模式**（0f1c3f9，2026-09-23 提前完成）：契约端点落地 `/api/v1`
      （health/mock开关/cases 列表+docx上传/materials 分页+单条/rules/POST 起跑/findings/全量结果）；
      文书+时间线 501 not_implemented 明示未到；Mock 三通（无Key自动/单次 mock=true/全局 FORCE_MOCK）；
      复放数据=案例A真实首跑固化（mock_reply.json，L:elmN 占位重映射）→ Mock 案审 8 结论全链路通过、
      Mock 身份如实入审计账；B/C 无复放→如实空+完整性门退回（诚实空态也是演示素材）。
      契约新增 GET /runs/{id}（coverage/审计记录/检索日志全量，前端覆盖看板需要）——待刘政仲裁入册
- [x] **A-2 SSE 事件流**（同 0f1c3f9）：orchestrator 拆 review_iter 生成器（CLI/API 共用单实现，
      事件边产生边吐=真流非回放）；子模块事件 seq 重编全局递增；Last-Event-ID 断线重连
      （实测发 1 回 2、3）+ RunStore 500 条缓存；blocked（Auditor 拦截）事件走同一 pipeline 通道，
      前端按 stage 分发即可——契约 §6 方向仲裁项未动，PipelineEvent 字段原样

### P1（P0 验收后，10/1–10/7）

- [ ] **J-1 Jev 门四插槽（LLM 先行）**：coverage_verdict/citation_support/severity_score/escalate 接口+降级
      （jev_degraded）；Jev 是插槽的另一个后端，P1 用案例A实测定档（D6），不达标只留 escalate 低频位
- [~] **W-1 web/core 骨架**（2862cef，2026-09-23 核心完成）：「阅卷工作台」三区联动单页
      （SSE 直播/结论清单三型 tab/原文溯源互跳前半+覆盖灯+审计条），Vue3 本地 vendor 内置
      断网可跑、无构建链；浏览器实测全流程通过（起跑→事件流→结论→引用高亮）。
      余量：ECharts 时间线/资金图、原文→结论回跳、问答小窗、页脚合成数据标注——转 W-2
- [ ] **W-2 三视图**：结论列表/材料溯源高亮/时间线；Playwright 自测
- [ ] **W-3 文书编辑导出**：起诉意见书编辑+锚点高亮+导出（依赖刘政文书链路）
- [ ] **E-1 评测脚本 v1**：消融三线；数字只出自 tests/evals（纪律 6，未实跑不进任何交付物）

### 支线（不占关键路径）

- [ ] **S-1 域名+ICP 备案**：本周提交（1–3 周长周期）；备案期间裸IP:8443 兜底（D5），校园网实测两条路径
- [x] **S-2a 审查：刘政 agents/evidence PR 已审通过并合入 main**（f0aba85，2026-09-22；P1 必改 5 条+契约
      定向+小清理已转刘政名下 liuzheng.md）
- [ ] **S-2b 审查：符景源资料卡与语料 PR 我审**（定稿）——随到随审，不积压
- [ ] **S-3 设计文档（交件）**：doc-coauthoring 起草 → humanizer-academic-zh 去 AI 味 → document-quality-standards 终检
- [ ] **S-4 减压阀**：web 视图忙不过来时下放符景源照 core 规格生成、我审（卡住就往刘政扔，别硬扛）

## progress（日志）

- 2026-09-27 审核 C 提交的抢劫罪（刑法263）与敲诈勒索罪（刑法274）材料；第二份总体法律结构成立，
  需把“50%情形为从重情节”改为“数额较大标准可按50%认定”（解释第2条七项），被害人过错是解释第6条；
  数额标准以各省依法确定并获批的具体标准为准。查明 LawIndex 原始刑法 JSON 仍是 2009-08-27 版本，
  并非 C 所称“2021版 bootstrap”；已新增官方现行覆盖文件（505 条，纳入新增条文并叠加修正案（十二）七条修改），
  保留 raw 文件未动。人工法源核对仍待蒋老师抽查；本地运行验证结果随分支记录。
- 2026-09-23 D20/D21 两裁决执行完毕（5416904）：事件结构切 event_type/payload/message 五枚举
      （Auditor 逐条 finding_released、完整性门/去重并入 run_completed payload）、run detail 定形
      coverage+audit+search_logs；契约 §6 回填+decisions 记账+前端/CLI/测试全链路同步，
      浏览器复测过（14 事件含放行×8）。同轮收 B 席 B/C 诚实基线（A=5/5、B=3/5、C=3/5）。
- 2026-09-23 P0.5 提前完工（0f1c3f9）：FastAPI+SSE+Mock 三通，45 测试全绿+真服务冒烟。
      关键拆法：review_iter 生成器让 CLI 与 SSE 共用单一流水线；Mock 复放用真实首跑输出固化
      （检索日志 id 换 L:elmN 占位、运行时重映射到当次日志），Mock 模式确定性可演示且零成本。
      坑：app.py 有 `from __future__ import annotations` 时 Pydantic 请求模型必须模块级定义
      （函数体内定义 → 注解解析不到 → body 参数退化成 query → 422）。
- 2026-09-22 头脑风暴定任务框架：筛选 73 项技能库（6 项常驻 + 按需取用）；拍板 4 项（技能方案/落盘方式/
  bge-small-zh+chromadb 选型/自备 3 部核心法）；task_plan 重排为 P0/P0.5/P1/支线 四线框架；
  P0-1 实现计划入库 `docs/plans/2026-09-22-material-contract-finalize.md`（依 f0aba85 骨架调整为 schemas.py 加固路线）。
- 2026-09-22 审查并合并刘政 feat/agents-evidence-skeleton（862 行：三角色流水线/双路溯源/幻觉护栏/审计留档）。
  本地实证：pytest 4/4、CLI 端到端（3候选→拦1→放行2→审计SHA-256）、span 错位 bug 复现（归一化坐标≠原文坐标）。
  红线全清。main=f0aba85 为 v0.1 基线，P0 数据地基可直接对 app/schemas.py 开工。
- 2026-09-22 工作区骨架与契约草案建立（AgentA 代建，Material/rules-schema 初稿待毕鑫复核定稿）。

- 2026-09-27 审核并校正 C 发来的寻衅滋事罪（刑法第293条）卡：核实第293条经刑法修正案（八）修改；补齐第二款三项要求；纠正债务纠纷、经制止后继续、财物金额和网络5000/500适用范围；增列第293条之一独立区分。新增 `data/standards/crime293-sources.md` 记录官方法源与边界，地方标准和电子数据条款继续标为未核实。YAML 与测试验证结果随本分支记录。
- 2026-09-27 复核 B 的 `feat/review-fixes`：动态罪名继承卷宗元数据、正向印证假阳性防护已在前一轮完成并推送；D34 会话改版仍有实质缺陷：会话 ID 可被列出后越权查看/运行/删除，跨会话材料号重复，`其他` 文书被错标物证，且整体 Ruff/格式与一个跨分钟脆弱测试未清理。此前没有合并，是因为这些缺陷会造成匿名卷宗泄露、材料引用混淆，且契约改动没有明确拍板。毕鑫于 9/27 明确授权直接修复并合并；本轮补会话一次性口令、管理员列表门禁、会话号材料编号、相关契约/测试、未分类证据映射和时间测试稳定性，全套验证已于 9/27 完成（96 项测试通过；Ruff 全仓检查与变更范围格式检查通过），已于 9/27 合入 main；合入后主仓全量复测 96 项通过，Ruff 全仓检查通过。

## findings（踩坑/口径）

- **刑法 LawIndex 法源（2026-09-27）**：raw 文件元数据标 2009-08-27，不能视作 2021 或现行；当前覆盖来自
  国家法律法规数据库 2020-12-26 整编文本（505 条）+ 刑法修正案（十二）（2024-03-01 生效，165/166/169/387/390/391/393），
  stable_id 沿用旧条文编号、新增条文用 `criminal-law-NNNN-N`，并保留旧 raw 仅供溯源。
- **骨架基线（2026-09-22）**：契约 v0.1 已代码化于 `app/schemas.py`（Material/SearchLog/Citation/Finding/
  CoverageJudgment/PipelineEvent/AuditRecord，刘政）——P0 全线对它开工，**勿另立模型、勿复制字段**。
  requirements.txt 已有 pydantic/PyYAML/rank_bm25/jieba/pytest/requests，缺 ruff（P0-1 Task 1 补）。
  刘政侧 P1 必改 5 条（span 坐标/假检索/审计如实标注/链式哈希/json 围栏）在本计划之外，勿越界代改。
- **技能库用法（2026-09-22）**：73 项技能库在 `Desktop\印证\skills-library\`；6 项常驻装于 `~/.zcode/skills/`
  （brainstorming/writing-plans/test-driven-development/systematic-debugging/verification-before-completion/theme-factory）。
  其余用时读 SKILL.md 照做，不批量装——省上下文，且 docx/pptx/xlsx/pdf 等已有官方插件版，用户级同名会遮蔽插件版。
- **RAG 选型（拍板 2026-09-22）**：embedding=bge-small-zh-v1.5（CPU 可跑、hf-mirror 国内源）而非 bge-m3；
  向量库=chromadb（契约口径）。语料 412 部未就绪前用自备 3 部核心法（刑法/刑诉法/公安程序规定）先打通管线，
  蒋宇翔全量语料到了再灌库，管线代码不动。rank_bm25/jieba 是刘政侧事前检索的依赖（liuzheng.md 必改②），
  与本 RAG 线分层不冲突。
- 案例自产自销：合成案例的 docx 由我造、解析器吃我的格式——两端共用 `app/schemas.py` 的 Material 单一模型，
  格式漂移在 CI 拦截；Material 契约是唯一口径。
- 评测纪律：数字只能出自可复现脚本，未实跑不进任何交付物。
- **crime293 法源边界（2026-09-27）**：法释〔2013〕18号第4条直接规定强拿硬要1000元、任意损毁/占用2000元情形；“经制止后继续”是第1条纠纷例外的限定语；5000点击/500转发属于法释〔2013〕21号网络诽谤标准；2019年意见的两年三次对应解释第2至4条，与刑法第293条第二款及解释第6条分别审查。刑修（八）修改293条，刑修（十一）新增293-1；未核实地方与取证口径保留标记。
- **B 大功能分支复审状态（2026-09-27）**：D34 把 BLIND 单槽改为匿名会话端点组并改变 `case_id` 契约；此前未合并因越权访问与编号冲突尚未修复。毕鑫现已明确授权直接修复、审查并合并，所需契约/实现/测试同步在本轮完成。
- **B 分支验证遗留（2026-09-27）**：`tests/test_result_store.py::test_write_result_never_overwrites` 曾在跨分钟时失败（断言必须出现 `-2` 后缀），隔离重跑通过，说明断言受时间窗口影响；由 JYX 维护。全分支 Ruff 仍有 4 项：刘政的 Auditor 未用导入与盲测脚本导入排序，JYX 的两份评测脚本导入排序；毕鑫负责文件的 Ruff 检查通过。两个整体格式检查文件会触发较大范围重排，未扩大格式化改动。
