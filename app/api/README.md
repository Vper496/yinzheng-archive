# app/api — FastAPI 路由与 SSE（P0.5 已落地）

**Owner：毕鑫（D14 起）** ｜ 契约：`docs/contracts/api-contract.md`（实现即本模块）

## 职责

系统对外唯一出入口：上传/材料/流水线启动/SSE 事件流/结论/溯源/规则查询。
**Mock 模式与真实模式共用同一契约、同一端点**（全队并行的地基）。

## 已实现（契约 v0.1 对照）

| 端点 | 状态 |
|---|---|
| `GET /api/v1/health`、`GET /api/v1/mock/enabled` | ✅（配置状态与未探测的可达性分开报告；health 附 AI 申报数据） |
| `POST /api/v1/cases`（docx 上传→解析→materials.json 落盘） | ✅ 仅管理员；docx；**仅正式案例 A/B/C** |
| `POST /api/v1/sessions`、`GET /api/v1/sessions`、`GET/DELETE /sessions/{sid}`、`POST /sessions/{sid}/runs` | ✅ **匿名会话（动态案例）**：上传返回一次性会话口令；详情/材料/运行结果须持口令；列表只对全局管理员开放（D34） |
| `GET /api/v1/cases`、`GET /cases/{id}/materials`（分页）、`GET /materials/{id}` | ✅（正式案例命名空间冻结为 A/B/C） |
| `POST /api/v1/cases/{id}/runs` → `{run_id, mock}` | ✅ |
| `GET /api/v1/runs/{id}/events`（SSE，Last-Event-ID 断线重连，缓存 500 条） | ✅ |
| `GET /api/v1/runs/{id}/findings`、`GET /api/v1/runs/{id}`（coverage/审计/描述计数/候选关联；非终态返回检查点） | 已实现源码，本轮尚未运行验证 |
| `GET /api/v1/runs/{id}/corroboration`（候选材料关系：closure 描述计数 + items） | 已实现源码，不能认定证明力或闭合 |
| `GET /api/v1/runs/{id}/materials` | 同 run 鉴权的冻结来源文本；缺输入快照409，不回读当前案例版本 |
| `GET /api/v1/findings/{id}`、`GET /api/v1/runs/{id}/findings/{finding_id}`、`GET /api/v1/rules`（罪名清单）、`GET /api/v1/rules/{crime_id}` | ✅（全局结论 ID 有多个可访问匹配时返回 409；可用运行范围地址消歧） |
| `POST /runs/{id}/document`、`GET /documents/{id}` | 起诉意见书来源素材草稿，未完成/人工待核，非正式文书；缺本轮冻结罪名/法条参数409 |
| `GET /cases/{id}/timeline` | ⏳ 501 not_implemented（按运行取时间线用 `GET /runs/{id}/timeline`） |

## Mock 三通（与 Key 就绪状态无关的确定性演示）

1. 无 Key → 全局自动 Mock；2. `POST runs` 传 `mock: true` 单次强制；3. `YINZHENG_FORCE_MOCK=1` 全局强制。
Mock 仅复放既有 fixture（检索日志占位映射到本次运行真实 ID），不能当作已完成 Scoped Review 的结果；候选保留待核、覆盖为 unverified。本轮未执行 Mock 链路验证。

## 启动与鉴权

```
python -m app.api        # 127.0.0.1:8000；YINZHENG_HOST/PORT 可改；/docs 自动 OpenAPI
YINZHENG_API_TOKEN=xxx   # 设置后须 Bearer；不设则开放（联调期）
```

匿名会话创建响应中的 `session_token` 只显示一次；客户端须安全保存在当前会话状态中，访问会话材料与运行结果时通过
`X-Session-Token` 请求头提交。全体会话列表仅在配置 `YINZHENG_API_TOKEN` 后对管理员开放。

RunStore 使用标准库 SQLite，默认保存于 `data/runs.sqlite3`，可用 `YINZHENG_RUNS_DB`
改路径；单次冻结输入文本最多 1,000,000 字符，最近保留 500 个终态运行及每运行最后
500 个事件。正在运行的任务永不因历史保留上限而淘汰。重启会把未结束任务标为
`interrupted`，不续接模型调用；会话 ID、罪名、冻结材料和会话权限关联随运行持久化。

API 进程为真实与 Mock 分别启动 1 个 review worker，各接受最多 4 个排队运行；真实长任务
不阻塞 Mock，满额时 `POST runs` 返回429。文书生成另限制为同一进程 1 个并发。
**部署须使用一个 ASGI worker**；同库执行锁拒绝第二个执行服务。RunStore构造只加载，
真正服务启动取得执行锁后才恢复未完成状态；没有跨进程任务队列。文书产物保留在
进程内存，重启后按 404 处理。`web/` 目录存在时自动同源挂载（P1 前端，免 CORS）。

SSE 保留每运行最后 500 个真实序号事件，`Last-Event-ID` 按 `seq` 重放。请求游标早于
保留窗口时先发 `event: gap`（带最早/最新可用序号及运行详情重取路径）；`done`、
`error`、`interrupted` 和 `cancelled` 终态由持久状态发送，不依赖仍在 ring 中的事件。

`GET /api/v1/runs?case_id=A` 返回正式案例运行摘要；匿名卷宗用 `session_id` 筛选且必须
提交该会话的 `X-Session-Token`，默认列表不包含匿名运行。`POST /api/v1/runs/{id}/cancel`
取消排队任务并释放容量，执行中先为 `cancelling`，当前HTTP返回且子线程停止后才为
`cancelled`。摘要与运行详情含 `queue_position`（排队时从1开始）、`current_stage`、
`created_at`、`started_at`、`updated_at`。Scoped通过 `review_progress` 逐候选推送真实进度。

上传最多 20 个 docx、单文件 10 MiB、单批 25 MiB、解析后总文本 1,000,000 字符；文件名
规范排序后分配材料序号，同批重复文件名会拒绝。更新正式案例要求配置并提交
`YINZHENG_API_TOKEN` 管理员 Bearer；动态上传继续使用独立会话口令。

真实案审要求 Builder 和 Auditor 角色均有密钥配置；文书 `document` 只在文书生成时另行
要求。未使用的旗舰 Adjudicator 不构成门槛。`health.model_readiness.review_configured`
与 `document_ready` 分开表示各角色的密钥配置；`reachability: not_checked` 表示 health
不探测厂商服务。默认模式在案审必要角色未配置时选择 Mock；显式 `mock: false` 缺少配置
会返回 503，不会转 Mock。响应含 `mode` 说明本次运行模式。请求真实模式后若 provider
不可达，运行以安全错误状态结束，不降级 Mock。

## 边界与禁止

- 路由层不写业务逻辑（只编排 app/ 各模块）；密钥走 `.env`，代码只读环境变量。
- SSE 事件 `id:` 为每运行内由 orchestrator 递增的真实序号；前端重连依赖 Last-Event-ID。
