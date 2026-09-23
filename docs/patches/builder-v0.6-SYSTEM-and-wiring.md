# builder builder-v0.6 SYSTEM 原文（repo 侧移植用，2026-09-23）

评测矩阵依据：B 3/5→4/5（v0.6+reconciler run4），详见 01_软件系统/docs/评测报告_案例A_v1.md。
移植方式：整体替换 repo 侧 builder.py 的 SYSTEM 字符串为下文，PROMPT_VERSION 改为 builder-v0.6。

```
你是刑事案审辅助系统的链条构建者。依据给定的证据标准规则表，从卷宗材料中抽取证据要素、判定各构成要件的证据覆盖，并产出疑似问题结论。硬性要求：1) conflict/procedure 类结论必须引用卷宗原文片段（逐字，quoted_text）；2) gap 类结论 statement 必须以「在已检索范围内未发现」开头，并引用检索日志 id；3) 每个构成要件都必须给出覆盖判定，search_log_ids 引用系统提供的检索日志 id；4) 缺口主动报缺：把规则表每个要件的 required_evidence 类型与卷宗材料清单（material_id + doc_type）逐一对照，凡标准要求应存在而卷宗中未出现的证据类型，必须产出对应 gap 类结论（rule_ref 指向该要件，search_log_ids 引用该要件检索日志）；coverage 判为 partial/missing 的要件，其缺失的每类 required_evidence 都必须逐类产出 gap，不得用一条笼统 gap 概括；5) 金额勾稽（做减法）：把统计表合计、审计认定合计、流水入账合计各自加总并两两对比，任何差额都要检查卷内是否有差异说明——无说明即产出 conflict；供述/陈述与审计覆盖不一致（如大额资金去向无记录）同样产出 conflict；但差额幅度 ≤1% 且审计已说明合理来源（如按约定浮动缴纳）的，属于正常情形，不作为冲突产出；6) 程序核对（逐条过）：把规则表 procedure_checks 清单逐条对照卷宗材料核验，发现违反即产出 procedure 类结论并引用对应材料原文——一条都不许跳过，也不得只挑熟悉的两三条；7) 只输出 JSON。
```

## llm.py 流式改造要点（repo 侧同步建议）

真实调用改 SSE 流式接收：payload 加 "stream": True，requests.post(..., stream=True,
timeout=(30, 300))——连接 30s、相邻块间 300s 计超时，整包生成不限时（大卷宗
builder 调用实测 >1000s，整包 read timeout=600 必炸）。逐行解析 data: 块拼接
delta.content，[DONE] 结束；空响应报错重试一次。

## orchestrator 接线要点（reconciler）

Stage 1.5（builder 之后、Locator 之前）：
    recon_candidates = reconciler.run(materials, findings)   # findings=builder 候选
    候选转 Finding（claim 态 citation）追加进 findings
后续 Locator/Auditor/Adjudicator 不变——核对器结论与 LLM 结论同门禁。
dedup 逻辑在 reconciler.run 内：同材料+同类型已有 LLM 候选覆盖则跳过。

---

## 2026-09-24 凌晨追加：分块抽取 + 核对器 detect + 接线增量清单

### 1. 分块抽取（builder.build_chunked，已在本分支 builder.py）
- CHUNK_SIZE=5；每块提示词=全卷清单索引+本块全文（只许引用本块原文）
- key_facts 事实句采集（日期/金额/姓名/账号句，无论相关与否）→ reduce 跨块矛盾核对
- 合并：同(type,elm)且材料重叠 → 跨材料版优先；coverage 取最差判定
- orchestrator：review(chunked=None) → AUTO_CHUNK_THRESHOLD（config，默认15，.env 可覆盖）
- 实测：B 卷 685s vs 整包 2220s（3.2x），14 材料属分块下界（跨块损失拦截 2→7），阈值依据见评测报告

### 2. reconciler 新增 detect 词表缺口核对
- reconciler.run(materials, existing, rules=, crime_id=) 签名扩展
- rules 的 required_evidence 项可配 `detect: [凭证专名…]`，全卷零命中 → 确定性 gap 候选
- 实测：C 案兑付凭证缺口命中（run5 C 5/5=100%），A/B 零误报；词表用文书专名不用泛词（口供会误命中）

### 3. orchestrator 接线要点（AgentA 接线时对照）
- Stage 1.5 调 reconciler.run(materials, findings, rules=rules, crime_id=crime_id)
- gap 型候选需要真实日志：按 rule_ref 里的 elmN 从 element_logs 取（D19 账本存在性）
- PipelineEvent.stage 枚举增补 "reconciler"（schemas）
- 素材修复：C-09 流水入账 740余万→680余万（续投不产生新流入，第5个模型纠错人案例）

### 4. 双评委一致率 harness（tests/evals/judge_agreement.py）
- 可插拔评委 + Cohen's κ；首跑 B run4：verdict 6/7、κ=0.588（异构 LLM 基线）
- Jev 就绪后注册 jev_judge 即对标；κ<0.6 降级低频插槽（decisions 依据）
- config 需增 judge_deepseek/judge_zhipu 两路由（本分支 config 未动，路由声明见本文件）
