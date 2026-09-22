# 刘政 · progress（三件套）

> ZCode 每次开工读此文件续上下文，收工更新。最近在上，旧的往下沉。

## task_plan（当前）

- [ ] 契约仲裁：data-contracts（Finding/Citation/CoverageJudgment/PipelineEvent/SearchLog）定稿（api/jev 契约初稿已转毕鑫，我只仲裁）
- [x] app/agents orchestrator + 三角色骨架（faab44f，已合入 main f0aba85，毕鑫侧审查通过）
- [x] app/evidence 双路溯源定位 v0.1（exact 生效 / fuzzy 预留 BGE 接口）
- [ ] **P1 必改·毕鑫侧审查结论（2026-09-22，接真实 API / 跑评测前清完）**：
  ① locator span 是归一化坐标非原文坐标（实测错位 1 字符，溯源高亮会歪）——建原文↔归一化偏移映射；
  ② 要件事前检索 hits 全 0.0＝假检索，BM25/jieba 已在依赖未接——接入前 gap 的 grounding 空转；
  ③ 审计记录 models.auditor 报 deepseek-4.1-flash 但实际未调用（纯规则）——审计留档必须如实标 rule-engine/mock；
  ④ Finding.audit_hash 链式哈希未实现（契约§7 要求链式，现为整集摘要）；
  ⑤ json.loads 需剥 ```json 围栏（真 API 输出必带，不剥会炸）
- [ ] 契约仲裁补充：PipelineEvent 字段实现（action/detail/seq）与契约 §6（event_type/payload/run_id/case_id）不一致，需定方向；CoverageJudgment 未走 schema（裸 dict）、confidence<0.55 升级路由未实现但 docstring 已承诺——二选一：实现或改 TODO；分块抽取同理（200+页案必需）
- [ ] D18 适配（Material v1.0 定稿）：agents/evidence 侧如有 material_id 排序处一律按数值段比较（禁字符串排序）；展示层补零归前端
- [ ] 小清理：adjudicator.py:65 `F-{case}` 字面量、audit.py 注解引用不存在的 Conclusion、cli.py:33 两分支同值的无效三元（改 --crime 参数）、Locator._log_search 私有方法被 orchestrator/测试外部调用应转正、verified 后 quoted_text 被整段原文覆盖（偏离契约§3）、模糊窗口命中误标 path="exact"
- [ ] 红队出题主责（D14）：对抗用例设计（提示词注入/伪造引用/绕检索日志）→ 交蒋宇翔工程化执行
- [ ] **答辩演示脚本 owner（D14）**：8 分钟脚本细化、答辩问题库、消融实验设计（与毕鑫合）
- [ ] 交叉审：毕鑫侧代码 PR（api/web/jev/knowledge/ingest/rules）我审

## progress（日志）

- 2026-09-22 三角色骨架+双路溯源 PR（faab44f）经毕鑫侧审查合入 main（f0aba85）。审查实证：pytest 4/4、CLI 端到端复现（3候选→拦1→放行2→审计SHA-256）、伪造引用与伪造日志ID均被拦、红线全清。P1 必改与清理项见 task_plan。
- 2026-09-22 工作区骨架与契约草案建立（AgentA 代建，待刘政定稿）。

## findings（踩坑/口径）

- （待填）
