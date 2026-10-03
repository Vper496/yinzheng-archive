# 文书素材草稿

当前功能是《起诉意见书》来源素材草稿，不是完整或正式文书。生成器位于 `indictment.py`，从本次输入卷宗中切分固定原文单元，让模型只返回单元 ID 和顺序；生成器再用 `Locator` 对每项逐字复核，并只把原文节录写入正文。旧版模型自由事实叙述已取消；事实归纳、连接词、因果关系、主观态度、证据评价、罪名适用和移送结论都留给办案人员整理与审定。

每个节录在 `meta.citations` 中带 `token`、`material_id`、逐字 `quoted_text`、Locator 位置和 `context_limit=excerpt_requires_context_review`。节录不是完整事实认定，UI 应用 token 将正文引注映射到来源，并提示查看原卷上下文。旧 Mock 文书夹具只作测试/演示适配：它的自由文本不会进入新正文，只有能在原材料中逐字找到的 anchor 引文才可能保留；Mock 身份在正文和元数据中显式标明。

API 文书接口绑定已完成案审的 `run_id`、案件/罪名身份、运行完成与阶段状态、待核清单、冻结材料，以及包含完整最终结果目录的快照。生成器校验目录摘要哈希、成员 ID 和待核清单的一致性。缺少、错配或校验失败时返回阻断素材稿；不能用当前案卷替换运行时冻结输入。`meta` 保留运行绑定、快照校验、来源引用、阻断项、Mock 状态、人工确认状态和调用预算。POST 返回生成状态摘要；UI 需要来源映射或完整元数据时，再读取文书详情中的 `meta.citations`、`blocked_clauses`、`draft_qualification`、人工确认状态、运行完成状态、待核数量和快照校验状态。

API 的罪名标签与法条参数也只读取最终快照 `rule_context` 中的本轮冻结值；旧快照缺失或身份错配时返回409，不能用更新后的规则补旧运行。这些标签仍为未经法律审核的规则参数，不证明法条现行有效。

独立命令行素材稿不创建案审身份或最终结果绑定。调用必须显式指定案件和罪名，`--mock` 才会启用冻结 Mock；默认输出使用唯一时间戳文件名，显式 `--output` 若已存在则拒绝覆盖：

```powershell
python -m app.documents.indictment --case A --crime-id crime224 --mock
python -m app.documents.indictment --case B --crime-id crime287
```

所有输出均标为未完成、待人工核查的素材稿，且不代表完整或正式文书、证据充分、起诉或移送结论。意外返回的 Mock 回复在非 Mock 请求中会被拒绝并阻断输出。当前没有《呈请批准逮捕书》生成器，也没有 `templates/`、独立 `generator.py` 或 `anchors.py` 目录结构；演示时间和法律专业审定不属于此模块已验证能力。
