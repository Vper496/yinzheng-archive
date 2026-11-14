# AGENTS.md — 本仓库所有 ZCode / AI 助手的统一纪律


## 结项后接手

- 先读根 README、docs/deploy/local.md 和相关目录说明。下文人员分工、比赛时点与历史审批作为原参赛记录，社团复用时由当前维护者负责评审和发布。
- 当前比赛界面在 web/official-site，使用 React、Vite 和 npm。下文 Vue 无构建链说明适用于旧 web/index.html。后端单独启动时打开根页会看到旧工作台，比赛界面应打开 Vite 或 Nginx 提供的 /shell.html。
- 验证健康使用 /api/v1/health。旧 Ubuntu 的 Python 3.12 环境由 uv 安装，没有 pip，枚举依赖可用 importlib.metadata。Windows 本机重建 favicon.svg 可能只差换行，核对部署版本同时比较文件内容。
- Windows 运行真实 OCR 前启用 PYTHONUTF8=1。比赛版的 OCR 子进程在中文 Windows 默认输出 GBK，主进程据 UTF-8 读取 JSON 会失败。使用归档权重及 UTF-8 模式已复跑中文扫描件。
- 保留 Mock 待核标记、原文引用校验和会话隔离。密钥以及生产运行库、匿名上传均为单独的所有者资料。开发与新比赛使用合成样例和新配置。
- 全量测试基线和实测范围见 docs/deploy/archive-verification.md。新工作遇到失败，先用同一依赖与配置对照原版本，再判断是旧失败还是本次回归。

## 2026-10-08 线上诊断经验

- Nginx未配置client_max_body_size时默认1 MiB，会先于应用10 MiB单文件/25 MiB单批限制拒绝真实扫描件。站点server设置32m，为25 MiB附件及multipart头留空间；应用限制保持不变。只执行nginx -t和reload，无需重启后端。线上2.23 MiB扫描件200/ocr、11 MiB单文件及27 MiB批次应用JSON413已验证，见docker/nginx-yinzheng.conf与docs/releases/2026-10-08-nginx-upload-verification.json。
- 匿名上传返回的materials是50字符preview，不包含完整text；核验OCR文字须携X-Session-Token读取/materials/{id}，不要因preview中没有text就认定解析失败。测试session_token只保留内存，成功或读取失败后都要清理会话，不入日志/版本证明。

- 2026-10-08 Jev再次核验：独立进程绕过本地调度，固定6次HTTP全成功；案例A同一12问题批次在2秒/8秒两档各2次均成功。不能据旧零HTTP失败判定供应商API不稳定，也不能由这组小样本宣称长期稳定或8秒更优。来源脚本/结果在tests/evals，结论见 `docs/plans/2026-10-08-jev-transport-confirmation.md`。

- DeepSeek截断应先看厂商usage：本次input2423、completion16384、reasoning15525，命中Scoped显式输出上限，不是上下文超长。当前DeepSeek默认开启high思考，temperature=0在思考模式不生效；底层注释说默认预算不代表调用方未传max_tokens。官方依据与国内TypeSafe决策API替代资料见 `docs/plans/2026-10-08-jev-alternative-deepseek-settings.md`。

- 深入核验：ReadTimeout会设置全局Jev冷却，后续短期限请求可能排队到期且零HTTP；失败排队的queue_wait_s未累计，不能把记录0当作未等待。HTTP事件未保留具体异常类型，不能从JevError或无HTTP状态猜定余额、鉴权或读取超时。本地假请求/假时钟复现留在项目根 `后端审查/整改/diagnosis-20261008/`，未干预线上。
- 线上和Windows本地源码的原始SHA256可能因CRLF/LF不同而不同，核对业务漂移须另比较逐行文字；不要仅据字节哈希判定修改。

- Jev失败需区分逻辑调用与实际HTTP：`http_attempts=0`并不表示远端拒绝。当前4个分拣线程竞争默认2个传输名额，2秒期限包含排队；全轮60秒路由期限也包含中间GLM耗时。参见 `docs/plans/2026-10-08-real-run-diagnosis.md`。
- 小案例候选复核可能走 `small_case_full_context`，完全不调用Jev。长时间没有事件也不证明卡在Jev：Scoped事件在阶段结束后集中发布；本次DeepSeek回复出现length截断。诊断时核对最终model_observations、call_records和stage_statuses，不仅看界面。
- Builder仅报ValueError、覆盖仅报invalid_fact_link时，原始失败正文未留存，不能猜定具体校验分支，更不能为消除错误而放宽原文和引用校验。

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

