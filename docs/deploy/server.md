# 在自己的 Linux 服务器部署

按生产当时的结构复用。Nginx 提供比赛界面和同源 API，FastAPI 仅监听 `127.0.0.1:8001`。示例使用 Ubuntu 和 systemd。原部署为 Ubuntu 22.04，应用使用独立 Python 3.12.15。先准备可用的 Python 3.12（含 venv）、Nginx、`libgl1`、GLib 和 LibreOffice Writer。若要重建前端，还需要 Node 和 npm。

## 1. 安装应用

先克隆私库。下面在新服务器的空路径上执行，使用有 sudo 权限的部署账号。

```sh
sudo useradd --system --user-group --home-dir /opt/yinzheng --shell /usr/sbin/nologin yinzheng
sudo install -d -o "$(id -un)" -g "$(id -gn)" /opt/yinzheng
git clone https://github.com/Vper496/yinzheng-archive.git /opt/yinzheng
cd /opt/yinzheng
python3.12 -m venv .venv
.venv/bin/python -m pip install -r docs/deploy/requirements-linux-py312.lock.txt
sudo install -d -o yinzheng -g yinzheng -m 0750 /var/lib/yinzheng
sudo cp -a data/. /var/lib/yinzheng/
sudo chown -R yinzheng:yinzheng /var/lib/yinzheng
```

私库需使用获授权的 GitHub 账号或部署密钥。依赖快照来自旧服务器的 Linux x86-64 环境。在其他平台装不齐时，可在独立虚拟环境按 `requirements.txt` 重新解析依赖并记录实装版本。扫描件需要在 `/opt/yinzheng` 解压 Release 的 `ocr-models.tar.gz`，再运行 `.venv/bin/python -m app.ingest.ocr_models`。

## 2. 配置服务与比赛前端

```sh
sudo install -d -m 0750 /etc/yinzheng
sudo install -m 0600 docs/deploy/service.env.example /etc/yinzheng/service.env
sudoedit /etc/yinzheng/service.env
sudo install -m 0644 docs/deploy/yinzheng-api.service /etc/systemd/system/yinzheng-api.service
sudo systemctl daemon-reload
sudo systemctl enable --now yinzheng-api
curl -fsS http://127.0.0.1:8001/api/v1/health
```

保留 `YINZHENG_FORCE_MOCK=1` 先运行演示。生成一个新 `YINZHENG_API_TOKEN` 填入私有配置。访问口令与管理操作共用，请仅发给受信任的演示者，在“案件审查”页展开“服务访问口令”并应用。面向未受信的访客时，应部署独立演示站并在外层限制访问，或先实现访客和管理员凭据分离。

无需 Node 即可恢复比赛前端。把归档 ZIP 解到全新的站点目录：

```sh
sudo install -d -m 0755 /var/www/yinzheng
sudo .venv/bin/python -m zipfile -e docs/releases/2026-10-08-platform-review.frontend-dist.zip /var/www/yinzheng
sudo install -m 0644 docs/deploy/site.nginx.conf /etc/nginx/sites-available/yinzheng
sudoedit /etc/nginx/sites-available/yinzheng
sudo ln -s /etc/nginx/sites-available/yinzheng /etc/nginx/sites-enabled/yinzheng
sudo nginx -t
sudo systemctl reload nginx
```

把 `server_name` 改为自己的域名，使用自己的 TLS 证书后再开放访问。配置的 `client_max_body_size 32m` 为 multipart 请求留空间，应用继续执行 10/25 MiB 限制。保持 `/api/` 路径完整，关闭代理缓冲，以便逐条显示 SSE 事件。部署自己的修改时先在 `web/official-site` 运行 `npm ci && npm run build`，用新 `dist/` 完整替换站点目录。

## 3. 验收与真实模型

1. 通过新站点请求 `/api/v1/health`，打开 `/shell.html`，应用访问口令。用案例 A 完成 Mock，核对事件、候选和原文。
2. 上传合成 DOCX 和一份扫描 PDF，核对材料内容与原文定位。用另一浏览器会话验证无法读回前一会话的卷宗和运行。
3. 用新账号自己的 `ZHIPU_API_KEY`、`DEEPSEEK_API_KEY` 启用案审 Builder 和 Auditor。先读 `app/config.py` 核对模型名和账号权限。文书角色单独验证。可选决策模型配置见 `app/jev/provider.py`，配置阿里云时还需要 `ALIYUN_DECISION_WORKSPACE_ID`。
4. 设置 `YINZHENG_FORCE_MOCK=0`，重启后看健康检查的角色配置，再用一份合成卷宗跑真实案审，检查审查是否完成、关键引用、待核状态和文书草稿。健康接口只检查本地是否配置了密钥。
5. 启用 HTTPS 后从评委设备完整跑一次。上线前记录提交号、依赖、配置变量名、回滚版本和实际验收结果。

保持后端单进程运行。重启会中断当前运行，文书草稿存在进程内存，重要内容应及时导出。使用 SQLite 在线备份接口定期备份运行库，连同 `/var/lib/yinzheng/cases/BLIND` 私下保管，发布新版本前记录旧版文件哈希。恢复时准备复制环境并核对附件路径。旧比赛服务器的密钥及访客记录不用于新部署。

仓库也保留了 [Docker 草案](../../docker/README.md)，它启动后端及旧静态页面。正式比赛前端按本文使用独立 Nginx 站点提供。
