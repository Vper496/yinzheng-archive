# app/api — FastAPI 路由与 SSE

**Owner：毕鑫（D14 起）** ｜ 契约：`docs/contracts/api-contract.md`（本模块就是它的实现，初稿同为毕鑫）

## 职责

系统对外唯一出入口：上传/材料/流水线启动/SSE 事件流/结论/溯源跳转/文书/时间线/规则查询。**Mock 模式与真实模式共用同一契约**（Mock 是符景源前端的起跑线，全队并行的地基）。

## 内部结构规划

```
api/
├── main.py              # FastAPI 实例，/docs 自动 OpenAPI
├── routes/              # 按 api-contract.md 端点表一文件一组
├── sse.py               # 事件流（Last-Event-ID 断线重连，缓存 500 条）
└── mock.py              # Mock 开关与 fixtures 加载（tests/fixtures/）
```

## DoD

- Mock 模式全端点可用且响应结构与真实模式一致（蒋宇翔的契约测试保证）；
- SSE 断线重连可用（决赛现场网络抖动的保险）。

## 边界与禁止

- 路由层不写业务逻辑（只编排 app/ 各模块）；密钥走 `.env`，代码只读环境变量。