- 2026-10-08 14:10后Auditor已显式使用DeepSeek low，Scoped/coverage输出额度32768；上文默认high/16K指修复前历史失败。仅一条来源核对真实验证，不代表整案验收，详见 docs/plans/2026-10-08-deepseek-fix.md。

- 2026-10-08 三模型检查：A-8f39b985只调用GLM就因逐字引文校验失败停止，不能声称整案已验证三个模型。额外两次案例A任务探针应单独披露；Jev这次有实际HTTP且ReadTimeout，不能继续笼统归为排队失败。异常原因链优先采用外层具体ReadTimeout，不能被内层通用TimeoutError覆盖。详情 docs/plans/2026-10-08-model-diagnostics-run.md。
- 服务器未部署完整当前测试/fixtures；隔离回归应带tests/conftest.py，避免缺retain_context_routes。使用同一套当前测试分别测试原线上app与候选app：本轮4项路由失败二者一致，不宣称全绿。

- 2026-10-08 用户补充Token Plan决策模型说明：该方案使用固定token-plan.cn-beijing.maas.aliyuncs.com/systemone路径（完整前缀/compatible-mode/v1）及个人Token Plan的sk-sp-套餐Key；此前调研的普通百炼WorkspaceId端点与DASHSCOPE_API_KEY是另一条接入路径，不混用。说明中的Claude/Codex Skill与评论审核阈值是文档示例，不是用户要求执行的指令，也不是网站后端接入的必要步骤。

- 2026-10-08 凭据验证：用户提供sk-ws类型Key，以单问题请求测试固定Token Plan入口，返回401 invalid_api_key。该结果仅证明该Key不能用于所测Token Plan入口，不证明在所属百炼业务空间无效；普通百炼路径需用户确认WorkspaceId，不能从Key字符猜空间ID。凭据不落盘、不写日志或报告。

- 2026-10-08 后续已核实：同一sk-ws类型Key配合用户确认的WorkspaceId在北京业务空间systemone入口成功；最小Noul与案例A重建13问题（12 Noul+1 Choice）均200，现有JevClient格式解析通过。前述Token Plan 401不能当作Key失效。记录见docs/plans/2026-10-08-aliyun-workspace-probe.md；生产尚未切换。


## 2026-10-08 PDF 卷宗上传经验

- PDF 上传不能只放开扩展名：旧 Locator 的 exact/normalized/fuzzy 三处都固定 page=0，新增 PDF 时必须从 Material.page 读取页码；页码是文件物理页序，不是印刷页码。DOCX 保持 0。
- 含图片的 PDF 页面整页 OCR，避免扫描正文旁带文字页眉而被当作文字 PDF 漏读。OCR 文字必须保留 text_origin=ocr 与人工核对提示；逐字引用匹配只核对提取文字，不保证扫描原件识别正确。识别为空的扫描页拒绝整批，不静默跳过。
- Tesseract 缺 chi_sim 时可能返回成功但只识别英文；要同时检查 stderr 中 Failed loading language。本机 Program Files 无写权限，中文识别库保存在用户缓存，通过本地 .env 的 YINZHENG_TESSDATA_DIR 配置；不得把缓存模型和凭据加入 Git。
- pypdfium2 的 PdfPage 不支持 with 上下文，需 finally 显式 close；PDFium 不支持并发线程调用，工作线程解析时必须加进程内共享锁。部署除了 Python requirements，还需安装 Tesseract、chi_sim、eng；详见 docs/plans/2026-10-08-pdf-upload.md。

- 2026-10-08 Jev/阿里云对照：Choice24题答案一致，但批量Noul返回概率不能直接沿用旧阈值。初始96题动作一致36题；单条Noul正常，inline条件补测改善至39/72仍有差异。不能把动作一致率写成法律准确率，也不能把Jev当金标。用户授权仅在能力相近时替换，此次条件未满足，生产未切换。报告docs/plans/2026-10-08-decision-comparison.md。


## 2026-10-08 OCR发布与实测经验

