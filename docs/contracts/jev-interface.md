# Jev 判断接口规范（草案 v0.1）

> 初稿：毕鑫 ｜ 定稿：刘政 ｜ 背景：2026-09-22 人类决策引入 Jev（TypeSafe「系统一模型」，2026-09-15 发布）承担高频判断插槽，降低成本提升效率；D13 起接入实现与初稿均归毕鑫。架构叙事：System 1 判断门 + System 2 推理。
> 原则：**判断类调用默认走 Jev，LLM 是降级路径**。Jev 发布仅一周，一切接入必须带降级与实测。

## 一、判断插槽（哪些决策归 Jev）

| 插槽 | 输入（state） | 输出（类型化问题） | 原实现 |
|---|---|---|---|
| `coverage_verdict` 要件覆盖判定 | 要件定义 + 该要件相关材料检索结果 | Choice: covered / partial / missing + 置信度 | LLM 逐条判定（最高频，成本大头） |
| `citation_support` 引用支撑判断 | Citation.quoted_text + material 原文 | Choice: 支撑 / 不支撑 / 无关 + 置信度 | LLM 复核 |
| `severity_score` 严重度评分 | Finding 草稿 + 规则上下文 | Score: high/medium/low（或 0-1） | Adjudicator LLM |
| `escalate` 升级门 | 任意低置信结果 + 上下文摘要 | Choice: 升级旗舰复审 / 维持 | 置信度阈值硬编码 |

**不归 Jev**（仍走 LLM）：Builder 的要素抽取与要件映射、跨材料矛盾推理、Adjudicator 的裁决汇总、文书生成——这些需要读长文本/生成文本，是"系统二"的活。

## 二、降级路径（必须实现，P1 验收项）

触发条件（任一）：Jev API 超时（>2s）/ 返回校准概率低于设定下限 / 服务不可用 / 判断结果与缓存上下文明显矛盾。
降级动作：同一插槽自动改走 LLM（GLM-Flash 起步），PipelineEvent 记 `event_type: jev_degraded`，前端事件流可见（答辩可讲的双保险设计）。

## 三、实测与定档（毕鑫×刘政，P1）

用案例 A fixture 对同一批判断任务分别跑 Jev 与 LLM：
- 一致率（与 ground truth 对照的正确率差）、单次延迟 P50/P95、单次成本；
- **数字进评测报告，达标才正式定档**；不达标则 Jev 只保留在 escalate/低频插槽，写明理由。

## 四、台账

Jev 与 GLM/DeepSeek 同等入 `docs/ai-usage.md`：模型名、版本、用途、调用量占比。设计文档"AI 工具申报"一节三列并报。
