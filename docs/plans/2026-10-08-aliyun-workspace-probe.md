# 阿里云业务空间决策模型调用核验

用户提供业务空间ID及Key，授权检查可用性。Key仅传入独立进程内存，不保存到文件/代码/日志；没有更改生产配置或模型。

北京业务空间路径 `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone`，model=`decision-model-preview`。

1. 单问题Noul：HTTP200，答案noul=1，input27，约0.113秒。此为连通性探针，不是业务准确率检查。
2. 历史案例A留档重建12个Noul问题，另加1个Choice结构兼容问题：一次请求HTTP200，13个答案通过现有JevClient解析与概率校验，Choice含choice/probabilities/confidence。input1883，实际请求约0.227秒，服务端latency_ms=129.3。Choice只检查事实对象是否包含来源引用，不作法律判断。

共2次HTTP，无重试/整案/GLM/DeepSeek调用。小样本不能证明长时间/并发稳定，也不证明判定准确率或置信度阈值可直接沿用。当前生产仍走OpenRouter/Jev；正式接入需要端点、凭据、模型来源、错误处理及日志适配，并重新评测阈值。

可复现脚本 `tests/evals/probe_aliyun_workspace_20261008.py`，只从进程环境读取ALIYUN_DECISION_WORKSPACE_ID/ALIYUN_DECISION_API_KEY；结果 `tests/evals/results/aliyun_workspace_20261008/probe.json`。服务器脚本/结果位于对应release目录。
