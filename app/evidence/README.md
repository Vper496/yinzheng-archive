# app/evidence — 溯源定位引擎

**Owner：刘政** ｜ 契约：`data-contracts.md` §3 Citation.locator

## 职责

把"模型主张的引用"变成"可验证的位置"：输入 quoted_text + 候选 materials，输出 locator（页码/span/分数）。**双路并行**：

1. **exact 精确路**：字符串精确匹配（含归一化：全半角/空白），命中即 score 1.0，span 精确；
2. **fuzzy 模糊路**：向量相似（复用 app/knowledge 的 BGE 嵌入设施——共享组件，所有权归毕鑫，接口协商走契约），防 OCR 噪声/转写漂移；阈值与分数口径写入本模块文档。

**定位失败 = Auditor 拦截**。这是全系统防幻觉的机械执行者，不依赖任何模型自觉。

## 内部结构规划

```
evidence/
├── locator.py           # locate(quoted_text, materials) -> [hit]
├── normalize.py         # 文本归一化（口径唯一：只做不改义的最小归一）
└── tests/               # 双路边界用例（改写/部分引用/跨段引用/无命中）
```

## DoD

- 案例 A 全部 fixture 引用：exact 路命中率的基线数字（进评测报告）；
- fuzzy 路 score 可复现（同输入同输出，嵌入模型版本固定并写入 lock）。

## 边界与禁止

- 只定位、不判断"支撑与否"（那是 Auditor+Jev citation_support 插槽的事）；
- 不修改 Material.text（原文是不可变事实）。
