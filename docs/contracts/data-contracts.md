# 数据契约（v1.0 · §1 已定稿）

> 定稿人：刘政 ｜ Material 初稿：毕鑫 ｜ 其余四类初稿：刘政
> 这些 schema 是全系统的通用语言。Python 侧用 pydantic 实现，字段名以下表为准，不得自创同义词。
> v1.0（2026-09-22 定稿，仲裁人刘政，D18）：§1 Material 的五条校验规则已获批准并由 `app/schemas.py` 实现（`tests/test_material_contract.py` 8 用例先红后绿）；编号段裁定不定长。§2–7 仍为草案。

## 1. Material（材料分段）— **已定稿 v1.0（毕鑫初稿，D18 刘政仲裁通过）**

卷宗解析的最小单元。**生成端（合成案例）与解析端（ingest）共用此定义，一头定死。**

| 字段 | 类型 | 说明 |
|---|---|---|
| `material_id` | str | 正式案例：`{case_id}-{doc_seq}-{para_seq}`；BLIND 会话：`BLIND-{session_id}-{doc_seq}-{para_seq}`，全局唯一 |
| `case_id` | str | 案例编号：`A` / `B` / `C`；`BLIND` = 盲测/匿名会话命名空间（见 §1.1 规则 1） |
| `doc_type` | enum | 讯问笔录/询问笔录/司法审计报告/合同/发票/银行流水/提取笔录/价格认定书/其他 |
| `title` | str | 文件名（不含扩展名） |
| `source_file` | str | 相对路径 `data/cases/{case_id}/...` |
| `page` | int | PDF 页码（docx 记 0） |
| `seq` | int | 段落序号（从 1） |
| `text` | str | 段落原文，**不清洗不改写**（溯源的对象就是它） |
| `meta` | dict\|null | 可选结构化槽位：speaker/date/amount 等，仅供检索加权，不作为结论依据 |

```json
{"material_id": "A-03-012", "case_id": "A", "doc_type": "司法审计报告",
 "title": "司法审计报告(节选)", "source_file": "data/cases/A/03_审计报告.docx",
 "page": 0, "seq": 12, "text": "经审计，张某于2024年3月5日至7日分三笔将79.5万元转入其个人账户……",
 "meta": {"amount": 795000, "date_range": ["2024-03-05", "2024-03-07"]}}
```

### §1.1 校验规则（代码已实现——拒收制，绝不自动修补）

违反任一条 ⇒ 整条 Material 拒收（ValidationError），**不做任何自动修补或规范化**（"原文不清洗"红线）：

| # | 规则 | 依据 |
|---|---|---|
| 1 | `case_id` 冻结为 `A`/`B`/`C` + `BLIND` 四值（正式案例三值不变，`BLIND` 为盲测/匿名会话专用） | 本表 `case_id` 行；§1.2 |
| 2 | `doc_type` 九值枚举（Literal） | 本表 `doc_type` 行 |
| 3 | A/B/C 编号恰三段；BLIND 编号恰四段且含 6–32 位 ASCII 字母数字会话号；文档段与段落段均为纯数字，BLIND 编号会话号须与 `source_file` 会话目录一致 | 本表 `material_id` 行 |
| 4 | `source_file` 必须以 `data/cases/{case_id}/` 开头 | 本表 `source_file` 行 |
| 5 | `page ≥ 0`；`seq ≥ 1`；`text` 非空且非纯空白 | 本表 `page`/`seq`/`text` 行 |

**裁定（D18）**：`doc_seq`/`para_seq` **不定长**（不补零，`A-3-12` 与 `A-03-012` 均合法；示例用两位仅为可读性）。理由：段落序号无上限，较大卷宗可能超过两位；校验按数值段处理，避免字符串排序和定长补零假设。正式案例编号中的文档段/段落段位于第 2/3 段，BLIND 编号中位于第 3/4 段；排序一律按数值段比较，**全库禁止对 material_id 做字符串排序**。展示层如需对齐美观由 UI 格式化补零，存储与传输层永远存纯数字。

### §1.2 case_id 第四值 `BLIND`（D24 决定，2026-09-27 实现，文本同步）

D24（2026-09-24，决策人刘政）决定 `CaseId` 增 `BLIND` 字面量：盲测卷宗与正式案例 A/B/C
**数据空间隔离**。2026-09-27 实现时同步本表与规则 1。

- 适用对象：**动态上传/盲测/匿名会话**产生的材料——上传者不占用正式案例命名空间；
- 隔离落点：材料落 `data/cases/BLIND/sessions/<sid>/`（会话目录），`material_id` 为
  `BLIND-<sid>-<doc_seq>-<para_seq>`，以会话号保证全局唯一；`source_file` 为
  `data/cases/BLIND/sessions/<sid>/<文件名>`；
- 正式案例语义不变：`A`/`B`/`C` 仍是三值且互不混用，`BLIND` 不得用于正式案例；
- 纪律同 §1.1：校验仍是**拒收制**——四值之外一律 ValidationError，不做自动修补。

> 口径提醒（`tests/test_material_contract.py` 已同步断言）：契约变更必须同时改本表、
> 契约测试与实现三处；只改实现即为不一致状态（2026-09-27 曾短暂如此，已修正）。

