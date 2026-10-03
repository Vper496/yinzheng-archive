# Docker 运行草案

当前交付源文件为 `Dockerfile` 与 `docker-compose.yml`。本轮只整理部署源文件；镜像构建、启动、HTTP 可达性、模型联网和资源占用均未验证，不能据此视为已上线。

## 本地启动

准备本地环境文件或在启动 shell 中设置变量，然后从仓库根目录运行：

```powershell
docker compose --env-file .env -f docker/docker-compose.yml up -d --build
```

默认服务端口为 `8000`，可用 `YINZHENG_PORT` 改宿主机端口。`docker-compose.yml` 将 `YINZHENG_API_TOKEN`、`ZHIPU_API_KEY`、`DEEPSEEK_API_KEY` 和可选的 `OPENROUTER_API_KEY` 作为运行时环境变量传入容器；这些值不写入 Dockerfile 或镜像层。正式部署必须配置管理员 `YINZHENG_API_TOKEN`，否则全局 API 不启用 Bearer 鉴权。案审真实模式需要 Builder 和 Auditor 对应密钥；文书使用单独披露的角色。OpenRouter 的 Jev 路由凭据可选，不属于案审 readiness 硬门槛；Compose 不设置 `JEV_MODEL`，由应用使用默认模型。health readiness 只报告本地配置，不探测外部服务。

运行状态数据库默认保存在 `/app/data/runs.sqlite3`。命名卷 `yinzheng-data` 挂载到 `/app/data`，用于保存数据库、正式案例数据和匿名会话上传；首次创建空卷时 Docker 会以镜像目录内容初始化它。正常 `down` 保留卷。更换镜像不会覆盖已存在卷中的数据，部署维护前应备份并确认数据迁移方案。

## 运行边界

- 容器以 Uvicorn `--workers 1` 启动。进程内案审执行器有 1 个 worker 和最多 4 个排队运行；当前没有跨进程队列或 worker 所有权协调。
- 单次上传最多 20 个 docx；单文件 10 MiB、单批 25 MiB、解析后总文本 1,000,000 字符。输入超限会拒绝处理。
- 服务重启会把未结束的运行标为 `interrupted`，不会续接模型请求。文书产物目前保存在进程内存，重启后原文书 ID 返回 404。
- `.dockerignore` 排除本地密钥、版本库元数据、测试/eval 数据、缓存、调试数据和运行数据库。镜像内不应放密钥。
- `requirements.txt` 目前是最低版本约束而非锁定依赖清单；可重复构建所需的依赖锁定与基础镜像摘要固定仍待完成。

## 尚待交付与核验

当前目录不含反向代理/HTTPS 配置、正式部署 runbook、外部 uptime 监控、演示站二维码或测试账号。域名、备案、证书、校园网连通性、备份与恢复流程均待项目负责人落实。构建和运行检查应在用户允许后进行；目前没有 Docker 镜像、部署成功或可达性证据。
