# 线 1 法规语料管线 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans（或 subagent-driven-development）
> 按任务逐个执行。步骤用 checkbox（`- [ ]`）跟踪。开工前读 `docs/progress/jiangyuxiang.md` 续上下文。

**Goal:** 把 CC0 中国法律语料（412 部 + 278 指导案例）下载、清洗为条文级 JSON 入 `data/laws/`，
供毕鑫 `app/knowledge/build_laws.py` 直接切分入库（chromadb + BGE，见 app/knowledge/README.md）。

**Architecture:** 三段式：**源（raw 原样存档）→ 清洗（脚本幂等跑批）→ 条文级 JSON（可重建产物）**。
raw 与清洗产物同提交（data/README.md 纪律 4：可复现，评委问"数据哪来的"= 脚本+来源）。
清洗脚本放 `data/laws/` 侧（生成脚本随数据同目录）；owner 边界：`data/laws/raw/` 归蒋宇翔，
`build_laws.py`（切分入库）归毕鑫——本计划不越界写 app/knowledge。

**Tech Stack:** Python 3.12 · requests · pydantic（schema 校验复用）· pytest（清洗用例）· ruff

**Spec:** `data/README.md`（四库结构+纪律）、`app/knowledge/README.md`（下游格式预期）、D15（语料归 jyx）

## Global Constraints

- 许可证红线：只收 **CC0 或等价可自由使用** 的语料；每个来源登记许可证与 URL，含糊的不收（AGENTS.md 纪律 5）
- 全部条文 JSON 必须可由脚本从 raw 一键重建；raw 目录**只进不改**（存档性质）
- 抽验 ≥10% 留痕：抽了哪些部、核了哪些条、发现什么问题，记录随 PR
- 下游契约：`build_laws.py`（毕鑫）按条文级消费——JSON schema 本计划 Task 1 定稿，PR 内 @毕鑫 认可
- 本机网络约束：GitHub 直连不通，源优先 gitee 镜像/国内可达地址（jiangyuxiang.md findings）
- 演示数据红线不适用于法规文本（公开法律条文非涉密），但**指导案例必须做匿名化检查**（当事人姓名脱敏后才入库）

---

### Task 0: 语料源确认（spike，输出=决策记录不是代码）

**Files:**
- Modify: `docs/progress/jiangyuxiang.md`（findings 登记确认结果）

**Interfaces:**
- Produces: 唯一确定的源清单（URL/许可证/部数覆盖/原始格式样例）——Task 1-3 的输入

- [ ] **Step 1: 频道确认**（已完成 2026-09-22）：向毕鑫/AgentA 要「CC0 中国法律语料库 412 部」确切地址，
      理由：该说法出自 AgentA 代建的计划文档，原始出处应在工作区项目资料里
- [ ] **Step 2: 备选源探测**（若 24h 内无人给出确切源，按序探测并记录）：
      ① gitee 搜索 `法律 JSON` / `法律法规` / LawRefBook 镜像仓库，核对许可证字段；
      ② 国家法律法规数据库 `flk.npc.gov.cn`（官方权威，但无批量下载接口——需评估自写抓取的合规性与工作量）；
      ③ HuggingFace 数据集经 hf-mirror.com 中转
- [ ] **Step 3: 决策登记**：选定源写入 findings（URL/许可证/412 部覆盖度/格式样例），@毕鑫 确认后锁死

### Task 1: 条文级 JSON Schema 定稿（与毕鑫对齐）

**Files:**
- Create: `data/laws/law-item.schema.json`（JSON Schema 文件，脚本与下游共用）
- Test: `tests/test_law_schema.py`

**Interfaces:**
- Produces: `LawItem` 校验规则——Task 2 清洗器的输出目标、毕鑫 `build_laws.py` 的输入契约

- [ ] **Step 1: 写 schema 初稿**（字段见下方草案，PR 内 @毕鑫 认可或修改）

```json
{
  "law_id": "law0001",
  "名称": "中华人民共和国刑法",
  "效力级别": "法律",
  "发布机关": "全国人民代表大会",
  "发布日期": "1997-03-14",
  "施行日期": "1997-10-01",
  "修订信息": "2023-12-29 第十二次修正",
  "章节": [{"level": 1, "编号": "第一编", "标题": "总则"}],
  "条文": [
    {
      "条号": "第二百二十四条",
      "条号数字": 224,
      "章节路径": ["第一编", "第五章"],
      "text": "以非法占有为目的，在签订、履行合同过程中……",
      "款": [{"款号": 1, "text": "……"}]
    }
  ],
  "来源": {"url": "…", "许可证": "CC0-1.0", "抓取日期": "2026-09-23"}
}
```

- [ ] **Step 2: 写失败测试**（合法样例通过 / 缺字段拒绝 / 条号数字与中文条号一致性 / 来源许可证必填）
- [ ] **Step 3: 实现 pydantic 校验器**（`data/laws/law_item.py`，复用 pydantic v2）
- [ ] **Step 4: pytest + ruff 全绿 → Commit**

### Task 2: 下载器（源定稿后细化为 v2 计划）

- [ ] `data/laws/fetch_laws.py`：按源格式批量拉取 raw 存档（断点续传、失败清单、限速礼貌抓取）
- [ ] 产物：`data/laws/raw/`（只进不改）+ 下载日志
- [ ] 验收：412 部 + 278 指导案例全量覆盖清单核对表

### Task 3: 清洗器 + 抽验

- [ ] `data/laws/clean_laws.py`：raw → `LawItem` 条文级 JSON（幂等：同输入同输出，可重跑）
- [ ] 用例：条款嵌套解析 / 修正案文本合并 / 指导案例脱敏检查（当事人姓名→××）
- [ ] 抽验 ≥10%（≥42 部）：对照官方文本逐条抽核，记录随 PR
- [ ] 全量跑批 + 重建验证（删产物重跑，diff 为空）

---

## 待补全说明（非占位符）

Task 2/3 的脚本细节依赖 Task 0 确认的源格式（Markdown/HTML/JSON 决定解析器写法）——源锁死后
本计划升 v2 补全实现步骤。这符合仓库「待拍板项先请示」纪律：源选择是毕鑫侧下游输入，不擅自定。
