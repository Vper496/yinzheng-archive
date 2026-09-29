# 大卷宗案审质量修复计划（2026-09-29）

## 目标与边界

以本轮 69 段、14 次 map + 1 次 reduce 的匿名合成卷宗案审为复现依据，修复“局部缺失覆盖全卷”“引用存在但结论不成立”“同题重复与错罪名编号”“表格内容漏解析”。只使用合成测试材料；不修改 API/Material/Finding 契约、罪名规则表和评测口径，不重跑付费评测。当前工作分支：`fix/review-quality-gates`。

## 并行任务

| 线 | 独占文件 | 交付与验收 |
| --- | --- | --- |
| 解析（Luna MAX） | `app/ingest/parser.py`、`tests/test_ingest.py` | DOCX 正文段落与表格按阅读顺序转成 Material；表头与数值不丢；既有无表格卷宗解析不变。 |
| 构建（Luna MAX） | `app/agents/builder.py`、`tests/test_builder_chunked.py` | 跨块覆盖聚合保留关联材料，不让单块 missing 覆盖其他块证据；提示词动态使用所选 crime_id；不增加每轮模型调用次数。 |
| 门禁（Luna MAX） | `app/agents/auditor.py`、`app/agents/adjudicator.py`、独占新测试 | 所有 Finding 均校验规则编号与本轮罪名；同问题改写去重，独立问题保留。 |
| 集成（主代理） | `app/agents/semantic_audit.py`、`app/orchestrator.py`、独占新测试 | 对已定位候选进行批量语义复核，记录真正发生的模型调用；失败路径可见，不伪称已审。整合三线并跑全量测试与 Ruff。 |

## 验收门槛

1. 用无需 API Key 的合成单测复现：一批 missing、另一批 partial/covered 时，全卷不能直接变 missing；`linked_material_ids` 不丢。
2. 错罪名规则编号（如盗窃案中 `R-crime224-elm2`）不能通过任何类型的 Finding 门禁；正确编号正常通过。
3. 原文引文能定位但不能支持“矛盾/缺签名/必须排除”的候选须被标为不可靠并拦截或明确降级；不把检索日志当成事实证明。
4. 相同模拟价格问题的改写不重复输出；不同事实与独立材料不被误合并。
5. 显式检查 `python -m pytest tests/ -q --ignore=tests/evals` 与 Ruff 退出码；不触发真实模型和评测 API。

## 另需拍板的后续口径

Jev 异议是否自动改变最终结论，以及审计模型不可用时是否阻断案审，属于结果门禁策略；先做可审查实现与诊断，不擅改现有 API 契约或评测口径。运行结果持久化与 PDF/OCR 支持独立排期。

## 本轮执行结果

- 三名 GPT-6 Luna MAX 子代理分别完成解析、Builder、Auditor/Adjudicator 任务；主代理完成独立内容复核和跨模块整合。
- 旧案例 A Mock 固化件的三条程序结论引用不存在的规则编号，已改成当前 `crime224` 的有效要件编号；8 条演示结论保留。
- 本地 113 项非评测测试、目标文件 Ruff lint/format、`git diff --check` 均通过。未调用真实模型；修复实际效果仍需用合成大卷宗做一次受控验收。