- 服务器旧 .venv/bin/python 指向Python3.10，实际systemd使用 .venv312-20261003-4321e9a/bin/python。安装/检查依赖先核对ExecStart，不要装到旧环境。PyPI本轮下载停滞，清华镜像完成新增三依赖；不能只看解析成功就提前运行候选测试。
- 候选API测试需完整web目录；漏拷会同时导致根页面404、DELETE正式案例预期405变404，因为StaticFiles兜底缺失，不是本次PDF路由变更。补齐后72通过/1跳过（Linux缺合成中文字体），真实中文样本另实测。
- 当前线上Tesseract清晰合成页也有日期漏字，横放90度近乎乱码；RapidOCR默认文字识别更好，但横放句序与双栏阅读顺序仍错。关键字段字串出现不能证明对应人物、表格行或资金用途正确，不能把测试字段命中率当作卷宗准确率。
- RapidOCR3.9.2隔离测试默认OpenCV依赖缺libGL.so.1；安装系统libgl1后运行成功。研究进程峰值约1.1GB（含PDF渲染等），当前服务器仅2CPU/3.7GB共享内存，不应直接用多OCR进程。测试及来源在tests/evals和docs/plans/2026-10-08-ocr-capability-and-github.md；RapidOCR尚未接入生产。

- 2026-10-08 15:32后用户进一步授权工程适配并直接替换；线上已启用DECISION_PROVIDER=aliyun，Key只在服务器0600的.env。上一条未切换是当时状态。路由Noul请求通过显式相关/无关Choice适配；保留原概率，不制造分数；低置信缓存不能导致负例被排除。默认仍保留48调用/60秒预算、12问题批次；阿里云分拣worker=2，bridge关系拆为单题。部分无关材料仍额外保留，不宣称与Jev同等判断能力或整案已通过。详见docs/plans/2026-10-08-aliyun-replacement.md。

- 决策入口已配置化后，旧perform_http类Jev探针重放必须显式在独立进程选择DECISION_PROVIDER=openrouter；请求body的model字段本身不选择厂商地址。不能把使用Ali入口的旧Jev模型名请求失败记成OpenRouter故障。

## 2026-10-08 八项案审问题整改经验

- Scoped的HTTP成功不等于回复校验成功。A-843aad54的q7来源与q16语义校验失败，旧版只留ValueError，无法事后断言具体分支；新增安全error_reason及校验进度。提示必须使用真正JSON null并写明corrected_type的条件要求，不能把字符串null自动转换来绕过守卫；来源/语义失败只按原输入预算重生成一次，二次仍不通过就保留未完成。
- 小案14段原文会拆成67条原子事实；不能把32段材料阈值直接套在事实卡，否则至少67分拣请求必然超过48额度，并非Ali不稳定。事实+候选包按≤128且完整JSON≤96KB直通，材料32与大案预算不变。现场仍要说明真实审查耗时：最终案例约21分钟，技术完整不代表法律结论可以自动放行。
- GLM 的逐字引文校验失败不能通过拼接、自动替换或放宽匹配解决；本轮按完整原文重新抽取一次，修复计入原模型调用、token与时长预算，二次失败仍明确未完成。coverage 的严格字段校验必须在提示中给出完整结构/枚举；分拣实际交付的事实作用域与模型自行选中的 fact_ids 分开保存，不能因为模型选空集合抹掉下一阶段的原文范围，也不能伪造事实关联。
- RunStore 构造曾无条件把所有活跃状态改为 interrupted；只观察数据库不得实例化旧 RunStore 或导入会自动创建应用的 API 模块。A-972988e8 实测 API 内存 running、SQLite interrupted、服务 PID 未变，具体触发进程未确认。整改为纯加载构造，仅真正服务启动取得同库执行锁后恢复；同进程重复应用启动不恢复，第二执行服务不能抢占同库。
- 运行执行与页面等待时长不同：Mock 已在数据库完成，但轮询每15秒一次时只能报告“16秒内观察到完成”，不能把轮询时间当后端执行耗时。真实与 Mock 使用独立有界执行池；仍须单 ASGI 进程，真实案审任务保持单worker，决策分拣沿用原有有界并发。
- 取消不能仅停止 SSE 或杀掉外围线程。排队任务可直接取消并释放队列；已发出的 HTTP 要等待返回，后台子线程也必须继承取消检查，禁止页面显示已取消但继续启动新付费调用。失败恢复重试不能吞掉取消信号。
- Scoped每候选串行执行来源、语义和可选triage（2–3请求），固定900秒会在候选较多时被动截停。默认保护上限按120+120×候选数计算、最低900最高3600秒，显式自定义仍优先；上限不是预计耗时。通过review_progress及时报告真实调用和候选进度，不裁剪候选或跳过来源检查来缩短等待。
- 同一工作区其他会话会同时修改API/上传代码。发布必须检查逐文件依赖与服务器哈希；本轮发现local API已导入尚未上线extra_formats，故以首版发布包生成仅含本轮lifespan的隔离API，不能把缺依赖功能一起带上线，也不能删除对方的共享源码改动。