## 2. Finding（结论）— 刘政出初稿

系统最终输出。三类措辞口径冻结：**要件证据缺口 `gap` / 材料间事实冲突 `conflict` / 取证程序瑕疵 `procedure`**。

| 字段 | 类型 | 说明 |
|---|---|---|
| `finding_id` | str | `F-{case_id}-{n}` |
| `type` | enum | `gap` / `conflict` / `procedure` |
| `severity` | enum | `high` / `medium` / `low`（Adjudicator 排序用） |
| `statement` | str | 结论表述，一句话；gap 类必须以"在已检索范围内未发现"开头 |
| `rule_ref` | str | 引用的规则条目 id（指向 `data/rules/` 的 YAML，如 `R-crime224-elm3`） |
| `evidence_refs` | list[str] | 支撑材料 material_id 列表 |
| `citations` | list[Citation] | 见 §3；gap 类为空（无原文可引） |
| `search_log_ids` | list[str] | 指向检索日志记录 id（gap 类必填 ≥1） |
| `remediation` | str | 补证方向建议 |
| `audit_hash` | str | 结论集 SHA-256 链的一环 |

## 3. Citation（引用）— 刘政出初稿

**claim / verified 两态**：Builder 只能产出 `claim`；`verified` 由 Locator（`app/evidence`）独立产生。模型无权写 `verified`。

| 字段 | 类型 | 说明 |
|---|---|---|
| `state` | enum | `claim` / `verified` |
| `material_id` | str | 主张/命中的材料 |
| `quoted_text` | str | 被引原文（Builder 主张的片段） |
| `locator` | object\|null | 仅 verified 态有：`{"path": "exact"\|"fuzzy", "page": n, "span": [start, end], "score": 0.0-1.0}` |

**拦截规则**：Auditor 阶段结束时仍为 `claim` 且定位失败的 Citation → 整条 Finding 被拦截，不得输出。

## 4. CoverageJudgment（要件覆盖判定）— 刘政出初稿

| 字段 | 类型 | 说明 |
|---|---|---|
| `element_id` | str | 指向规则表的构成要件条目 |
| `crime_id` | str | 罪名规则文件 id |
| `verdict` | enum | `covered` / `partial` / `missing` / `not_applicable` / `disputed`（D23 五态扩展，2026-09-25 采纳：not_applicable=本案无需考察、disputed=学理/实务存在争议；disputed 不计入检出率分母；not_applicable 免检检索日志但其余状态仍须 ≥1） |
| `search_log_ids` | list[str] | **必填 ≥1**：判定依据的检索日志（缺检阅痕迹 = 完整性门退回，Mock 实测已验证此规则） |
| `confidence` | float | 0-1，<0.55 触发旗舰复审路由 |

**形式合法性缺陷降档规则（D26，2026-09-25）**：

鉴定意见/司法审计报告类证据缺少**法定必备形式要件**时（机构资质、鉴定人签名、机构盖章——
法定依据：刑诉法第 146 条、公通字〔2025〕10 号第 31 条(一)/第 33 条），该证据处于
"待补正"状态，其**证据能力未定**，不得按完整证明力计入覆盖判定：

| 原判定 | 降档后 | 说明 |
|---|---|---|
| `covered` | `partial` | 证据内容在，但形式合法性未定 → 认定力打折 |
| `partial` / `missing` | 不变 | 已非满覆盖，不重复降档 |

**两条线路并存纪律**：降档**不替代**程序瑕疵结论——同一缺陷仍需**单独**产出
`type=procedure` 的 Finding（引用缺失要件的原文片段）。覆盖看板回答"能不能认定"，
程序线路回答"要补什么"，两者是不同问题，禁止合并或互相吸收。

**豁免**：非鉴定/审计类证据的形式瑕疵（如笔录签名缺失）按既有规则走程序线路，
不适用本降档（避免覆盖判定被程序问题全面侵蚀）。

## 5. SearchLog（检索日志）— Q4 复审修正的核心机制

**由检索基础设施（`app/knowledge`）落盘生成，模型只能引用其 id，不得自造内容。**

| 字段 | 类型 | 说明 |
|---|---|---|
| `log_id` | str | `L-{run_id}-{n}` |
| `run_id` | str | 流水线运行 id |
| `query` | str | 实际发出的检索词 |
| `hits` | list | `[{material_id, score}]` top-k 原样记录 |
| `ts` | str | ISO 时间戳 |

## 6. PipelineEvent（流水线事件）— 刘政出初稿

SSE 推给前端的实时事件，前端只消费不解析业务对象。

```json
{"ts": "...", "run_id": "...", "stage": "builder|auditor|adjudicator|system",
 "event_type": "extract_start|candidate|locate_fail|blocked|coverage|gate_return|finalized|...",
 "payload": {...}, "case_id": "A"}
```

## 7. 审计链

一次 run 的全部 Finding 序列化后做 SHA-256 链式哈希（每条 Finding 的 `audit_hash` 包含前一条的哈希）。任何改动 → 链断，可程序化验证。
