# 刘政 · progress（三件套）

> ZCode 每次开工读此文件续上下文，收工更新。最近在上，旧的往下沉。

## task_plan（当前）

- [ ] 契约定稿：data-contracts（Finding/Citation/CoverageJudgment/PipelineEvent/SearchLog）、api-contract、jev-interface
- [ ] app/agents orchestrator + 三角色骨架（对 LLM Mock fixture 开发）
- [ ] app/evidence 双路溯源定位（exact 优先 / fuzzy 兜底，复用毕鑫 BGE 设施）
- [ ] app/api + SSE + Mock 模式（符景源的前端依赖它，最先出）
- [ ] **web 硬骨头骨架（D12）**：SSE 事件流组件 + 溯源互跳高亮实现——出组件接口给符景源填三视图
- [ ] **红队出题（D12，与毕鑫合）**：对抗用例设计（提示词注入/伪造引用/绕检索日志）→ 交蒋宇翔工程化执行
- [ ] 结对审查：web/ 的 PR 我审（含契约/台账/测试证据三查）
- [ ] Jev 判断门接入 + 降级路径（jev_degraded 事件）

## progress（日志）

- 2026-09-22 工作区骨架与契约草案建立（AgentA 代建，待刘政定稿）。

## findings（踩坑/口径）

- （待填）
