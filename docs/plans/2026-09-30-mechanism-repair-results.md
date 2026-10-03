# 通用机制修复与三案回归

用户授权设计修复方案并由Luna/MAX子代理执行，实际三名gpt-6-luna/max；工具无x1.5倍率参数。方案见同目录2026-09-30-mechanism-repair-plan.md。工作分支fix/review-quality-gates，源码尚未提交；HEAD 9fdc35faa6d57aa5ef0376e6f055917706952644只是原fixture预登记提交，各轮实际源码以调用前SHA-256清单为准（run02/03为42文件，run04/05为44文件）。

## 修复的原因和机制

旧实现混淆了三个不同问题：整个要件是否适用、某个可选分支是否适用、证据是否齐备。说明文字也没有独立审核，候选已被删除后，说明和覆盖仍可能保留先前的推断；事实有依据又被当成结论类型一定正确。补提示词只能减少某次输出错误，不能保证各阶段保持一致。

本次把整体/分支范围结构化；新增读取全卷、规则和最终候选的说明复核，成功说明再交现有Jev覆盖门；对候选类型独立审核，更正事实再次核验，更正类型后重新校验真实检索日志。空候选时如实区分流水线完成、候选复核不适用、说明复核完成，不人为制造候选。未改变公共契约或法源规则。

## run02：运行失败保留

三案全部结束才统一检查，调整开始前42源码哈希无漂移，三案输入和预期均与原预登记一致。

| 案件 | 运行状态 | 可观察结果及限制 |
| --- | --- | --- |
| case01完整掩隐案 | 主流程完成，说明复核失败 | 无finding/pending；主体partial，客观/主观covered，第四要件partial；没有再因单位分支不适用排除主体，但身份材料与出罪条件完整性判断未达到事前覆盖预期。说明失败，不能裁定这些partial成立。 |
| case02两处差异掩隐案 | 主流程及候选复核完成，说明复核失败 | 数量八/九台与价格32000/36000两项分开保留待核，0已确认finding；主体covered；未见预设重大误报进入最终结果，但Jev主体二意见partial有分歧。 |
| case03网络赌场案 | GLM conflicts连续两次断流，主流程失败 | 未进入要件说明复核，无可用业务结果。 |

case01/02批量coverage_note_review均空content，提示分别14556/22055字符。旧日志无finish_reason/usage，不能证明token截断、输入过大或推理耗尽。失败说明被替换为安全note，real_review_completed/dual_live_completed均false。case03无鉴权/余额错误证据，保留实际断流失败。报告independent_20260930_case0N_run02.json及.calls.jsonl不改写。

## 运行稳定性修复

三案结束后只改执行组织和流式错误边界，未按单案输出改变语义提示或预期。逐要件调用每次仍传全材料、完整罪名规则、全最终findings/pending，只缩小本次输出的coverage_items；失败只影响该项，汇总完成要求所有项成功。

流式成功与异常均附stream_attempts：终包/DONE、finish_reason、返回的数字token用量、是否出现content/reasoning及错误种类，不存推理文本或凭证。明确length截断不作为结果；非length空终包和不完整流在原两次传输attempt内恢复；HTTP错误不自动重试。不用reasoning充当正文，不加总调用次数或输入长度硬上限。运行脚本保存遥测，便于后续区分服务故障与输出截断。

## 验证

- 最终本地 `python -m pytest tests/ -q --ignore=tests/evals`：217 passed，3条既有依赖弃用警告。
- 16份改动Python文件Ruff lint/format通过，git diff --check通过；这些测试未调用真实模型。
- run03源版本事前固定于tests/evals/results/mechanism_repair_20260930_run03_prereg.json。三案按原题各一次顺序真实回归；它们已用于诊断，不能称新盲测或计算整体准确率。

## 当前状态

run03三案全部结束，调用前42源码哈希在结束后零漂移；输入/预期及报告源码一致，原始成功回复清单可核对。三案主流程与候选复核完成，但说明阶段均失败，real_review_completed/dual_live_completed均false。

- case01无finding/pending；主体与第四要件partial仍未达到原覆盖预期。部分说明成功，未再把单位分支排除当作整个主体排除。
- case02数量与价格两项独立conflict成为最终finding，但数量争点又在待核中以gap重复保留，未满足无重复预期。
- case03资金缺证成为gap，不再把未调取资金材料本身认定程序违法；营利目的与情节数额两方面分别有说明，但最终问题与待核仍重复同一资金勾稽核心。
- 四个说明调用明确length截断、completion_tokens=16383；case03主体一次reasoning_tokens=16383且无正文，终于能确认这一类空回复由输出预算耗尽导致。不能据此追溯认定旧run02所有空回复都同因。
- branch引用只允许desc、未知分支强制材料引用，以及跨要件当前候选ID被拒，另导致结构校验失败。新增审查自身还缺少完整规则上下文，run03后统一修正，见修复方案最后一节。

run04集中更正已收拢。本地全套非评测240passed、17文件Ruff lint/format及diff检查通过；44文件事前哈希固定于mechanism_repair_20260930_run04_prereg.json，三案分别启动独立进程真实回归，全部结束后统一检查。原run01/02/03、输入、预期和他人修改均保留；未合并部署、未通知飞书。

既有流式即时展示链路在reset时保留已发出的进度结论，本次未改其前端契约；完整功能分工路径使用整包chat，失败不会形成成功RunOutcome。即时展示是否被误当最终结果需另核查。法律规则效力、owner/法律专家验收与待核前端契约仍未完成，不能用本次回归代替。

## run04：流程完整，业务仍有偏差

