# AGENTS.md — 本仓库所有 ZCode / AI 助手的统一纪律

> 本文件会被每名队员的 ZCode 自动读取并遵守。**任何 AI 在本仓库干活前先读完本文件。**
> 团队：刘政（队长/统筹）、毕鑫、符景源、蒋宇翔。张天尧不参与本项目。每人配置 ZCode+GLM。

## 一、所有权表（地盘）

| 目录 | Owner | 内容 |
|---|---|---|
| `app/agents` `app/evidence` | 刘政 | **AI 内核**：三角色流水线、溯源定位引擎；契约仲裁、红队出题主责、答辩演示脚本 |
| `app/api` `web/` `app/jev` `app/knowledge` `app/ingest` `app/rules` `data/` | 毕鑫 | **应用全栈**：前端（含视图）+ API/SSE 后端 + Jev 判断门 + 知识数据层（RAG/规则/案例/解析）+ 评测 |
| `docs/research/` `docs/materials/video/` | 符景源 | **资料与内容线 + 视频**：罪名资料卡、案例素材研究；AI 批量初稿执行（扩表/案例构造/web 视图减压阀）；**演示视频制作（D16）** |
| `tests/` `docker/` `docs/materials/` `data/laws/raw/` | 蒋宇翔 | **质量交付线**：测试、红队工程化、部署、五件套材料跟踪与终检；**法规语料整理、答辩数据核实**、uptime 配置 |
| `docs/contracts/` | 刘政仲裁 | 契约变更必须 PR + 刘政批准 |

规则：**只改自己地盘**。跨界改动先开 issue 征得对方 owner 同意。`docs/contracts/` 任何改动走 PR + 刘政批准。

## 二、通用纪律

1. **分支**：每任务一分支 `feat/<模块>-<内容>` 或 `fix/<模块>-<内容>`，经 PR 合入 main，CI 全绿才可合。
2. **verification-before-completion**：任务宣称完成前必须实跑测试/脚本自证，把输出贴进 PR 描述。没有运行证据 = 没完成。
3. **planning 三件套**：开工先读 `docs/progress/<你的名字>.md` 续上下文；收工更新它（task_plan / progress / findings 三节）。
4. **AI 台账**：每次 PR 在 `docs/ai-usage.md` 自己那节登记一行。格式见该文件。大赛硬性申报，漏记 P3 补不回来。
5. **第三方库**：PR 必须声明库名 / 许可证 / 引入理由；优先 MIT/Apache 系；同步登记到 `docs/decisions.md`。
6. **评测纪律**：任何性能/质量数字只能出自 `tests/evals/` 下的可复现脚本，未实跑的数字不得出现在任何文件、文档、聊天里。
7. **判断类功能**：新增"判断/分类/评分"环节前先查 `docs/contracts/jev-interface.md`——判断类调用默认走 Jev 门，LLM 是降级路径，不是反过来。
8. **审查规则（D14）**：毕鑫 ↔ 刘政互审对方代码 PR（毕鑫审 agents/evidence；刘政审 api/web/jev/knowledge/ingest/rules）；符景源的资料卡与语料 PR 由毕鑫审（内容定稿）；蒋宇翔的 tests/docker PR 由毕鑫审。审查不只看代码——契约纪律、台账登记、测试运行证据三样都要查。fjy/jyx 的 AI 批量产出必须在 PR 注明"AI 生成 + 人工核对比例"。

## 三、代码风格

- Python 3.12：全量 type hints；pytest；ruff（lint+format，行宽 100）。
- 前端：Vue3 CDN + ECharts，**无构建链**（不引入 npm/webpack/vite）；ES Modules 组织。
- 注释只写"为什么"（约束、口径、坑），不写"这行在干什么"。
- 命名：模块内英文小写蛇形；对外暴露的业务概念用中文注释锚定口径（缺口/冲突/瑕疵 三类结论的措辞以 `docs/contracts/data-contracts.md` 为准，不得自创同义词）。

## 四、红线（违反即返工）

1. **禁止复用挑战杯/其他大赛已投作品的任何代码**（圈层卫士、公安资金数据分析、睿抗物证初筛）——一稿多投红线，本作品全新实现。AI 生成时也不得引用那些项目的仓库。
2. **禁止真实卷宗/涉密数据**：案例基于公开裁判文书真实案件改编，卷宗材料为依据证据标准指引重建的合成材料；统一脱敏（人名化名/证件号银行卡手机号删除/地名虚化到市/单位化名）；标注「真实案例改编·材料重建·已脱敏」并列明来源案号；未公开内部卷宗一律不用（D17）。
3. **不用地图组件**（涉疆域地图审图号红线）：关系/资金可视化一律用 ECharts 关系图。
4. **密钥不入库**：API key 全部走 `.env`（已在 .gitignore），代码里只读环境变量。
5. **模型输出不得自报页码/位置**：位置只能由 `app/evidence` 定位引擎产生（claim/verified 两态，见数据契约）。