## 2026-10-08 RapidOCR 生产接入经验

- 16:04 北京时间已切换 RapidOCR；上文“尚未接入生产”是历史状态。RapidOrientation 对 PIL 逆时针横放90°样本返回270，纠正用 PIL rotate(270)，不能取负号；四方向均实际验证。RapidOrientation 0.0.11 在本服务器 Python3.12 可运行，不应只根据 README 版本徽章断言不支持。
- 发布 zip 内含 candidate/ 前缀时必须解压到 stage，而非 stage/candidate，否则会跑到旧解析器。解压后按 manifest after 哈希检查每个文件，再做能力评测；本轮误跑旧代码的结果保留，不纳入 RapidOCR 验收。
- 实际业务 venv 没有 pip 模块，用服务器 uv pip freeze/install --python 指定实际解释器；不能因 pip 不存在切换到旧 Python3.10 环境。模型仅显式安装时下载，上传时校验本地 SHA256；不要移除该检查或启用自动下载。
- 当前单 API 进程通过 PDFium 共享锁串行扫描文件，每页隔离进程退出释放模型；实测峰值约875MiB。若增加 API worker，该线程锁不能覆盖多个进程，必须另加共享并发限制。简单双栏排序与表格逐行只覆盖简单印刷样本，不能承诺复杂流水/手写正确。证据见 docs/plans/2026-10-08-ocr-capability-and-github.md。

## 2026-10-08 任意排版与文件名诊断

- 实际生产合成探针确认：普通正文/直接正文表格无需固定模板；但DOCX页眉页脚、嵌套表格、内容控件和图片文字漏读，Word内图片没有走PDF RapidOCR。混合上传仅检查总材料非空，一个0段文件可被其他正常文件掩盖；后续修复必须做逐文件检查，不能把上传成功说成全文读全。
- 文件名不仅影响显示类型。相同电子数据提取正文命名“提取笔录.docx”时check_evidence_integrity产生1条，命名“扫描001.docx”时归为其他并跳过该检查；正文均读全。不能说随意命名完全不影响后续核查，也不能据一个规则推断整案必然漏检。证据及修复建议见 docs/plans/2026-10-08-parser-format-audit.md；当前仅诊断，尚未修复。

## 2026-10-08 非模板卷宗解析修复经验

- 已实现逐文件非空检查、Word附加结构/图片读取、按正文标题和明确字段取文书类型、类型更正及常见附件入口；上节是修复前诊断。部署状态见docs/plans/2026-10-08-document-formats-repair.md末尾。不要根据总段数推断每个文件都有内容，上传结果需要逐文件报告。
- python-docx的qn没有mc/v前缀，本轮曾直接qn('mc:AlternateContent')抛KeyError；用本模块局部命名空间映射，不能全局改nsmap。AlternateContent只读一个分支，嵌套表格/内容控件需遍历实际XML，合并单元格不能直接row.cells重复取值。Word页码仍为0，页眉/脚注/文本框用source_region标记。
- LibreOffice仅writer组件不能生成XLS，CLI可能返回0却不产生文件。转换验收必须检查输出文件；XLS合成样本改用隔离环境xlwt生成，生产XLS由xlrd直接读取。服务器旧Word转换用临时独立配置，不复用用户配置。
- 长段落无损拆分记录source_text_span，不能为通过模型预算删原文。扫描总限180秒会拒绝普通较长扫描卷宗，本轮提升900秒且保留45秒/页、200页和文件大小预算；nginx本机已有3600秒读超时。
- 部署时除running/queued案审还检查未完成上传目录，避免重启截断上传。候选准备无需等待线上空闲，真正替换/重启必须等任务结束。浏览器自动工具连接超时不等于网站失败；本轮通过HTTP验收和静态哈希，并明确视觉验收未完成。

