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
- 单次上传最多 20 个受支持文档（DOCX/PDF及其他已接入格式）；单文件 10 MiB、单批 25 MiB、解析后总文本 1,000,000 字符。输入超限会拒绝处理。
- 服务重启会把未结束的运行标为 `interrupted`，不会续接模型请求。文书产物目前保存在进程内存，重启后原文书 ID 返回 404。
- `.dockerignore` 排除本地密钥、版本库元数据、测试/eval 数据、缓存、调试数据和运行数据库。镜像内不应放密钥。
- `requirements.txt` 目前是最低版本约束而非锁定依赖清单；可重复构建所需的依赖锁定与基础镜像摘要固定仍待完成。

## 尚待交付与核验

当前目录提供已在线上Nginx验证的HTTP反向代理配置`nginx-yinzheng.conf`；HTTPS、完整部署runbook、外部uptime监控、演示站二维码或测试账号仍未在此目录交付。域名、备案、证书、校园网连通性、备份与恢复流程仍需核验。Nginx线上验证不等于Docker镜像构建或容器运行已通过。

## Nginx上传限制

线上应用总附件限制25 MiB，multipart请求还包含表单字段和文件头，不能把代理请求体上限也设为精确25 MiB。配置在server层设置`client_max_body_size 32m`，应用仍执行单文件10 MiB、单批25 MiB校验；不是扩大允许的附件大小。默认Nginx仅1 MiB会让扫描件在到达应用前就收到HTML 413。

`nginx-yinzheng.conf`匹配当前systemd服务的`127.0.0.1:8001`及`/var/www/yinzheng`；如用于容器部署，须按实际端口修改upstream。更改前备份站点配置，`nginx -t`通过后`systemctl reload nginx`，无需重启模型后端。用`tests/evals/probe_nginx_upload_limit_20261008.py`经公网验证合法大扫描件200、超限文件/批次JSON 413，并删除测试会话。
