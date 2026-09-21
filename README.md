# 印证 — 刑事证据链智能案审与文书生成平台

2026 华北五省大学生计算机应用大赛 · 赛道一（大模型与智能体应用）· 北京赛区本科组 · 京兆追风队

输入电子卷宗（docx/pdf），输出三类结论——**要件证据缺口 / 材料间事实冲突 / 取证程序瑕疵**——每条结论句级溯源到卷宗原文与法条，一键生成《起诉意见书》初稿。三条红线：不自动定案、不测谎、演示数据全合成。

## 快速导航

| 想干什么 | 去哪 |
|---|---|
| 用 ZCode 开发前必读 | [`AGENTS.md`](AGENTS.md)（所有权表/纪律/红线，自动加载） |
| 查接口/数据结构 | [`docs/contracts/`](docs/contracts/README.md)（契约区，变更须 PR 仲裁） |
| 看拍板过的决策 | [`docs/decisions.md`](docs/decisions.md)（ADR） |
| 续接我的任务 | `docs/progress/<你的名字>.md`（三件套） |
| 登记 AI 用量 | [`docs/ai-usage.md`](docs/ai-usage.md)（大赛硬性申报） |
| 了解模块规范 | 各目录 README（app/* web data tests docker） |

## 团队与地盘

刘政（智能体层+溯源+API+契约仲裁）· 毕鑫（知识数据层+解析）· 符景源（交互层）· 蒋宇翔（质量线+部署交付）

## 技术栈

Python 3.12 · FastAPI · SQLite · chromadb + BGE · LangGraph · Vue3 CDN + ECharts（无构建链）· Docker
模型：GLM-5.3-Flash（Builder）/ DeepSeek-4.1-Flash（Auditor，异厂交叉）/ 旗舰档（裁决与文书）/ Jev（高频判断插槽，LLM 为降级路径）

## 关键日期

10/8–10/10 官网交件（五件套）· 10/13–10/21 初评 · 11/14 决赛答辩（北京联合大学小营校区）

> 全景架构与设计理由见工作区 `项目资料/印证-项目架构详解.md`；协作玩法见 `项目资料/四人分工与协作规范.md`。
