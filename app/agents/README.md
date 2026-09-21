# app/agents — 智能体层（核心创新层）

**Owner：刘政** ｜ 契约：`docs/contracts/data-contracts.md`（Finding/Citation/CoverageJudgment/PipelineEvent）、`jev-interface.md`

## 职责

三角色流水线 + 编排：Builder（要素抽取→要件映射→候选链条+覆盖判定，GLM-5.3-Flash）→ Auditor（依据复核→调 Locator 定位→拦截，DeepSeek-4.1-Flash）→ Adjudicator（完整性门→去重→严重度排序→补证方向，旗舰档）。Jev 判断门穿插高频判断插槽。全程发 PipelineEvent（SSE 直通前端，"多智能体协作"必须台前可见）。

## 内部结构规划

```
agents/
├── orchestrator.py      # LangGraph 编排、run 生命周期、事件总线
├── builder.py / auditor.py / adjudicator.py
├── jev_gate.py          # Jev 判断门 + 降级（jev_degraded 事件）
├── router.py            # 置信度<0.55 升旗舰；大案 Builder 直旗舰
├── prompts/             # 提示词按角色一文件一版本，禁止散落代码里
└── fixtures/            # LLM Mock（录制的模型响应，开发不花真钱）
```

## DoD（完成标准）

- 案例 A 端到端跑通，Auditor 能拦 fixture 里预埋的幻觉引用（Mock 阶段已验证过此行为，接真模型后必须复验）；
- 每条输出 Finding 满足数据契约；无 verified 引用且有原文主张的结论 → 被 blocked；
- 对抗测试（tests/redteam）下拦截机制仍生效（P1 验收）。

## 边界与禁止

- **模型无权自报页码/位置**：Citation.locator 只能由 app/evidence 产生。
- gap 类结论必须带 search_log_ids（引用 app/knowledge 落盘的日志 id，不得自造）。
- 完整性门逐条检查全部 CoverageJudgment，不得首条命中即过（Mock 已修的坑，别再犯）。
- 不做解析（app/ingest 的活）、不直接查库（走 app/knowledge 接口）。
