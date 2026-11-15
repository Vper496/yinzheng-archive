# 印证 · 刑事证据链智能案审与文书生成平台

京兆追风队参加 2026 年华北五省大学生计算机应用大赛的社团结项档案。比赛交付版以 `b440d81` 为基线。本仓库可以用来启动完整的本地演示、继续开发，或在新服务器上搭建单独的比赛演示站。

印证接收卷宗，整理要件证据缺口、材料间事实冲突和取证程序瑕疵，支持查看引用原文、证据关联、时间线和来源素材草稿。案审候选、覆盖状态和文书草稿需要人工复核。复用时请用仓库内的合成样例。

## 克隆与接手

社团成员用这个私库和 Release 附件就能从空库启动、修改和部署印证。合成卷宗、规则和比赛前端都随源码提供，扫描件 OCR 权重可从 Release 下载。原服务器的运行记录与访客上传文件由所有者单独保管，仅在恢复旧站历史时使用。

先确认 GitHub 账号已有私库读取权限。在终端运行：

```sh
gh auth login
gh repo clone Vper496/yinzheng-archive
cd yinzheng-archive
```

- **本地先跑一遍。** 按[本地运行指南](docs/deploy/local.md)启动 Python 后端和 React 工作台。Mock 演示无需 API Key，先选案例 A，运行案审并打开一条引用。
- **继续优化。** 把下方提示词交给 AI，再给它一个具体任务。先用合成卷宗重现问题，记录输入、期望结果和实际检查。
- **再部署参赛。** 按[新服务器部署指南](docs/deploy/server.md)准备 Python 3.12、Nginx、独立配置和 OCR 权重。在本地演示通过后，再按需要开真实模型和外网。
- **复用答辩和宣传素材。** 看[比赛档案索引](competition/README.md)和 [GitHub Release 附件](https://github.com/Vper496/yinzheng-archive/releases/tag/club-archive-2026)。大文件按需下载，附带 SHA-256 清单。比赛旧规则、AI 使用估算和答辩说法沿用当年口径，下一届提交前要重新核对。

## 给 AI 的起步提示词

> 接手这个私有仓库。先读根 README、AGENTS.md 和 docs/deploy/local.md。部署任务再读 docs/deploy/server.md。我的目标是【写明要优化的功能或新服务器环境】。先说明你找到的实际入口和准备验证的流程，用合成案例 A 跑通 Mock 演示。优化时沿用现有 API、证据定位与会话隔离约定，验证改动涉及的真实界面和接口。部署时生成本机的新配置，密钥留在环境或私有配置文件中，先以单进程验证 API、工作台、上传和事件流，再验证真实模型。交付时报告实际运行的命令、结果以及仍待验收的项目。

## 从哪里查代码

| 要找的东西 | 入口 |
| --- | --- |
| 请求、运行和上传会话 | [app/api/](app/api/) · [接口约定](docs/contracts/api-contract.md) |
| 案审流程、覆盖审核和引用定位 | [app/orchestrator.py](app/orchestrator.py) · [app/agents/](app/agents/) · [app/evidence/](app/evidence/) |
| 解析、扫描件 OCR、模型路由 | [app/ingest/](app/ingest/) · [app/config.py](app/config.py) · [app/jev/](app/jev/) |
| 正式官网和工作台 | [web/official-site/](web/official-site/) · 主页 `/`，工作台 `/shell.html` |
| 早期静态工作台 | [web/index.html](web/index.html) · Python 后端默认根页 |
| 样例、规则、回归用例 | [data/](data/) · [tests/](tests/) |
| 决定、AI 使用记录、比赛版本证据 | [docs/decisions.md](docs/decisions.md) · [docs/ai-usage.md](docs/ai-usage.md) · [docs/releases/](docs/releases/) · [归档核验](docs/deploy/archive-verification.md) |

新工作从 `main` 建分支。历史团队任务、终止日期及原服务器地址供追溯。源码原有提交历史保留在 Git 中，本机原有分支和工作树提交可从 Release 下载 `source-all-original-refs.bundle`。Gitee 关档时的 27 条分支另存 `source-gitee-branches.bundle`，含最终演示方案与答辩地点更正。新部署使用空运行库和新密钥。
