# 本地运行

以下命令从仓库根目录执行。需要 Python 3.12、Node.js 22 或更新的兼容版本，以及 npm。归档时前端用 Node 24.15.0 和 npm 11.12.1 构建。

## 1. 启动后端

Linux 或 macOS：

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
YINZHENG_FORCE_MOCK=1 python -m app.api
```

Windows PowerShell：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONUTF8 = '1'
$env:YINZHENG_FORCE_MOCK = '1'
.\.venv\Scripts\python.exe -m app.api
```

访问 `http://127.0.0.1:8000/api/v1/health`，应看到 `status: ok` 和 `mock: true`。`8000/` 是早期静态工作台。需要复现比赛界面时再执行下一步。运行记录默认写入 `data/runs.sqlite3`，可用 `YINZHENG_RUNS_DB` 指定别处的文件。

## 2. 启动比赛工作台

另开终端，从仓库根目录运行：

```sh
cd web/official-site
npm ci
npm run dev -- --host 127.0.0.1
```

打开 Vite 打印的地址（默认 `http://127.0.0.1:5173`），进入工作台，在“案件审查”选案例 A 和“Mock 演示”。运行后检查事件更新，打开一条待核候选的引用并核对原文。Vite 会把 `/api` 转发给 `127.0.0.1:8000`。录制或放映时可从 [Release](https://github.com/Vper496/yinzheng-archive/releases/tag/club-archive-2026) 下载原版成片。

## 3. 加入上传与 OCR

- Word、文本 PDF、表格和扫描材料的支持范围以 `app/ingest/` 与 `tests/test_document_formats.py` 为准。先用 [比赛合成附件](../../competition/解析测试_全合成/) 测试上传。
- 对于扫描件，优先下载归档的 `ocr-models.tar.gz`，在仓库根解压得到 `models/rapidocr-3.9.2/`，执行 `python -m app.ingest.ocr_models` 校验四个文件。也可运行 `python -m app.ingest.ocr_models --download` 从上游取回固定版本。Linux 需要 `libgl1` 和对应 GLib 运行库，旧版 `.doc` 转换需要 LibreOffice。
- Windows 用 PowerShell 启动时保留 `$env:PYTHONUTF8 = '1'`。旧交付版的 OCR 子进程在 Windows 中文本地编码下会输出 GBK，主进程读取 JSON 时需要 UTF-8。
- 单文件 10 MiB，单批 25 MiB，最多 20 个文件，解析后总文本最多 1,000,000 字符。匿名卷宗的会话口令随请求头发送。退出页面前记录或清除自己的测试会话。

## 4. 回归检查

在 Python 虚拟环境中，从仓库根运行：

```sh
python -m pytest -q tests/test_api.py tests/test_run_management.py tests/test_document_formats.py tests/test_pdf_upload.py tests/test_ocr_layout.py
python -m pytest -q tests
```

全量测试前退出当前服务或设置独立的 `YINZHENG_RUNS_DB`，清除 `YINZHENG_FORCE_MOCK` 和真实 Key，避免配置影响断言。测试差异见[归档核验](archive-verification.md)。涉及真实模型的历史评测脚本见 `tests/evals/`，启动前先读脚本，确认输入、凭据、计费和调用规模。

前端从 `web/official-site/` 运行：

```sh
npm ci
node --test tests/*.test.mjs
npx tsc --noEmit
npm run build
```
