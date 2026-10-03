# app/evidence — 原文定位

Owner：刘政。实际实现为 locator.py；位置由代码产生，模型无权自报。

Locator.locate 在指定材料内用原始字符串 find。逐字匹配产生 verified 引用及原始字符 span；page=0 表示 DOCX 没有可靠页码。去标点/大小写后的归一化或 SequenceMatcher 模糊命中只产生 claim 候选，同时返回 raw_quote 与原始偏移，不能冒充原文。

向量检索没有实现并已禁用。这里没有 BGE、OCR 或改写纠正；不修改 Material.text，不把多个段落拼接成连续原文。真实检索记录由 Locator.log_search 分配 ID，零命中不能证明全卷缺失。

verified 只证明引文在该输入文本中逐字存在。语义支持、可靠性及法律后果由 Scoped Review 和人工核验另行处理。定位失败不能成为已确认引用。

本轮源码整改未运行测试；相关回归在 tests/test_locator.py，待用户确认后执行。
