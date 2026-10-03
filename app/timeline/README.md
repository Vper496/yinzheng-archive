# app/timeline — 日期观察

## 当前输出

`extract(materials)` 只做确定性文本抽取，不调用 LLM。每条事件标记 `schema_version=timeline.event.v2`，保留材料 ID 和未裁剪的来源子串。`date` 按来源精度输出为 `YYYY`、`YYYY-MM` 或 `YYYY-MM-DD`；未知年份时为 `null`。不补造月首日或年首日。

完整日历日期会校验月份与实际天数；无年份的月日只在当前句或紧邻的前一句中存在唯一明确年份时推断，并通过 `date_inferred` 和 `year_inferred_from` 披露引用的年份来源。找不到唯一年份时保留 `date: null` 和 `date_status: year_unknown`。

同一句含多个日期时，只有标点能清楚划分日期所对应的片段，才抽取该片段的事件类型和金额。数字之间的 ASCII 逗号（如 `1,234`）不是分句符；无法划分时仅输出 `date_only_ambiguous_multiple_dates` 观察，不把整句内容复制给每个日期。金额用 `Decimal` 归一并以字符串返回，`amount_status` 和 `amount_omitted_count` 披露无效、超长或超过 64 项上限的金额；金额映射歧义、解析失败或超限时不返回部分金额列表。关键词分类是展示提示，不是法律判断。

可选 `fact_registry` 参数保留未来接入现有事实锚点的接口；当前 `builder.fact_registry.v1` 没有已归一的相对日期关系，因此 `次日`、`当日` 等不会被换算为日期，也不会逐事件调用模型。

## 关联与未实现项

抽取器不判断事件之间的冲突。若 API 将一份材料关联到某条冲突 Finding，标红也只能说明“材料相关”；它不证明该材料中的每个时间点都冲突。案件时间线路由仍返回 `501 not_implemented`，除非另行完成并披露案件级实现。
