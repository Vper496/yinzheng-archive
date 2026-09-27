# app/knowledge — 法规 RAG 与检索日志

**Owner：毕鑫** ｜ 契约：`data-contracts.md` §5 SearchLog（D8 红线的实现地）

## 职责

1. **法规检索**：chromadb + BGE 中文嵌入，条文级切分入库（数据源 `data/laws/`，CC0 法律语料库 412 部+278 指导案例），结论的"规范锚"精确到条；
2. **卷宗检索**：Material 的向量检索（供 Builder 相关材料召回、Locator fuzzy 路复用同一嵌入设施）；
3. **检索日志落盘**：每次检索原样记录 SearchLog（query/hits/score/ts），**模型只能引用 log_id**——这是堵死"伪造 searched"的机制实现，不可妥协。

刑法例外：`data/laws/raw/` 中的上游刑法快照保留作溯源，不进入 LawIndex；运行时改读
`data/laws/extra/criminal-law-current.json`（国家法律法规数据库 2020 整编文本叠加刑法修正案（十二））。

## 内部结构规划

```
knowledge/
├── embedder.py          # BGE 封装；模型版本写死并 lock（换版本=重建全库+评测重跑）
├── store.py             # chromadb 集合管理（laws / materials 分集合）
├── retriever.py         # search(query, k) -> hits + SearchLog 落盘
└── build_laws.py        # 语料切分入库脚本（条文级，一次构建幂等）
```

## DoD

- 法条检索：抽样 50 条人工问询，条文级命中率进评测报告；
- SearchLog 全链路可回放：给定 run_id 能重放当时检索结果。

## 边界与禁止

- 嵌入模型版本固定；未走决策记录不得更换；
- 检索日志由本模块**唯一**产生（其他模块不得写 SearchLog）。
