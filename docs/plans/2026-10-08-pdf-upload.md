# PDF 卷宗上传

## 已实现

- 正式案例上传和匿名会话均接受 DOCX/PDF 混合批次，按统一文件名顺序编号，原文件留档。目录导入也支持这两种格式。
- 文字 PDF 用 pypdf 提取文字；含图片的页面或无可提取文字的非空页面用 PDFium 渲染整页，再调用本地 Tesseract 简体中文+英文识别。整页识别避免有文字页眉的扫描件漏掉扫描正文，但含装饰图片的文字页也会进入 OCR。
- Material.page 是从 1 开始的 PDF 物理页序（不是印刷页码）；seq 在整个文件内连续编号。DOCX 仍记 page=0。
- 不调用大模型补写、改写或纠正原文。PDF 按提取结果的非空行生成材料，保留行内文字及换行；阅读顺序和表格关系依赖 PDF 提取/OCR，尚不支持版式还原。
- OCR 材料 meta 记录 text_origin=ocr、requires_original_check=true；官网上传预览和案审原文区显示页码、扫描识别核对提示。逐字引用校验只能证明与提取文字一致，不能证明扫描图像识别完全正确。
- 引用定位器的三条路径改为读取材料真实页码，仍保留原先 exact/claim 判定条件。
- 加密、损坏、无文字、OCR 失败或缺中文库均拒绝并提示。混合批次中任何扫描页识别为空也拒绝整批，避免静默漏页；空白扫描页应移除后重传。上传失败清理匿名目录，正式案例原材料不被替换。
- 解析移到工作线程，避免 OCR 阻塞 API 的异步事件处理。PDFium 跨线程调用使用同一把锁串行保护。

## 安装与运行

Python：`pip install -r requirements.txt`。

Linux 非 Docker 环境另执行：`apt-get update && apt-get install -y tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng`。Dockerfile 已增加这三项；本轮未实际构建 Docker 镜像。

Windows 安装 Tesseract，将程序目录加入 PATH；需要 chi_sim、eng 两份 traineddata。可设置 `YINZHENG_TESSERACT_CMD` 指定程序路径，`YINZHENG_TESSDATA_DIR` 指定识别库目录。不得只检查程序存在：缺少 chi_sim 时 Tesseract 可能仍返回成功并只识别英文，本实现检查该错误。

本机中文模型来源：https://github.com/tesseract-ocr/tessdata_fast ，下载到用户缓存 `C:/Users/Vper4/.cache/yinzheng/tessdata/`；eng 从现有 Tesseract 安装复制。项目本地忽略文件 .env 仅追加 OCR 模型路径，既有凭据值未改；系统安装目录没有写权限，不要求管理员权限。缓存模型不加入 Git。

## 限制与验收

既有上传上限保持：单次最多 20 文件、每文件 10 MiB、总量 25 MiB、解析总文本 1,000,000 字符。另设每 PDF 最多 200 页、每页内容流 16 MiB、渲染像素 2000 万、每页 OCR 子进程 45 秒、文件阶段间检查 180 秒解析期限。期限不能强制中断 pypdf 的单次提取或 PDFium 的单次渲染；高负载生产隔离仍可进一步完善。

真实中文扫描测试使用测试代码现场生成的合成图片 PDF，检查“合成卷宗”、金额及匿名上传/受保护材料读取；不使用真实卷宗、不调用付费模型。低清晰度、手写、复杂表格和版面识别准确率未做评测，必须人工核对。

用户随后授权部署：2026-10-08 北京时间15:15已发布服务器后端和官网，安装Tesseract中英文库，线上混合上传及隔离检查通过；尚未推送或创建PR。完整OCR能力测试及GitHub替代方案见 docs/plans/2026-10-08-ocr-capability-and-github.md，发布证据见项目根后端审查/整改/release-20261008-pdf-upload/，详细过程见 docs/progress/codex.md。

## 第三方依赖

- pypdf：BSD-3-Clause；文字与页结构读取。
- pypdfium2：Apache-2.0 / BSD-3-Clause 双许可，所带 PDFium 与第三方库许可随包；本地扫描页渲染。
- Pillow：MIT-CMU（HPND）；将渲染图片编码为 OCR 输入。
- Tesseract / tessdata_fast：Apache-2.0；离线中英文 OCR，不上传文件到外部服务。
