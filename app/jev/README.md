# app/jev — Jev 判断门与降级

**Owner：毕鑫**（D13 划入） ｜ 契约：`docs/contracts/jev-interface.md`（初稿也是毕鑫，定稿刘政）

## 职责

封装 Jev（TypeSafe 系统一模型）API，实现四个高频判断插槽（要件覆盖判定 / 引用支撑 / 严重度评分 / 升级门），并提供**降级路径**：Jev 超时(>2s)/校准概率过低/不可用时，同一插槽自动改走 LLM，发 `jev_degraded` 事件（前端事件流可见——答辩可讲的双保险设计）。`app/agents` 的三角色通过本模块调用判断，不直连 Jev API。

## 内部结构规划

```
jev/
├── client.py            # Jev API 封装（key 走 .env；超时与重试参数集中此处）
├── gates.py             # 四个插槽实现：输入 state → 类型化问题 → 结果
├── fallback.py          # 降级路由（触发条件见契约；降级目标模型由 agents/router 决定）
└── tests/               # 插槽行为用例 + 降级触发用例（拔网线也要能降级）
```

## DoD

- 四插槽对案例 A fixture 全部可用，延迟/成本数据落进评测报告；
- **降级可演示**：人为断掉 Jev key 跑一遍，流水线不中断、`jev_degraded` 事件出现在前端；
- Jev vs LLM 判断一致率实测（与评测脚本联动，D6 定档依据）——一致率不达标则 Jev 降级到低频插槽并在 decisions.md 写明。

## 边界与禁止

- 只做"判断"，不做推理与生成（那是 agents/LLM 的活）；
- 降级是兜底不是常态：`jev_degraded` 频率进监控指标，异常升高=查 Jev 服务；
- Jev 调用量与用途记入 `docs/ai-usage.md`（申报硬要求）。
