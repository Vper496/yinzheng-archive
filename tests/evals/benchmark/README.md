# 固定三案回归基准

统一入口：

```powershell
python -X utf8 tests/evals/benchmark_review.py run --run baseline001
```

默认仍运行 suite 中全部三案。需要单案诊断时可指定`--case`，也可用`--cases`指定多案；每次仍使用新标签，不覆盖历史目录：

```powershell
python -X utf8 tests/evals/benchmark_review.py run --run remediationcase0320261003a --case case02
python -X utf8 tests/evals/benchmark_review.py run --run selected01 --cases case01 case03
```

选择只影响本次执行和冻结记录，不改 suite、材料或预期。`freeze.json`只列实际选择的案，并将`runtime_settings.case_workers`记为实际并发数（不超过suite配置）。材料与预期固定在`fixtures/independent_20260930`；生成器不再执行，expected不进入模型上下文。三案分别检查：完整材料无硬造问题、两处独立数量/价格差异、具体资金链缺口与记账/到账区别。

每案一个独立进程、一次真实模型流程；并发数由选中案数与suite配置共同决定。每个分拣器最多四个工作线程。v4的默认HTTP调度由本机跨进程预算约束为全局两路、启动间隔0.1秒；调度设置随运行冻结。沿用现有生产格式恢复/降级策略，不添加整案重跑或历史回复缓存。案件内共享原子概率索引属于本轮模型结果复用，记录cache_hits；没有把旧运行答案当本轮真实调用。源代码、规则、材料、原预期、基准脚本和模型配置在启动前哈希冻结，结束前不修改。401/403及永久402使后续请求停止；metadata明确的暂时在途402只有带有效Retry-After才有界重试，429也有界退避。Jev记录在实际HTTP边界，每一次失败/重试都独立计数，保留安全metadata与Retry-After；超时不重试，未完成案仍记录失败。HTTP成功观测同时保存响应payload、状态码和安全usage字段。

每次保存`freeze.json`、每案结果/原始chat回复/Jev请求与响应/进程日志/来源核验、统一`summary.json`。案卷报告保留`completion_status`、`stage_statuses`、结果snapshot、最新builder checkpoint和部分结果。返回了结果对象只表示有输出；只有完成状态及所有必需阶段都为`complete`，并有当前合法任务的真实GLM/DeepSeek HTTP证据，自动完成检查才通过。`unverified`、`incomplete`、缺阶段或缺真实调用都不能通过。质量检出判读、流程完成状态、覆盖预期和法律资格分别记录；法律规则未审核或人工审批待办时如实标出，不宣称法律资格已获确认。没有质量判读时明确`awaiting_review`。

质量判读按原expectations逐项核对：核心检出分别计已确认与具体待核；不把同一输出算两个独立问题；额外输出逐条判断是否有据、误报或未明；禁止推断与每项覆盖说明全部核对。原预期不因运行结果而改写。判读保存为`quality-review.json`，绑定freeze和本次选中案的报告SHA-256；由当前Codex对照源材料做可复查判读，不冒充第三方或法律专家审定。用以下命令输出正式汇总：

```powershell
python -X utf8 tests/evals/benchmark_review.py score --directory tests/evals/results/benchmark/baseline001 --review tests/evals/results/benchmark/baseline001/quality-review.json
```

保留检出、误报、重复、无据推断、待核、覆盖状态、模型调用、Jev失败与降级、耗时。仅报告接口实际提供的token与Jev usage.cost；chat总账单和完整总成本缺失时标null，不估价。单轮三案是开发回归基准，不代表稳定性、全罪名准确率或盲测。

三案全部结束后统一判读，失败也成为本次基线；不按结果立即追加补丁，不挑最好一轮。后续修改仍用同一suite和预期的新标签，与baseline001逐项对照。
