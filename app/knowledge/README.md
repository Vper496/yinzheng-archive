# app/knowledge — 本地 BM25 检索

**Owner：毕鑫** ｜ 契约：`data-contracts.md` §5 SearchLog（D8 红线的实现地）

## 职责

1. **候选检索**：`BM25Index` 为法条或卷宗文本提供关键词召回；分数和命中只表示检索排序，不证明适用性、法源效力或卷内事项存在/缺失。
2. **法条快照**：`LawIndex` 读取 `data/laws/raw/` 和 `data/laws/extra/` 的本地 JSON。返回命中带来源/版本字段及 `authority_status=unverified`、`legal_review_status=unreviewed_reference`；本模块不在线更新、不核实现行效力，也不做法律解释。缺少出处或版本字段时状态为 `unverified`。
3. **检索日志**：由调用方按数据契约负责记录 SearchLog（query/hits/score/ts）。本模块当前没有 SearchLog 持久化封装，也没有把法条 BM25 接入主案审链；不能据此称已启用法律 RAG。

刑法快照配置：旧 raw 刑法文件被排除，加载器读取 `data/laws/extra/criminal-law-current.json`。
该文件名和随附字段说明其来源/版本声明；代码不会把声明升格为独立的现行性或权威性核验。

语料可能出现重复 `stable_id`。仅当法条身份及文本字段完全相同时合并候选，并在 `source_records` 保留每条来源、版本声明和一基条序；内容冲突时按 `source_file` 与 `source_article_index` 生成 `internal_id`，BM25 不复用冲突 ID。冲突 ID 不放入 `LawIndex.articles`，以外部 `stable_id` 调用 `cite()` 会抛出 `AmbiguousLawArticleIdError`；调用方须保留搜索结果中的 `internal_id` 和来源字段，不应猜测冲突条文。

## 内部结构规划

```
knowledge/
├── bm25.py              # 当前可用的本地关键词召回
├── law_store.py         # 快照装载与带来源状态的法条记录
└── vector_backend.py    # 明确禁用的接口占位；不提供 search()
```

## DoD

- 当前边界：BM25 返回候选记录，不表示法源已审核或规则已绑定；真实法条检索未接入主 review。
- SearchLog 必须由实际发起检索的主链记录；本模块不伪造或补写搜索日志。

## 边界与禁止

- 向量检索明确 disabled；设置 `YINZHENG_VECTOR=1` 会抛出 `VectorBackendDisabledError`，不会静默回退成假向量搜索。
- 语料内 `status`、机构、URL 和日期是上游/维护者声明；`authority_status` 持续为 `unverified`，直至独立审核流程提供可核记录。
