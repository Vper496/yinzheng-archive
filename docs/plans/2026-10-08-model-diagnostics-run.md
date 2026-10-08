# 2026-10-08 三模型异常日志与真实案例检查

## 结论

- 只运行一次完整真实案例 A：`A-8f39b985`，2026-10-08 14:36:31（北京时间）启动。
- GLM 真实 HTTP 返回正常（200、stop），但抽取校验失败：`Atomic fact quote is not verbatim in its source`（抽取引文不是原文逐字引用）。本次流程未到 Jev/DeepSeek；不能把未调用当成模型成功或失败。
- 为检查另外两模型，使用历史 A-b00a7496 的留档材料/候选补做两次独立真实任务，不是第二次整案，也不冒充本轮下游运行。
- Jev：生产客户端/共享调度、2秒期限，案例A重建12问题请求；1次HTTP，0次重试，ReadTimeout，未收到HTTP状态。排队0.006368秒，HTTP耗时2.448087秒，总耗时2.478秒。不是零HTTP排队失败；单次不能区分跨境网络与供应商处理延迟，更不能认定API整体不稳。
- DeepSeek：low/32768，案例A全部14段材料、历史原始q1来源核对，1次HTTP200/stop，21.660秒，input3049、completion4736、reasoning4078；5条事实通过来源/逐字引文校验，无截断。

## 日志改动

7个生产文件：app/diagnostics.py、app/jev/transport.py、app/jev/client.py、app/jev/context_router.py、app/agents/llm.py、app/agents/functional_builder.py、app/orchestrator.py。

记录异常类型和原因链、连接/读取/HTTP/JSON/排队等分类、阶段、HTTP状态与耗时；修正排队失败未累计等待时间的观测遗漏。GLM校验失败在事件与checkpoint调用记录中保留具体已知校验原因。GLM/DeepSeek每次请求及Jev实际HTTP/传输失败写入systemd日志，最终模型观测保留异常字段。只保留已知校验提示，不记录任意异常原文、请求正文或密钥。没有更改模型参数、调用预算、重试策略、规则或放行条件。

补充探针首次捕获的原因链为ReadTimeout → ReadTimeoutError → TimeoutError；首版分类错误优先采用最内层通用TimeoutError，原始探针JSON中的error_reason因此是deadline_exceeded。已修正为优先采用外层具体类型，并加嵌套异常回归；原记录保留不改写。判定读取超时的依据是原始exception_type=ReadTimeout，不依赖该初版分类。分类修正不追加模型调用。

## 检查与发布

- 本地及线上候选目录57项相关测试通过；日志分类、脱敏、零HTTP排队等待、流中断、GLM失败分支通过。
- 扩大路由测试：线上原代码39通过/4失败；新代码95通过/相同4失败（最终增加嵌套分类回归后的专项另57通过）。四项是既有路由失败，不宣称全仓通过。
- diagnostics/transport/client/router/functional_builder/orchestrator及新增Jev/诊断测试lint通过。llm原有lint问题未扩大处理。
- 14:36:18发布日志，14:39:55发布原因链分类修正。均确认无活跃整案后备份重启，7文件哈希核对，health正常；.env/config/规则哈希未变。第一轮备份保留部署前状态，第二轮备份保留首版日志。
- 原始记录及脚本：项目根 `后端审查/整改/release-20261008-model-diagnostics/`；可复现模型探针 `tests/evals/probe_case_a_models_20261008.py`，运行读取脚本 `tests/evals/inspect_model_run_20261008.py`；摘要数据 `tests/evals/results/model_diagnostic_20261008/`。
- 共新增GLM1次、Jev1次、DeepSeek1次真实HTTP请求。无额外整案、自动重跑或准确率评测。未提交或推送Git。
