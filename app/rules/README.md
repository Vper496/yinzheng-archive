# app/rules — 覆盖规则编译

Owner：毕鑫。当前数据是 data/standards/element_rules.yaml；主链加载，coverage.py 编译 coverage_rule.v1。没有规划中的 loader.py / mapper.py 或自动认证专家审核功能。

传统 required_evidence / checks 仅作为未审核的证据映射线索，不能从字段名推断法律必要性。可聚合核心规则须声明法源、版本、人工审核记录、共同义务、分支与触发、替代项与穷尽性；引用须能在原规则字段回查，coverage_review 内自报引文不能自证。审核字段是声明，代码不能鉴定审核人身份或法条现行效力。

模型仅关联输入 ID 和语义状态，代码聚合替代项及必要义务。可选/从宽/加重/解释参考目录不进入核心必要项；异常参考目录隔离。未审核、未明适用性或无法完整核对时，最终 verdict 为 null / unverified，不自动判 covered、missing 或 not_applicable。

实际已有规则尚缺足以放行必要性聚合的人工审核资料；本轮不虚构签字或改动法规语料。回归源码已补，均未运行，不能声称已完成专家审定。
