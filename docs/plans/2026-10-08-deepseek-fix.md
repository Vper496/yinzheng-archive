# DeepSeek复核截断修复

用户授权先修DeepSeek；Jev替代由用户继续研究。修改4个生产文件：config显式auditor low并定义32768额度，llm将该参数传给DeepSeek，Scoped与覆盖审核共用额度。来源、语义、规则、完整终包与截断保护均保留，不删卷宗或直接放行部分正文。

## 实际检查

- tests/test_llm_stream.py、test_scoped_review.py、test_coverage_review.py、test_coverage_rules.py、test_document_mock.py共101项通过，3项依赖弃用警告。新增回归确认DeepSeek收到low及32768，输入不被截短，原有length截断拒绝测试通过。
- config、Scoped、覆盖及测试Ruff lint通过；Scoped、覆盖与测试format通过；Git diff空白检查通过。llm.py存在原有UP035/B023 lint问题，本次参数修改未处理它们，不宣称全仓lint或全量测试通过。
- 隔离候选目录使用当前服务器app与4文件覆盖，凭据只读入独立进程，没有输出或复制凭据。对历史A-b00a7496的原q1及冻结14段材料发1次DeepSeek来源核对请求：HTTP200，finish_reason=stop，input3049、completion6774、reasoning6269，30.236秒，5条事实通过来源格式和逐字引文校验。没有调用Jev或追加重试。它不是历史source_recheck更正陈述的精确重放，不作前后速度或准确率比较。

## 发布

北京时间2026-10-08 14:10发布。在确认后台没有running/queued任务后备份4文件、更新并重启API；公网health正常，4文件哈希及low/32768配置核对通过。备份为 `/opt/yinzheng-backups/pre-deepseek-budget-20261008T061026Z`，发布目录 `/opt/yinzheng-releases/20261008-deepseek`。Jev三文件、.env、规则原始哈希保持不变，前端未改。

本地证据：项目根`后端审查/整改/release-20261008-deepseek/`内manifest、probe、deployment、verification及发布脚本。分支fix/deepseek-review-budget-20261008；未提交或推送。

## 尚未验证

未重跑完整案件，不能承诺所有输入不再截断、真实模式整案完成或质量不变。首次GLM抽取失败、覆盖事实关联失败、规则未经人工审核、Jev排队超时、页面刷新恢复等属于此前发现的独立问题，未借本次修复变更。
