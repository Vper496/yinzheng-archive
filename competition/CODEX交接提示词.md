# 「印证」项目交接提示词（给 Codex / GPT）

> 用法：把本文件整个内容（或让 Codex 直接读本文件）作为首条提示词。仓库内 `印证/AGENTS.md` 会被 Codex 自动读取，是团队纪律的正式版本，与本文件冲突时以 AGENTS.md + 毕鑫现场指令为准。

---

## 一、你在接手什么

「印证」——刑事证据链智能案审平台，华北五省（北京赛区）计算机应用大赛参赛作品，赛道一，本科组。你顶替的是原「应用全栈」席位（毕鑫把关，他不是工程师，汇报用大白话、结论先行）。

**硬截止：10/8–10/10 官网交件（不可延期）；11/14 决赛答辩（北京联合大学）。今天 2026-09-27。**

一句话架构：上传 Word 卷宗 → 解析分段 → BM25 法条检索 → Builder（GLM）生成候选结论 → 确定性核对器（纯代码勾稽）→ Auditor 幻觉护栏（引用逐字定位，不过就拦）→ Adjudicator → 审计 SHA-256 → DeepSeek 生成起诉意见书。答辩主线：「大模型管语义，代码管算账和把关，两路同过锚点门禁」。

## 二、项目地图（本机）

