# app/ingest — 卷宗解析

**Owner：毕鑫** ｜ 契约：`data-contracts.md` §1 Material（我出初稿——生成端与解析端共用，一口价）

## 职责

把上传的 docx/pdf 卷宗解析成 Material 序列：分段、编 material_id、填 doc_type、保留原文不清洗。**案例自产自销**：合成案例 docx 由 data/ 生成端产出，本模块的解析对象就是它——格式两端必须同步改。

## 内部结构规划

```
ingest/
├── docx_parser.py       # python-docx，先行（案例 A/B/C 全 docx）
├── pdf_parser.py        # PyMuPDF，随后（应对外源 pdf 演示）
├── classifier.py        # doc_type 识别（文件名+内容规则，可 LLM 辅助但结果落盘可复现）
└── segmenter.py         # 分段策略（讯问笔录问答段/报告条目段，策略写进本文件）
```

## DoD

- 案例三案的 docx 全部解析零报错，Material 抽样人工核对（尤其金额/日期/人名段不得截断）；
- 同一文件重复解析结果幂等（material_id 稳定）。

## 边界与禁止

- **不改写原文**：text 原样保留（溯源高亮的锚点就是它），任何清洗只进 meta；
- 不做要素抽取（那是 Builder）；解析结果只经 api 层入库存放。
