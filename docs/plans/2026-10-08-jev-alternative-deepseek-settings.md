# Jev 国内 API 替代与 DeepSeek 截断核验

2026-10-08。本轮查看官方公开文档及线上代码/历史运行，另做本地拦截请求参数检查。不更换模型，不修改生产代码或配置，没有新的付费模型调用。

## 国内替代：阿里云百炼 decision-model-preview

官方模型文档：<https://help.aliyun.com/zh/model-studio/decision-model-preview>

官方 API 文档：<https://help.aliyun.com/zh/model-studio/decision-model-api>

这是已提供 API 的结构化决策服务，而不只是让聊天模型生成分类答案。支持choice/noul/score，返回选项概率、choice/score置信度、noul P(yes)，不生成正文。官方API协议为TypeSafe System One，与当前Jev的state/questions以及answers格式接近。是国内可用服务入口；不能据此声称底层一定是与Jev完全独立的国产基础模型。

- 北京端点：`https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/systemone`
- 请求：`model=decision-model-preview`、`state`、`questions`；问题类型choice/noul/score。响应为`answers`，并有request_id/usage/latency_ms。
- 凭据：百炼API Key（环境变量DASHSCOPE_API_KEY）和对应业务空间WorkspaceId；需选北京区域。
- 文档列出输入上限65536 tokens，建议每请求问题不超过16个；当前路由focuses_per_request=12在该建议内。
- 官方模型页标注preview、限时免费、北京RPM1200/TPM2000000。本轮没有验证用户账号是否可用或实际延迟，不用官方示例52.9ms当本项目实测，不保证持续免费。
- 适配范围：端点、鉴权、model/provider、服务错误与观测字段；现有choice/noul判断标准可作为输入迁移。仍需重新检查阈值效果、排队与超时，不能只换地址就宣布消除现有问题。

## DeepSeek实际请求设置

线上Auditor路由为DeepSeek官方直连`https://api.deepseek.com/chat/completions`，model=`deepseek-flash`。当前Scoped invoke显式传入`max_tokens=16384`，`max_attempts=1`，总阶段deadline900秒、输入字符上限80000、正文字符上限100000。

底层HTTP请求为两条messages（system及user），`stream=true`、`temperature=0`、`response_format={"type":"json_object"}`、`max_tokens=16384`。没有tools、历史多轮messages、thinking或reasoning_effort字段。虽然llm.py注释提到DeepSeek默认输出预算，但这个调用方已传16384，实际不使用官方默认值。

本地用假requests.post捕获同一参数构造路径，确认上述字段；结果在项目根`后端审查/整改/diagnosis-20261008/deepseek-payload-check.json`。这是示例输入的参数检查，不是恢复历史原始请求，也没有实际发网络请求。

官方当前文档：

- <https://api-docs.deepseek.com/zh-cn/api/create-chat-completion>：thinking默认enabled，reasoning_effort默认high；可显式none/low/high/max。思考模式未设max_tokens时默认64K，而本项目明确限制16K。
- <https://api-docs.deepseek.com/zh-cn/guides/thinking_mode>：思考模式中temperature不生效，因此temperature=0不能降低思考强度。
- <https://api-docs.deepseek.com/zh-cn/quick_start/pricing>：当前deepseek-flash支持1M上下文。文档当前对应版本为DeepSeek-V4.1-Flash；线上历史日志只回显别名，不据当前页面推断历史请求的不可变权重版本。

## 截断那次到底发了什么

阶段为source_recheck/q1：针对上一步建议更正的候选陈述，再核对它是否被卷宗原文支持。输入由SOURCE_SYSTEM及user JSON组成；user包含candidate（更正后的类型和陈述）、document_inventory（文书目录）、selected_excerpts（所选原文）。该小案路由选择全部14段材料；SOURCE_SYSTEM要求逐项拆事实、给supported/contradicted/not_shown并附逐字引文。没有让模型写完整起诉意见书，没有拼接历次思考内容。

历史原始HTTP请求全文未留存，不能恢复更正陈述的确切文字。但厂商usage留存了实际输入量，足以区分输入溢出和输出预算耗尽：

| 记录字段 | 实际值 |
|---|---:|
| prompt_tokens（实际输入，含提示） | 2423 |
| completion_tokens（思考加输出） | 16384 |
| reasoning_tokens（思考） | 15525 |
| completion_tokens减reasoning_tokens | 859 |
| total_tokens | 18807 |
| finish_reason | length |
| HTTP状态 | 200 |
| error_kind | length_truncated |

结论：这次不是输入材料把上下文塞满，而是默认高强度思考与调用方16K输出额度不匹配，输出恰好耗尽16384后被截断。输入只有2423 tokens；无法用“卷宗太长”解释其直接终止原因。859是记录中扣除思考后的剩余输出token数量，不声称是可用完整JSON长度。复杂核对任务可能增加思考，但本轮没有做不同输入或设置的对照实验，不能进一步断言哪句提示导致长思考。

## 可供用户决定的调整方向（尚未实施）

1. 保留思考模式，显式设low并重新确定输出额度；避免依赖默认high。
2. 对单纯的逐字来源核对单独试验非思考模式，复杂语义审查保留思考。不能直接假定质量不变。
3. 仅增加max_tokens可能减少截断，也可能增加等待与费用，不能把它当提速方案。
4. 当前任务的输入量不支持优先删减卷宗原文来修这个截断；若后续缩小输入范围，必须保证核查上下文完整。

所有方案仍须小范围真实验证后判断，本轮只完成资料与历史证据核验。
