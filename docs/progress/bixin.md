# 毕鑫 · progress（三件套）

> ZCode 每次开工读此文件续上下文，收工更新。最近在上，旧的往下沉。

## task_plan（当前）

- [ ] Material 契约定稿（我出初稿——案例生成端与解析端共用，`docs/contracts/data-contracts.md` §1）
- [ ] 规则表 schema 定稿 + 首批 3 罪名 YAML（crime224/crime266/crime176，送蒋南飞老师审定后再扩 102）
- [ ] 法规 RAG：chromadb + BGE，条文级切分，**检索日志落盘**（SearchLog，D8 红线：基础设施生成）
- [ ] 卷宗解析 ingest（docx 先行）：python-docx → Material；生成端格式与解析端一口价
- [ ] 案例 A 最小版 + 缺陷注入表 + ground truth（B/C 随后）
- [ ] 评测脚本 v1 + Jev vs LLM 判断一致率实测（与刘政合，D6 定档依据）
- [ ] **红队出题（D12，与刘政合）**：对抗用例设计 → 交蒋宇翔工程化
- [ ] **结对带蒋宇翔（D12）**：tests/docker 的 PR 我审 + 日常答疑（测试与部署线）

## progress（日志）

- 2026-09-22 工作区骨架与契约草案建立（AgentA 代建，Material/rules-schema 初稿待毕鑫复核定稿）。

## findings（踩坑/口径）

- 案例自产自销：合成案例的 docx 由我造、解析器吃我的格式——格式改动必须两端同步，Material 契约就是唯一口径。
- 评测纪律：数字只能出自可复现脚本，未实跑不进任何交付物。
