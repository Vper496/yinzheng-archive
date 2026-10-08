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

---

## 五、criteria 写法规范（D26，2026-09-25 补：Jev 判错的真实根因）

**事故复盘**：severity_score 插槽实测把"责任能力材料缺失"判为 high，与实务（补情况说明即可
固定）不符。排查发现**根因不在 Jev 模型能力，而在我们的接线偷懒**——criteria 传的是占位描述：

```python
# 错误（现状）：criteria 等于没给标准
"criteria": {c: f"选项「{c}」" for c in choices}
```

Jev 是 decisions 模型，**criteria 就是它的判断依据**。传占位描述 = 让它凭先验倾向判断，
而 System 1 模型的先验倾向是"从严"（保守），于是可形式补正的缺口被一律判高。

### 强制规范

1. **criteria 必须携带实质判断标准**（业务口径/法条依据/实务尺度），禁止占位描述；
2. 每个选项的描述须**可据以区分相邻选项**（写清边界，不写同义反复）；
3. 标准冲突时以本契约为准（四级法源顺序：法律 > 司法解释/部令 > 实务口径 > 模型先验）。

### 四插槽的实质 criteria（标准文案，接线直接引用）

**coverage_verdict**（覆盖判定）：
- `covered`：该要件的法定证据类型齐备且形式合法（含资质/签名/盖章等必备要件）
- `partial`：证据存在但①形式合法性未定（缺资质/签名/盖章）或②要件证据类型有缺
- `missing`：该要件对应的法定证据类型全缺
- `not_applicable`：本案情形不考察该要件（如电诈案的单位主体）
- `disputed`：学理/实务对要件成立存在争议，不属缺口

**severity_score**（严重度分级——本次事故的直接修复）：
- `high`：影响**定性**或**移送**——如主体身份不明导致冒用他人名义难以认定、
  关键要件证据完全缺失且**无法通过形式补正消解**
- `medium`：影响**证明力**或需**实质补证**——如数额勾稽缺口、物证来源链断裂
- `low`：**可形式补正**的完备性问题——如无异常情形下的责任能力情况说明、
  文书要素遗漏（补即可，不影响认定）
- **判定纪律**：先问"能否通过补充形式材料消解"——能则最高 medium；
  再问"是否影响定性/移送"——是则 high。**禁止以"要件级缺口"为由一律判 high**
  （severity 字段的意义就是分级；一律判高等于该字段失效，2026-09-25 实测已证）

**citation_support**（引用支撑；形式判断类，Jev 强项）：
- `supports`：引文与材料原文逐字或语义一致，且引文位置有定位
- `unsupported`：引文与材料原文存在实质出入
- `irrelevant`：引文虽在材料中，但不支撑所引结论

**escalate**（升级门）：
- `escalate`：低置信（<0.55）或判断与上下文明显矛盾 → 送旗舰复审
- `maintain`：置信达标且无矛盾

### 定档结论（承 §三）

本次实测证据：**形式判断类插槽（citation_support / coverage_verdict）Jev 表现优；
裁量分级类（severity_score）此前判错系 criteria 空转**。按本规范补齐 criteria 后重测：
- 达标 → 四插槽全留 Jev；
- 仍不达标 → severity_score 降级回 LLM，并在此写明理由。


## 2026-10-08 运行服务更新

用户明确授权将线上决策服务替换为阿里云百炼decision-model-preview（业务空间北京systemone）。上述Jev名称及JevClient/jev事件保持兼容，实际provider/model/engine必须披露aliyun/decision-model-preview，不暗示仍调用typesafe/jev-1.13或底层权重相同。旧OpenRouter配置仅供显式回滚。

外部路由接口仍使用Noul结果；Ali传输内部改为明确相关/无关Choice，直接取原生related概率，保留原分拣阈值，不伪造概率/置信度。低置信、格式异常、超时、预算不足一律保留材料或进入现有后续核查，不能据此断定事实/法律结论。来源逐字校验、原文定位与人工审核资格保持不变。工程验证范围及残余多保留问题见../plans/2026-10-08-aliyun-replacement.md。此运行配置更新未进行人工法律准确率认证。
