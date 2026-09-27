# API 契约（草案 v0.1）

> 初稿：毕鑫（D14 起，实现与初稿同 owner） ｜ 定稿仲裁：刘政 ｜ 实现于 `app/api`（FastAPI，自动生成 OpenAPI 文档挂 `/docs`）
> 前端与后端（D14 起同为毕鑫）对 **Mock 模式**开发；Mock 与真实实现共用同一契约。

## 基础

- Base：`/api/v1`
- 全部 JSON（UTF-8）；事件流用 SSE
- 鉴权：比赛演示用测试账号（设计文档须注明），`Authorization: Bearer <token>`；测试账号写入交件文档

## Mock 开关

`GET /api/v1/mock/enabled` → `{"mock": true|false}`。Mock 模式下所有业务端点返回 `tests/fixtures/` 的固定数据，**响应结构必须与真实模式完全一致**（这是本契约的核心价值，CI 用契约测试保证）。

## 端点

| 方法 | 路径 | 说明 | 请求 → 响应（要点） |
|---|---|---|---|
| POST | `/cases` | 上传卷宗（multipart，多文件 docx/pdf） | → `{case_id, materials: [{material_id, doc_type, seq, preview}]}` |
| GET | `/cases/{case_id}/materials` | 材料列表（分页） | → `{items: [Material], total}` |
| POST | `/cases/{case_id}/runs` | 启动案审流水线 | → `{run_id}` |
| GET | `/runs/{run_id}/events` | **SSE 事件流**（PipelineEvent 原样推送） | `text/event-stream`，`data:` 一行一 JSON |
| GET | `/runs/{run_id}/findings` | 结论列表 | → `{items: [Finding], counts: {gap, conflict, procedure}}` |
| GET | `/runs/{run_id}` | 运行全量结果（D20 批准） | → `{run_id, case_id, mock, coverage: [CoverageJudgment], audit: AuditRecord, search_logs: [SearchLog]}`（findings 不内嵌，专用端点拿） |
| GET | `/findings/{finding_id}` | 结论详情（含 citations/search_log_ids） | → `Finding` |
| GET | `/materials/{material_id}` | 材料原文（前端溯源高亮用） | → `Material`（含 span 定位信息） |
| POST | `/runs/{run_id}/document` | 生成文书初稿 | `{doc_type: "起诉意见书"}` → `{document_id}` |
| GET | `/documents/{document_id}` | 文书内容（含引用锚点） | → `{content_md, anchors: [{finding_id, offset}]}` |
| GET | `/cases/{case_id}/timeline` | 时间线（事件+冲突标记） | → `{events: [...], conflicts: [...]}` |
| GET | `/rules/{crime_id}` | 规则表查询（演示"专家可编辑"） | → 规则 YAML 的 JSON 化 |

## 错误码

统一 `{detail: str, code: str}`。约定：`400 bad_input` / `415 unsupported_file` / `422 parse_failed` / `429 llm_degraded`（Jev 与 LLM 双降级时）/ `500 internal`。

## SSE 事件流的消费约定（前端）

1. 前端不假设事件顺序之外的业务语义，渲染只按 `stage` + `event_type` 分发；
2. `finding_intercepted` 事件（Auditor 拦截）是演示高光，前端必须显著可视化；
3. 断线重连：`Last-Event-ID` 支持，服务端缓存最近 500 条事件。
4. 事件枚举含 `builder_progress`（D22 增补，D21「不够再加」预授权）：仅真实模式流式构建过程出现——
   模型每吐完一条候选结论即发射（payload={candidates, type, statement_head}），随后紧跟该候选的
   finding_released/finding_intercepted（即到即审）。Mock 复放路径不发射此枚举，seq 红线不变。

### PipelineEvent 结构（D21 裁定，2026-09-23 定稿）

```json
{ "seq": 3, "stage": "auditor", "event_type": "finding_intercepted",
  "payload": {"type": "gap", "statement_head": "…", "reasons": ["…"]},
  "message": "拦截 [gap] … ← 引用未通过定位…" }
```

- `seq`：全局递增 0..n，语义与取值**严格不变**——Last-Event-ID 断线续传依赖（红线）；
- `event_type` 五枚举先封：`stage_started` / `finding_intercepted` / `finding_released` / `stage_completed` / `run_completed`（不够再加，不加装）；
- `payload`：机器可读语义，唯一语义来源；
- `message`：人类可读文本（原 action/detail 合并），CLI 打印与前端兜底显示用，**任何消费方禁止解析 message 内容**。

