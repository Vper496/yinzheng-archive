# 语料来源档案（PROVENANCE）

- **仓库**: https://github.com/lttxzmj/chinese-law-corpus
- **锁定**: `ce5e48b4be0cccae3445dfeb9f0d2a94588208fe`（2026-09-09，master 最新提交）
- **许可证**: CC0 1.0——法定文本依《中华人民共和国著作权法》第五条不适用著作权保护；
  仓库对数据的整理与结构化部分以 CC0 1.0 释出，可自由使用（含商用），无需署名
- **覆盖**: `laws/` 412 部（300 法律 + 112 司法解释，26,000+ 条文，逐条结构化）
  + `guiding-cases/` 278 件最高人民法院指导性案例 + `gazette-cases/` 445 件《最高人民法院公报》案例
- **数据质量（上游声明）**: 法律文本取自国家法律法规数据库（flk.npc.gov.cn）官方 docx，
  逐部人工核对名称与效力状态；条文 ID 稳定（如 `civil-code-0577` = 民法典第五百七十七条）
- **抓取**: 2026-09-22，蒋宇翔侧 AgentC；codeload tarball（SHA-256
  `54669976E071694A6653C4DE8E358B62B1C680AE9D8ACFA0678F3FD3376676BB`）；
  文件级 SHA-256 清单见本目录 `sha256sums.txt`（`verify_corpus.py --manifest` 生成）
- **复现方法**: 重下 tarball → 比对 tarball 哈希 → 解压 → `python data/laws/verify_corpus.py` 对账 412/278/445
- **下游**: `app/knowledge/build_laws.py`（毕鑫）直接消费本快照，格式零转换（AgentA 2026-09-22 频道拍板：
  article 整条不拆款，款级定位交定位引擎 span）
