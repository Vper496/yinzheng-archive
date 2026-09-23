# app/api — FastAPI 路由与 SSE（P0.5 已落地）

**Owner：毕鑫（D14 起）** ｜ 契约：`docs/contracts/api-contract.md`（实现即本模块）

## 职责

系统对外唯一出入口：上传/材料/流水线启动/SSE 事件流/结论/溯源/规则查询。
**Mock 模式与真实模式共用同一契约、同一端点**（全队并行的地基）。

## 已实现（契约 v0.1 对照）

| 端点 | 状态 |
|---|---|
| `GET /api/v1/health`、`GET /api/v1/mock/enabled` | ✅（health 附模型就绪与 AI 申报数据） |
| `POST /api/v1/cases`（docx 上传→解析→materials.json 落盘） | ✅ 暂仅 docx（P0-3 解析器范围），pdf 后续 |
| `GET /api/v1/cases`、`GET /cases/{id}/materials`（分页）、`GET /materials/{id}` | ✅ |
| `POST /api/v1/cases/{id}/runs` → `{run_id, mock}` | ✅ |
| `GET /api/v1/runs/{id}/events`（SSE，Last-Event-ID 断线重连，缓存 500 条） | ✅ |
| `GET /api/v1/runs/{id}/findings`、`GET /api/v1/runs/{id}`（全量：coverage/审计记录/检索日志） | ✅（后者为契约新增项，待刘政仲裁入册） |
| `GET /api/v1/findings/{id}`、`GET /api/v1/rules/{crime_id}` | ✅ |
| `POST /runs/{id}/document`、`GET /documents/{id}`、`GET /cases/{id}/timeline` | ⏳ 501 not_implemented（DeepSeek 文书线 / 时间线 P1） |

## Mock 三通（与 Key 就绪状态无关的确定性演示）

1. 无 Key → 全局自动 Mock；2. `POST runs` 传 `mock: true` 单次强制；3. `YINZHENG_FORCE_MOCK=1` 全局强制。
Mock 复放数据 = 案例A真实首跑输出固化（`data/cases/A/mock_reply.json`，检索日志 id 用
`L:elmN` 占位、运行时重映射），8 结论全链路通过；B/C 暂无复放数据 → 如实空 + 完整性门退回事件。

## 启动与鉴权

```
python -m app.api        # 127.0.0.1:8000；YINZHENG_HOST/PORT 可改；/docs 自动 OpenAPI
YINZHENG_API_TOKEN=xxx   # 设置后须 Bearer；不设则开放（联调期）
```

RunStore 为单进程内存态（最近 50 运行/每运行 500 事件）——决赛单机部署足够，
多 worker 不在本阶段。`web/` 目录存在时自动同源挂载（P1 前端，免 CORS）。

## 边界与禁止

- 路由层不写业务逻辑（只编排 app/ 各模块）；密钥走 `.env`，代码只读环境变量。
- SSE 事件 `id:` 为全局递增序号（orchestrator 已保证），前端重连只依赖 Last-Event-ID。