## 增量修订（2026-09-27，`feat/review-fixes`，待刘政/AgentA 复审确认）

以下改动按 D21「不够再加」预授权与 AgentA 复审意见落地，**event_type 五枚举与 seq 红线均未动**：

### 1. `stage` 枚举增补 `corroboration`（D30）

正向印证与链闭合度作为独立阶段进事件流（同 `jev` 先例）：

- `stage_started`：payload `{elements_with_evidence}` —— 参与两两比对的要件数；
- `stage_completed`：payload `{pairs, strong_pairs, closure_score, closure_level, broken_elements, total_elements}`。

**前端只需按 stage 落入新泳道即可，现有 dispatch 逻辑不受影响**（未知 stage 忽略时不报错）。

### 2. Auditor 事件 payload 增补 `review_basis` / `review_evidence_types` / `review_points`（D29）

- `stage_started`（auditor）：payload 带 `review_basis: {evidence_types, context_chars}`——本轮按哪些法定证据类型的审查要点复核；
- 每条 `finding_released` / `finding_intercepted`：payload 带 `evidence_types`（该结论所引材料的法定证据大类）与 `review_points`（对应的审查要点，至多 6 条）；
- `stage_completed`（auditor）：payload 带 `review_basis` 汇总。

该层是**复核参照**（回答"按什么标准审的"），不参与放行判定——放行仍由引用定位 + 检索日志对账决定。

### 3. 匿名会话（动态案例）——`/sessions` 端点组（D34）

需求口径是「动态案例（**匿名会话**）」：上传者无需登录、无需命名案例，上传即得一个
**自己的**会话，各会话的卷宗与运行相互隔离。

| 端点 | 说明 |
|---|---|
| `POST /sessions` | 匿名上传 docx（表单 `crime_id` / 可选 `label`）→ 返回 `{session_id, session_token, case_id:"BLIND", crime_id, label, materials, total}`；口令只返回一次，卷宗落 `data/cases/BLIND/sessions/<sid>/` |
| `GET /sessions` | 管理员会话列表；必须配置并提供全局 `YINZHENG_API_TOKEN`，不会公开口令或摘要 |
| `GET /sessions/{sid}` | 会话详情：元数据 + 材料数 + 本会话 run_id 列表；必须带 `X-Session-Token` |
| `POST /sessions/{sid}/runs` | 在该会话起跑（卷宗取会话自己的材料）；返回 `{run_id, session_id, case_id:"BLIND", crime_id, mock}`；必须带 `X-Session-Token` |
| `DELETE /sessions/{sid}` | 清空**该会话**（其它会话与正式案例不受影响）；必须带 `X-Session-Token` |

`session_id` 只是定位符，不是访问口令。会话材料查询及其运行结果、SSE、时间线和文书查询均须在
`X-Session-Token` 请求头中提交上传时一次性返回的口令；服务端只存 SHA-256 摘要。BLIND 材料编号
为 `BLIND-{session_id}-{doc_seq}-{para_seq}`，从而避免不同匿名会话的段落编号相撞。

**正式案例命名空间保持冻结**：`GET /cases` 仍只列 A/B/C，`POST /cases` 仍只认 A/B/C，
且不提供任何删除正式案例的端点。动态上传一律走 `/sessions`。

> 为什么不是"一个共享槽"：把动态卷宗都写进同一份 `data/cases/BLIND/materials.json` 时，
> 两个上传者会互相覆盖（实证：甲上传 1 段材料，乙再上传后甲的材料消失、元数据只剩乙）。
> 会话化后每个上传落自己的目录，互不覆盖。

### 4. `GET /rules` 罪名清单（前端罪名下拉动态化）

`GET /rules` → `{items:[{crime_id, crime_name, element_count}], total}`。
加罪名只改 YAML，前端零改动（原来只有 `GET /rules/{crime_id}` 单查）。

### 5. case_id 第四值 `BLIND`（契约 §1.1 规则 1 / §1.2）

`Material.case_id` 取值扩为 `A`/`B`/`C` + `BLIND`（D24 决定，2026-09-27 实现）。
正式案例三值语义不变；`BLIND` 仅用于盲测/匿名会话材料，落
`data/cases/BLIND/sessions/<sid>/`。契约表、契约测试、实现三处已同步。

### 6. 运行详情增补链闭合度与印证对

| 端点 | 变化 |
|---|---|
| `GET /runs/{run_id}` | 响应增 `closure`（链闭合度）与 `corroboration`（正向印证对列表） |
| `GET /runs/{run_id}/corroboration` | **新增**，`{closure, items}`——正向印证关系图数据源 |