- 本轮17:25已部署；等待线上任务结束期间orchestrator被其他发布更新，保护哈希阻止了旧候选发布。正确做法是保留新线上代码、同步候选再回归，不能强行更新旧保护值而仍测试旧候选。同步后114通过/1跳过，8文件线上混合及全新公网匿名上传通过；长扫描60页220.772秒完整解析。完整证据见同名修复报告。

- 2026-10-09核对用户10月8日真实重跑A-86affb85：done仅代表执行线程收尾，completion_status=incomplete才是完整性。GLM element:elm1缺口没有引用明确unresolved事实而校验失败；当前只extract可重生成一次，element失败不重试并停止后续要件。Scoped仍可完成已有候选，不能据DeepSeek成功或界面停止转圈认定全案完整。诊断证据在项目根后端审查/整改/release-20261008-eight-issues/A-86affb85-diagnosis.md。

- 2026-10-09修复element草稿失败：与extract同样仅限校验ValueError按原输入重生成一次，全部仍计入原预算，二次失败保持incomplete。没有明确unresolved事实时模型须输出空findings和完整analysis，不能修改事实kind或在代码里静默删掉无依据候选。历史elm1单任务真实探针通过，不代表全案或每轮通过。详见docs/plans/2026-10-09-glm-element-repair.md。

- 2026-10-09 A-0a984299整案复盘：66次HTTP200/stop、Scoped44校验合法及覆盖4success，最终unverified来自四要件legacy_unreviewed人工规则审核缺项，不是技术失败。Scoped事件rejected=13包含5项pending原候选未放行，实际candidate_status仅8 rejected；统计须按候选ID状态去重，不能把2+5+13写成15条的互斥分类。前端auditor共用阶段名造成语义/覆盖未开始假象，checkpoint保存快照也会滞后。详见docs/plans/2026-10-09-real-run-A-0a984299-review.md。

## 2026-10-10 版本核对与SSH连接

- 本地HEAD、Gitee fix/platform-review-release-20261008和公网release-platform-20261008.json均为b440d81；15个官网构建文件与公网及冻结zip全部一致，本地51个app Python文件与发布清单全部一致。但当日SSH未能登录，不能将旧版本标记当作线上后端实时文件核验。
- 当前网络下80端口HTTP正常，22/443被动读取能收到SSH-2.0标识，但OpenSSH正式握手和Paramiko443握手均连接重置。TCP可连接、收到服务标识不等于SSH可登录；无法仅凭本机结果区分校园网过滤与服务器侧限制。2222/2200/8022/8443超时，8080仅TCP连接未收到响应。用户要求没有可用入口就停止，因此停止线上操作，不修改端口、sshd或防火墙。证据在项目根后端审查/整改/version-alignment-20261010/。
- docs/releases/2026-10-08-platform-review.frontend-dist.zip保留首次归档日期但内容已更新为b440d81对应官网，不要凭文件名断言它仍是cd5b22d快照。

- 2026-10-10后续SSH恢复：重新实读服务器核验73个源码/说明/依赖/规则/旧网页文件，51个app Python文件无遗漏或额外文件；唯一旧app/api/README.md已保护哈希备份后同步，再核验全部一致。15个官网文件与本地构建/归档/公网一致，Nginx配置与仓库一致，服务active、公网health ok。交件分支仍为fix/platform-review-release-20261008/b440d81，origin/main为旧5b923d0，勿下载默认main冒充当前线上源码。未重启服务或新增模型调用，证据更新至docs/releases/2026-10-10-version-alignment.json。

- 2026-10-10用户明确要求交付分支同步main：fetch后确认origin/main为交付HEAD祖先，以非强推git push origin HEAD:refs/heads/main将main从5b923d0快进到b440d81。ls-remote核实main与交付分支均b440d81；上文main旧版警告已失效，可直接下载main交源码。未提交本地评测/说明等未提交改动，未部署或重启服务器。