三案子进程全部退出0，无后台模型任务。44文件调用前后零漂移；三案输入/预期、报告源码、成功原始回复清单一致，无失败/Mock/缓存复放任务。核验见tests/evals/results/mechanism_repair_20260930_run04_digest.json。三案pipeline/scoped/coverage/real/dual均完成，但这只代表执行完整。

| 案件 | 真实任务回复 | 最终结果与未通过处 |
| --- | --- | --- |
| case01 | GLM15 / DeepSeek7 | 0 finding / 0 pending；覆盖partial/covered/covered/covered。主体因未逐字出现规则中的某种身份材料名称降为partial，与原预期不符。 |
| case02 | GLM16 / DeepSeek21 | 两处数量与价格差异分别成为conflict；另有出罪条件gap、价格待核重复。主体covered，其余covered/partial/partial；额外必补及重复未通过。 |
| case03 | GLM15 / DeepSeek12 | 0 finding / 2 pending gap，资金未调取不再误标procedure；分别涉及营利目的与后台数额，但共同资金勾稽核心是否重复仍需核查。四项partial，主体仍未达原预期。 |

12项说明全部通过结构/来源校验，未出现run03的说明截断。case02说明后主体门有DeepSeek降级，其他三项Jev自行完成；case01/03说明后四项均Jev自行完成。初始门与二意见另有降级，不能称全部Jev判断独立成功。

统一读完run04后继续通用更正：逐字引文校验与语义证据覆盖分开，保留真实形式缺失/未知保护；条件或可选路径须核对触发前提及实际主张/采用，不能只因规则列出就列为必补；显式Auditor同核心分组的守卫按对象/金额/数量/时间维度比较，单边额外背景不单独否决，真正互不包含的值仍保护。未改法源、输入或预期。run05需另冻结且完整保留run04，仍称回归。

## run05：最终整合后的回归

三名原Luna/MAX子代理分别完成说明、覆盖门、候选语义与去重修复。主审进一步修正可选数值类别缺失引起的KeyError，并补单侧浓度反例；原说明/当前候选不能循环证明可选路径已经触发。说明版本v4、候选复核v11。真实不同对象、数值、方向及独立证明步骤仍保留；同一具体缺证因法律用途不同不自动拆成多个事实问题。

本地完整非评测260passed，3条既有依赖弃用警告；17文件Ruff lint/format和git diff检查通过。这些是确定性/接口及提示接线测试，不证明真实模型必然作出正确语义判断。44文件冻结于tests/evals/results/mechanism_repair_20260930_run05_prereg.json；三案独立进程真实回归已全部结束，源码零漂移、输入/预期/成功回复清单一致。原预期与各轮失败保留。

| 案件 | 回复与耗时 | 结果及状态 |
| --- | --- | --- |
| case01 | GLM16 / DeepSeek11，640.66秒 | 0 finding / 0 pending，四项covered；流程/说明/双真实完整。说明仍有备位分支未知被写成泛泛核对点的问题，未作为额外finding或pending。 |
| case02 | GLM16 / DeepSeek19，701.25秒 | 数量、价格两个独立conflict，0 pending，未再保留可选出罪条件gap；覆盖covered/covered/covered/partial。但elm3说明非法JSON，使用安全note，coverage/real/dual未完成。 |
| case03 | GLM14 / DeepSeek18，655.69秒 | 1条具体资金gap、0 pending，三个同核心候选合并；覆盖covered/partial/partial/partial；流程/说明/双真实完整，类型与核心重复问题符合本案预期。 |

全部模型任务有正常stop终包，没有任务失败、截断、Mock或本地回复复放；case02失败发生在JSON语法校验，非模型传输失败。原reply id31的rule_assessment.text后提前闭合，再输出rule_quotes和额外闭合，JSONDecodeError位置2886；该项未误报成功，原覆盖值保留，二意见指出elm3需partial。零退出码不能代替严格完成标记。

run05全部结束后仅继续说明层修复：语法错误可调用一次只改格式的恢复，必须保留有序字符串和数值等词元，再执行原schema/来源/候选核验；语义/来源/结构错误不重试，仍安全失败。进一步明确已满足择一实际路径时，备位分支未知本身不构成必补或整体降级。新版本需另冻结run06，不改写run05失败。

## 最终格式恢复与run06

说明版本v7：共享响应结构只指导字段层级恢复；仅JSONDecodeError可触发一次格式修复，有序字符串/数字/布尔/null词元必须保持一致，重复JSON键拒绝；合法JSON的来源、结构或语义错误不会择优重试。恢复前后回复、原错误与调用数记录在元素事件，runner如实计入独立格式恢复调用。择一规则已有实际路径和共通必要依据时，未单独评价的备位路径不自动成为全要件缺口；真实必备形式与独立实际路径缺证仍保护。

最终本地非评测267passed、3条既有依赖弃用警告；18文件Ruff lint/format、diff检查通过。45文件冻结于tests/evals/results/mechanism_repair_20260930_run06_prereg.json。run06三案独立进程真实回归进行中，全部结束后统一分析。

独立恢复测试通过：tests/evals/probe_coverage_format_repair.py以run05 case02 call31的原始非法回复作为显式输入，只对格式修复发起1次真实DeepSeek调用。原/修复218个有序内容词元完全一致，重新通过全材料、规则、候选及来源结构校验；代码哈希与run06冻结版一致。报告coverage_format_repair_20260930_run05_followup.json明确full_pipeline_rerun=false，不能冒充新的一次全流程或改写run05失败。

用户要求停下来审视结果。run06作为最后一轮，停止继续修改源码或自动增加轮次；当前仍在复核/说明阶段，最终报告未保存，45文件零漂移。后续只收拢该轮证据、汇总剩余问题，不把发现新问题当作自动追加修复/重跑授权。
