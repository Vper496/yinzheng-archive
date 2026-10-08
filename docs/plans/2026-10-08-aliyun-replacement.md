# 阿里云决策服务工程适配与线上替换

2026-10-08 15:32:05（北京时间）发布。用户在看过差异后明确要求工程适配并替换，不再以初始对照一致率为替换前提。

## 当前运行状态

- DECISION_PROVIDER=aliyun，model=decision-model-preview，使用用户确认的业务空间北京systemone入口。
- 实际model/provider/engine及公开health的decision_model均披露阿里云；JevClient、目录名和jev事件名保留兼容，不代表仍调用旧模型。
- Key只存服务器私有.env，权限0600；本地源代码、测试、日志及证据不包含Key。此前只测试时未保存Key，此次明确上线授权后才配置。
- 旧OpenRouter代码与配置留作显式回滚，没有自动双发或自动回切。

## 工程改动

1. 新增provider配置，区分地址、模型、凭据与模型来源。默认开发环境仍为OpenRouter；线上以私有配置选择Ali。
2. 对当前路由Noul问题，传输内部使用明确的相关/无关Choice。每个问题写出实际condition/anchor，去掉共享state里重复的目标列表；cases形式的小测试把各自原文与条件写进对应问题。完整passage原文保留。
3. 直接使用厂商related概率，不归一化改造、不通过阈值调大制造一致率。严格检查两项概率齐全、有限且在0到1、概率和为1、Choice及confidence合法；不完整输出按失败保留原文。
4. 同时保留原生confidence。只有满足原阈值且confidence至少0.6的判断才能标相关或排除；低置信判断保留，缓存复用也保留confidence限制。0.12/0.65分拣阈值不变。
5. 阿里云默认分拣worker改为2，与默认传输并发对齐。保留12问题的focus批次、48逻辑调用和60秒墙钟期限；bridge的每种关系拆为单题，避免关系间指代干扰。低预算/超时仍保留材料。
6. Ali使用独立共享调度库；529纳入已有有界恢复（最多1次重试及原请求总期限），不无限重试。具体异常日志继续保留。
7. 来源逐字引用、定位、法律审核资格、GLM/DeepSeek参数、API与规则受保护文件保持原哈希；无新依赖、前端发布、Git提交或推送。

## 实际检查

- 原线上同一套离线测试：105通过、8失败；候选：114通过、相同8失败。新增9项provider测试覆盖地址/凭据选择、请求不可变、实际正类概率、概率缺项/NaN/非法和、Ali HTTP适配与低置信负例缓存保护。既有失败为4项旧coverage gates测试、4项路由测试，不宣称全仓全绿。
- 候选及生产各2次真实完整客户端/共享调度/适配/路由请求：否认收到转账判相关，病历与另一人的转账金额判无关；第二次相同输入走缓存，不增加HTTP。均Ali200，来源为decision(aliyun/decision-model-preview)，0次OpenRouter。
- 公网health确认配置可用并披露Ali。生产Mock案例A-8ac19984完成，保留8个预置待核样例；Mock不证明真实法律审核通过。
- 6生产文件与manifest哈希一致，备份/opt/yinzheng-backups/pre-aliyun-decision-20261008T073203Z；DEPLOY_VERSION新增decision_hotfix。发布前及停服务后均确认无活跃案审。

## 残余能力差异与实验范围

这是工程适配及服务替换，不是将阿里云能力变成Jev同等水平。

初版binary Choice仍受模糊共享目标影响。清理共享目标后，48个简单明确文本检查符合原预期；24个补充关系样本中15个符合原排除/保留标签，另外9个额外保留（部分最初判相关，低置信保护将其转待核）。12个已知相关/否认/更正/来源样本未被误排除。历史样本无专家金标，不用Jev答案充当正确答案。

还试过每个问题单独HTTP：请求量98次，未消除上述补充样本差异，因此未把该高请求量策略用于生产focus主链。生产仍批量12题；只拆bridge关系。早期24个补充样本后来被多轮复用，不将其描述为最终独立盲测。

本轮实验12+12+98次，加候选/生产各2次完整客户端真实请求，共126次Ali HTTP，无新GLM/DeepSeek调用。单次失败/成功、生成速度与保守保留均不代表法律准确率、概率校准或高并发稳定性认证。

部分无关材料仍会待核保留，可能增加后续模型核查量。60秒路由墙钟期限包含中间GLM耗时的既有机制没有在本轮改变；预算耗尽继续保留材料。GLM提取引文非原文逐字一致的独立问题未修复，也未重跑真实整案。

## 证据

- 生产改动：app/jev/provider.py、transport.py、client.py、context_router.py、app/config.py、app/diagnostics.py。
- 离线新增测试：tests/test_decision_provider.py。
- 可复现真实脚本：tests/evals/validate_aliyun_adapter_20261008.py、probe_aliyun_integrated_20261008.py（仅从环境读取Key）。
- 原始实验、生产冒烟：tests/evals/results/aliyun_adapter_20261008/。
- 发布包、测试对照、manifest、deployment、verification：项目根后端审查/整改/release-20261008-aliyun/。
- 服务器目录：/opt/yinzheng-releases/20261008-aliyun-adapter/。
