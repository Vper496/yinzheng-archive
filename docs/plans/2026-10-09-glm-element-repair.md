# 2026-10-09 GLM 要件草稿校验失败修复

A-86affb85在element:elm1产生没有明确unresolved事实依据的gap，旧逻辑只有extract重生成一次；element失败即停止后续要件。修复未放宽_candidates来源校验：要件JSON/合法性失败按原事实重生成一次；再次失败仍incomplete，预算和取消路径保留。提示明确没有符合条件的待核事实时findings=[]、analysis必须完整，不得新增事实或改kind。

验证：26项Builder/抽取/要件回归通过；含Scoped的相关回归85通过；覆盖阶段18通过，共103项。新增测试覆盖首次失败后恢复、二次仍失败与预算不足不启动额外调用。

真实验证仅重放旧运行elm1输入（74事实/9专项候选）：1次GLM HTTP200/stop，6.361秒，0缺口候选、5关联事实，原严格校验通过。这不是全案重新验收，不能由一次探针承诺模型每次成功或法律判断正确。记录real-element-probe.json。

部署仅app/agents/functional_builder.py，旧线上与Git基线逐行一致后保护哈希；无活跃运行/上传时备份并重启，health=ok。生产提示版本functional-builder-v12-element-repair。项目根证据后端审查/整改/release-20261009-element-repair/。无新依赖，不改前端/检索提示或其他模型。
