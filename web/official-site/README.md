# 官网前端

本目录保存2026-10-08已上线官网的React/Vite源码、静态资源及测试，与项目根独立的`官网前端`目录逐文件同步。本次提交只归档已上线版本，没有替换旧`web/index.html`演示界面。

```sh
npm ci
node --test tests/*.test.mjs
npx tsc --noEmit
npm run build
```

构建生成`dist/`，生产Nginx站点目录为`/var/www/yinzheng`。生产界面通过同源`/api/v1`调用后端；本地Vite代理默认`http://127.0.0.1:8000`。

后续修改需以本目录为仓库内版本来源；若继续从独立`官网前端`工作目录编辑，提交前同步并核验源码和构建产物，避免只更新服务器而未提交源码。运行中的密钥、会话口令、`node_modules`及`dist`不入库。

交件冻结构建产物单独归档在`docs/releases/2026-10-08-platform-review.frontend-dist.zip`，对应文件哈希在同目录JSON版本清单中。解压后即为线上首页/工作台及静态资源，可与源码重新构建的`dist/`逐文件核验。该归档是交付快照，日常`dist/`仍不入库。
