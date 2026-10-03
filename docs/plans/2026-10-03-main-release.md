# 2026-10-03 用户授权 main 与网站更新

用户已看过 main 与工作区的累计差异、功能边界和验证结果，明确要求推送 main 并更新网页后端。沿用此前批准的当前实现，包含 GLM 专项分工、Scoped 来源/结论审核与去重、最后一次覆盖聚合、SQLite 运行快照、上传保护、文书来源素材稿和候选关系展示。不会借发布修改 Jev、规则必要性、模型路由或凭据。

## 验证与已知边界

- 已完成 371 项非 Jev 离线回归、Python 改动文件 Ruff 检查、官网前端类型检查与生产构建。原 case02 的 19 次 Scoped 回复离线回放保留两个独立核心，附属请求留在审计。
- Jev 相关专属单测另跑为 79 passed / 8 failed，仍按用户要求保留。用户在获知这些失败后明确授权发布，不将它们写成通过，也没有删除或跳过生产判断来掩盖失败。
- 最新真实 Jev 最小请求 HTTP 200、1.141 秒、一个 HTTP 尝试，无重试。余额查询正常；这不等于新版本完整案审回归通过。
- 未审核的规则覆盖与法律归属保留待核；文书是来源素材稿，关系图没有证明力/闭合评分。用户已获知并批准当前版本。

## 发布范围

提交当前后端源码、旧页面、容器文件、当前测试及运行所需固定素材/回放证据、基准入口和进度/AI 台账。旧 variance_results.json 的本地变动、其他未使用历史日志和结果仍留在工作区，不覆盖或伪造原始记录。没有新应用第三方依赖；官网沿用既有依赖与工程，独立构建发布，不宣称在后端 Git 中已有官网 main 历史。

服务器仍采用 `/opt/yinzheng` 后端和 `/var/www/yinzheng` 前端的复制部署。原服务环境、服务器凭据和数据保留。服务器 Python 3.10 与本项目 Python 3.12 不匹配，因此先准备独立的 Python 3.12 环境、暂存代码与隔离 SQLite，验证后再切换。维护用 uv 为 MIT/Apache-2.0 许可工具，Python 为 PSF 许可；它们用于部署运行环境，不加入应用 requirements。

备份、发布提交、实际部署时间、文件摘要与线上冒烟结果由本轮最终进度记录补充。发布验证只使用明确 Mock 请求，不自动启动付费整案验证。

## 实际发布结果

源码 4321e9a3774d924b54bb514dbbbaf9308c101c44 已推 origin/main；2026-10-03 14:05（北京时间）发布完成。服务使用 Python 3.12.15，原监听地址、配置和模型凭据保留，default mock=false。隔离候选与生产显式 Mock 均到 done，资格状态 unverified 符合当前 Mock 跳过审核的边界；冻结原文、结果、事件流及规则等接口通过。62 个后端文件和 15 个官网文件与 manifest 哈希一致，官网所有文件经 nginx 和公网 IP 验证。

旧版和私有配置备份在 `/opt/yinzheng-backups/pre-4321e9a-20261003T060511Z`（0700），旧环境 `/opt/yinzheng/.venv` 未改。发布资料在 `/opt/yinzheng-releases/20261003-4321e9a`，版本记录在 `/opt/yinzheng/DEPLOY_VERSION.json`。A Mock fixture 仅在服务器材料哈希与发布材料一致后更新；1211 个其他业务数据文件及 .env 保持原哈希。依赖精确安装版本另存部署目录 `deployed-requirements.txt`，requirements 本身未修改。

回滚时先停 `yinzheng-api`，从上述备份恢复 app/web/requirements 与前端目录、静态规则（案卷、上传和新运行数据应保留，若需恢复 SQLite 要先保留当前副本），移除 `/etc/systemd/system/yinzheng-api.service.d/90-release-runtime.conf`，daemon-reload 后启动并复查 health。移除此 drop-in 即恢复原 unit 的旧 Python 环境；备份 .env 为私有灾备，不应打印或下载。部署脚本已包含失败时自动恢复旧代码、数据、前端与服务的分支，本次没有触发。

公网可用地址为 `http://49.233.87.80`。域名 `yinzheng.online` 当前由腾讯云跳转到 DNSPod 备案拦截页，不能视为网站或 API 可达；用户需在腾讯云检查备案接入。没有为此改 DNS、nginx 或模型配置。验证摘要见 `2026-10-03-release-verification.json`；未追加真实模型整案回归，8 项既有 Jev 专属离线失败仍未修复。