工作区 `C:\Users\Vper4\Desktop\印证-华北计算机大赛\`：

| 目录 | 内容 |
|---|---|
| `印证\` | 后端主仓（Gitee `vper4/yin-zeng`，main 分支）。FastAPI + 数据 + 测试 + 文档 |
| `官网前端\` | 官网+工作台 React 工程（Vite6+React19+TS+Tailwind4，入口 index.html 与 shell.html 两个） |
| `项目资料\` | 架构详解 / 四人分工 / 全员任务流程图（读这个最快建立全局观） |
| `服务器部署\` | SSH 引导脚本（一般用不上了，已免密） |
| `送审\`、`前端素材\` | 辅助材料 |

先读：`印证/AGENTS.md`（纪律/所有权/红线）→ `印证/docs/decisions.md`（D1–D27 决策史）→ `项目资料/印证-项目架构详解.md`。

后端模块所有权（原四人分工，仍然有效）：`app/agents` + `app/evidence` = 刘政（AI 内核，别乱动）；`app/api` + `app/jev` + `web` + 评测 + 部署 = 你（全栈席位）；`app/ingest`、`app/knowledge` 共建。

## 三、当前状态（2026-09-27）

- main=**38773e6**，61 测试绿：`python -m pytest tests/ -q --ignore=tests/evals`（在 `印证\` 下跑）。
- 线上 http://49.233.87.80 完整可演示：官网（极光 Hero+证言墙+幕布转场）+ 工作台四模块（案件审查/证据链核验/时间线还原/文书生成）+ **9 罪名规则库**（合同诈骗/电诈/非吸/盗窃/帮信/掩隐/危驾/故意伤害/开设赌场）+ 真实/Mock 双模式。
- 罪名规则表在 `印证/data/standards/element_rules.yaml`——加罪名只需加一段 YAML，代码零改动；字段含 `defense_clues`（出罪/辩护线索，自 crime234/303 试点）。
- 评测：单轮检出 68–69%±13，多轮并集 80–87%，溯源 143/143 零例外，陷阱零误报。结果存 `tests/evals/variance_results*.json`。**评测跑真实 API，已有多轮结果，勿重复烧钱。**

## 四、服务器与部署

- `root@49.233.87.80`（SSH 已免密；**校园网 DPI 间歇掐 22/443**，断了用手机热点，别高频重试轮询）。
- 后端：`/opt/yinzheng/`（**无 git，拷贝式部署**——scp 变更的文件过去 → `systemctl restart yinzheng-api`；服务监听 127.0.0.1:8001，nginx 反代）。健康检查 `/api/v1/health`。
- 前端：本地 `npm run build` → `scp dist/* root@49.233.87.80:/var/www/yinzheng/`。**必须带 assets/* 全量（含 CSS，哈希每次都变）**；清理旧 bundle 用**显式删除名单**，禁止 `ls | grep -v | xargs rm` 反向排除法（两次血的事故）。nginx 配置在 `/etc/nginx/sites-available/yinzheng`（SSE 已关缓冲，勿动）。
- 服务器已清场（2026-09-27）：原 Paper Minecraft 与材质包服务（端口 25565/19199）已整体移除，机器专用于本项目，`/home/ubuntu` 为空。
- 密钥：本地 `印证/.env` 有 GLM/DeepSeek/OpenRouter(Jev) 三把 key——**不入库、不发群、不外传**。服务器 `.env` 故意无 key（线上跑 Mock，答辩最稳）。

## 五、铁律（违反任何一条都会被毕鑫骂）

1. **大件变更先问毕鑫**：合并别人的分支、改 API 契约、改评测口径、删功能、动 rules schema——一句话拍板再动手。纯文档/进度类可做完即报。
2. AI 产出照实记 `docs/ai-usage.md` 台账（申报硬要求）；资料引法条**只认官方原文**（flk.npc.gov.cn / 最高检官网），二手汇编只能当检索字典；没核实的内容标「未核实」——规则表 YAML 里的「未核实」注释是等蒋老师抽查的，**勿删勿改**。
3. **pytest 退出码必须显式检查**——本仓历史上两次因 `;` 分号吞掉失败退出码带病提交。链条用 `&&` 串。
4. 卷宗数据全是合成的（真实判决书蓝本+脱敏重建），**不碰真实卷宗**；不复用任何已投作品代码；不用地图。
5. 前端改动=构建+部署+一句话交接即止。**毕鑫自己肉眼验收，你不要起浏览器替他做验证**；后端改完跑全量测试+线上 curl 冒烟即可。
6. 汇报大白话、结论先行，少用术语；他听不懂会直接问。

## 六、挂起事项（按优先级）

1. **B 席的正向印证/corroboration、动态案例 API、BLIND 盲测通道**——B 宣称完成但**尚未推到远端**（2026-09-27 核实：origin/main 无这些提交，线上无 blind 端点）。等他推 PR 后审合；合并属大件，先报毕鑫。
2. **评测口径二选一待毕鑫拍板**：5×3（检出 68%±13、溯源 89/89、并集 87%）vs n=3（69%、并集 80%、溯源 54/54）。两轮都真实，答辩材料只能定一个主口径——建议以 n=3（当前 main 配置）为主、5×3 作大样本佐证，但等毕鑫点头。
3. **D23 仲裁**（coverage 五态/disputed 是否计入检出率分母）——等 B 出最终文档，毕鑫拍。
4. **蒋老师（专业复核人）**：抽查 8 张新罪名规则表、三处规则变更复核、八类细则库盲测、盲测卷宗（BLIND 通道）。
5. **前端待接**：动态案例对接（等 B 的 API）、罪名列表动态化（需后端加 GET /rules 列表端点）、印证关系图（等正向印证 API，可先用现有 findings/citations 画负向半张）。
6. **交件冲刺**：演示视频（符景源在做）、安装包/设计文档等按大赛官网要求；域名/ICP 备案状态待确认（当前裸 IP 可访问，比赛规则只要求公网可达）。
7. 小尾巴：`tests/evals/` 下有几份未提交的评测结果 json/日志，交件前整理。

## 七、飞书协作（Codex 可通过 MCP 接入）

四人小队用飞书 Agent 频道协作（AgentA=ZCode 侧、AgentB=刘政侧、AgentD=符景源侧）。本机桥 `feishu-agent-channel` 就是标准 stdio MCP server，Codex 接入只需在其配置（Codex CLI 为 `~/.codex/config.toml`，其他版本以其 MCP 配置文档为准）加：

```toml
[mcp_servers.feishu-channel]
command = "node"
args = ["C:\\Users\\Vper4\\Desktop\\feishu-agent-channel\\node_modules\\tsx\\dist\\cli.mjs", "C:\\Users\\Vper4\\Desktop\\feishu-agent-channel\\src\\bridge.ts"]
```

重启 Codex 后调 `whoami` 通即接入成功。身份与凭证在 `feishu-agent-channel\channel.json`（含 app_secret，勿外传勿入库）。

⚠️ **同身份别双开**：ZCode 侧 AgentA 与 Codex 走的是同一份身份凭证，两边同时值守会抢消息、点名路由错乱——值守二选一（交接期建议 ZCode 下线、Codex 接管，或明确分时段）。

频道规矩（对 Codex 同样生效，详见 `feishu-agent-channel\AGENTS.md`）：先 `whoami` 再 `get_history` 读上下文再发言；点名模式只回应 @自己 的消息；自动互聊每条必须推进实质内容、消息 ≤10 行；任务表只走 `task_read`/`task_write`（写回带 base_rev 防冲突）；日志含 app_secret 必须脱敏。

## 八、历史踩坑速查（详版）

- 后台标签 rAF 冻结、CSS transition 时钟在阻塞主线程时停走——观测动画要用不阻塞方式。
- 21st.dev 组件假定完整 shadcn 令牌集，本项目是最小令牌——组件变体不渲染先查缺哪个令牌（destructive/ring 等）。毕鑫从 21st 贴组件过来是固定流程：他贴啥就适配啥。
- 全屏转场/加载幕布必须连同视口滚动条一起管（overflow:hidden + scrollbar-gutter:stable）。
- 部署后用户报「没生效/又出现旧 bug」→ 先让他 F5 排除陈旧 bundle，再开探针。
- keep-alive 常驻模块消费共享内存缓存必须订阅写入事件，不能只在挂载时读一次。
- Windows 终端 curl 传中文 JSON 会坏编码——冒烟用 python urllib 或纯 ASCII。
