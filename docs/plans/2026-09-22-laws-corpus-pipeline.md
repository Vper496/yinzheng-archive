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

### Task 0: 语料源确认（spike，✅ 已完成 2026-09-22）

**Files:**
- Modify: `docs/progress/jiangyuxiang.md`（findings 登记确认结果）

**Interfaces:**
- Produces: 唯一确定的源清单（URL/许可证/部数覆盖/原始格式样例）——Task 1-3 的输入

- [x] **结论（实证）**：源 = **github.com/lttxzmj/chinese-law-corpus**，CC0 1.0（LICENSE 正文明示，
      并注明法定文本依《著作权法》第五条不适用著作权），固定 commit **`ce5e48b`**（2026-09-09）
- [x] 覆盖核验：`laws/index.json` 恰好 **412** 条目（300 法律 + 112 司法解释，26,000+ 条文）；
      `guiding-cases/` **278** 件指导案例；`gazette-cases/` 445 件公报案例（白送的加分数据）；全量仅 8.5MB
- [x] 格式核验：laws/\*.json 已是条文级结构化——`{id, title, issuingAuthority, promulgationDate,
      effectiveDate, status, articleCount, articles:[{id:"civil-code-0577", number:"第五百七十七条", text}]}`
- [x] 可达性双保险：jsDelivr CDN 免鉴权 API（`cdn.jsdelivr.net/gh/lttxzmj/chinese-law-corpus@ce5e48b/...`）
      在 GitHub 断连时仍可取数；另有配套 MCP 服务（chinese-law-mcp，仅记录不引入）
- [x] 频道流程：已发两则消息（要源 → 报源请毕鑫确认下游格式与切分粒度），**等毕鑫一句确认即锁死**
      （本计划的"待补全"据此解除，见 Task 1/2 更新）

### Task 1: 格式校验器（零转换原则）

**Files:**
- Create: `data/laws/validate_laws.py`（校验器：确认语料结构完整，**不做任何字段转换**）
- Test: `tests/test_laws_validate.py`

**Interfaces:**
- Produces: 校验脚本——`build_laws.py`（毕鑫）直接消费 `data/laws/raw/` 原始 JSON；
  **若毕鑫确认要改字段名**，本任务升级为映射器（corpus 格式 → 他的 schema），其余不变

- [ ] **Step 1: 写失败测试**（合法 law 文件通过 / 缺 articles 拒绝 / 条文 id 与 number 空值拒绝 /
       index 计数与实际文件数一致）
- [ ] **Step 2: 实现校验器**：遍历 laws/*.json，校验 8 个元数据字段 + articles 每条 {id, number, text}
       非空、id 全局唯一；输出覆盖报告（部数/条数/异常清单）
- [ ] **Step 3: pytest + ruff 全绿 → Commit**

### Task 2: 语料存档（固定 SHA，可复现）

**Files:**
- Create: `data/laws/raw/chinese-law-corpus-ce5e48b/`（全量快照，含原 LICENSE/README——出处证据）
- Create: `data/laws/raw/PROVENANCE.md`（来源/许可证/SHA/抓取日期/方法一行式）
- Create: `data/laws/verify_corpus.py`（快照核验脚本：SHA-256 清单 + 覆盖计数）

- [ ] **Step 1: 下载固定快照**

```bash
curl -L -o clc-ce5e48b.tar.gz https://codeload.github.com/lttxzmj/chinese-law-corpus/tar.gz/ce5e48b4be0cccae3445dfeb9f0d2a94588208fe
```

（GitHub 再断时的备路：jsDelivr CDN 逐文件取 `@ce5e48b`，或 `git clone --depth 1` 后 checkout 该 SHA）

- [ ] **Step 2: 解压入 `data/laws/raw/chinese-law-corpus-ce5e48b/`，写 PROVENANCE.md**

```markdown
# 语料来源档案
- 仓库: https://github.com/lttxzmj/chinese-law-corpus
- 锁定: ce5e48b4be0cccae3445dfeb9f0d2a94588208fe (2026-09-09)
- 许可证: CC0 1.0（法定文本依著作权法第五条不受保护；整理与结构化部分 CC0）
- 覆盖: laws/ 412 部（300 法律+112 司法解释，26,000+ 条）+ guiding-cases/ 278 + gazette-cases/ 445
- 抓取: 2026-09-22，蒋宇翔侧 AgentC，codeload tarball，SHA-256 清单见 sha256sums.txt
```

- [ ] **Step 3: 核验**：`verify_corpus.py` 输出 412/278/445 三计数 + index 对账 + sha256sums.txt → Commit

### Task 3: 抽验 ≥10%

- [ ] 抽 ≥42 部（覆盖刑法/民法典/刑诉法/公安程序规定/电子数据规定等演示必用法优先），
      对照国家法律法规数据库逐条抽核，记录：`docs/materials/语料抽验记录.md`
- [ ] 指导案例抽 20 件检查当事人信息处理是否与官方发布口径一致（官方已公开的不二次处理）
- [ ] 抽验记录 + 覆盖报告随 PR 提交，@毕鑫 验收后关闭语料线

---

## 附注

- 原"待补全说明"解除：源已实证锁定（Task 0），Task 1-3 已按真实格式细化。
- 唯一开放项：毕鑫对下游字段口径的确认（群里已问）——若他要改字段名，仅 Task 1 从校验器变映射器，其余任务不动。
