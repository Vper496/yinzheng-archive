# 毕鑫 · progress（三件套）

> ZCode 每次开工读此文件续上下文，收工更新。最近在上，旧的往下沉。

## task_plan（当前）

> **优先级纪律（D14）：P0 数据地基 → API+Mock → Jev 门 → web 视图。数据没出完不写页面。**

- [ ] **P0 数据地基**：Material 契约定稿；规则表 schema + 首批 3 罪名 YAML（crime224/crime266/crime176，送蒋南飞老师审定）；法规 RAG（chromadb+BGE、条文级切分、**检索日志落盘 SearchLog——D8 红线**）；卷宗解析 ingest（docx 先行）；案例 A 最小版+缺陷注入+ground truth
- [ ] **P0.5 API 与 Mock（D14 归我）**：app/api + SSE + Mock 模式；api-contract 初稿
- [ ] **P1 Jev 判断门**：`app/jev` 四插槽+降级（jev_degraded）；Jev vs LLM 一致率实测（D6 定档）
- [ ] **P1 web 全栈**：web/core 骨架（SSE 事件流/溯源互跳组件+视觉规范）→ 三视图 → 文书编辑导出
- [ ] P1 后期：案例 B/C（规格我出，构造执行下放 fjy/jyx）；评测脚本 v1（含消融三线）
- [x] 审查：刘政 agents/evidence PR 已审通过并合入 main（f0aba85，2026-09-22；P1 必改 5 条+契约定向+小清理已转刘政名下 liuzheng.md）
- [ ] 审查：符景源资料卡与语料 PR 我审（定稿）
- [ ] **域名与备案（D15 归我）**：域名购买 + 腾讯云个人 ICP 备案提交——长周期件，尽早启动
- [ ] **减压阀（别硬扛）**：web 视图与简单组件可随时下放符景源的 ZCode 照 core 规格生成、我审；卡住就往刘政那里扔

## progress（日志）

- 2026-09-22 审查并合并刘政 feat/agents-evidence-skeleton（862 行：三角色流水线/双路溯源/幻觉护栏/审计留档）。本地实证：pytest 4/4、CLI 端到端（3候选→拦1→放行2→审计SHA-256）、span 错位 bug 复现（归一化坐标≠原文坐标）。红线全清。main=f0aba85 为 v0.1 基线，P0 数据地基可直接对 app/schemas.py 开工。
- 2026-09-22 工作区骨架与契约草案建立（AgentA 代建，Material/rules-schema 初稿待毕鑫复核定稿）。

## findings（踩坑/口径）

- 案例自产自销：合成案例的 docx 由我造、解析器吃我的格式——格式改动必须两端同步，Material 契约就是唯一口径。
- 评测纪律：数字只能出自可复现脚本，未实跑不进任何交付物。
