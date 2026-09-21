# app/rules — 证据标准规则表加载与校验

**Owner：毕鑫** ｜ 契约：`docs/contracts/rules-schema.md` ｜ 数据落位：`data/rules/{crime_id}.yaml`

## 职责

规则表（作品的护城河载体）的加载器与校验器：读 YAML → 结构化对象 → 供流水线（要件映射、gap 判定依据）与前端（规则展示/演示"专家可编辑"）使用。**schema 校验器是关键**：YAML 不合 schema 启动即报错，让侦查学专家敢手改、改坏了立刻知道。

## 内部结构规划

```
rules/
├── loader.py            # 读 data/rules/*.yaml -> RuleSet（带缓存）
├── validator.py         # 启动时全量校验（element_id 唯一性/必填字段/枚举）
└── mapper.py            # 必需证据类型 ↔ Material.doc_type 映射表
```

## DoD

- 首批 3 罪名（crime224/crime266/crime176）过校验 + 蒋南飞老师审定签字（记录进 decisions.md）；
- 故意改坏一个 YAML → 启动报错信息能指出文件与字段（专家体验）。

## 边界与禁止

- 代码不含任何规则内容（知识全部在 YAML，专家编辑不动代码）；
- element_id/check_id 永不改号（见 rules-schema.md 字段纪律）。
