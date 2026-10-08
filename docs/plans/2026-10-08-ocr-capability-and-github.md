# OCR 线上测试及 GitHub 替代方案

## 结论

PDF 上传已于北京时间 2026-10-08 15:15 发布。当前线上扫描识别仍使用 Tesseract，普通印刷文字能处理，但横放与版面顺序明显不可靠。

在服务器隔离环境实际测试的 RapidOCR 3.9.2 / PP-OCRv6 small，对本批中文印刷文字明显更好。它仍不能单独恢复横放与双栏阅读顺序，因此建议升级方向是 **RapidOCR 文字识别 + 整页方向纠正 + 版面处理**，不是只替换库。尚未把 RapidOCR 接入线上上传接口。

## 同样本对照

8 张现场生成的合成印刷页，无真实卷宗、手写或涉密材料；单一微软雅黑字体。两种引擎从相同 PDF 用 PDFium 以 scale=2.5 渲染；没有人工改写识别结果。日期/金额/编号在测试前固定。

“文字差错”用去空白后的字符编辑距离除以原文字符数计算，保留标点差异。它也会惩罚顺序错误，不能只据该数字判断文字是否识别准确。关键字段仅检查字串是否完整出现，不能证明其对应到正确人员、日期、表格行或金额用途。

| 样本 | 线上 Tesseract 文字差错 | RapidOCR 文字差错 | 关键字段完整出现（Tesseract → RapidOCR） |
|---|---:|---:|---|
| 清晰中文 | 12.68% | 0.98% | 9/10 → 10/10 |
| 小字号 | 3.90% | 0.49% | 10/10 → 10/10 |
| 75 DPI低分辨率 | 5.85% | 0.00% | 10/10 → 10/10 |
| 模糊 | 3.90% | 0.49% | 10/10 → 10/10 |
| 倾斜3° | 3.41% | 0.00% | 10/10 → 10/10 |
| 横放90° | 97.56% | 84.88% | 0/10 → 10/10 |
| 带线表格 | 0.99% | 0.00% | 5/5 → 5/5 |
| 双栏 | 15.05% | 58.06% | 5/6 → 6/6 |

具体问题：

- 清晰页中 Tesseract 丢掉“2024年3月7日”的“年”，把“凭证”识别为“任证”，末句也有漏字。更小字页面反而较好，说明不能拿一张样本或单一分辨率保证效果。
- 横放页 Tesseract 大量乱码。RapidOCR 能读出关键字段，但句子排列混乱：付款明细先于材料标题、询问时间出现，不能直接当作正常笔录阅读。
- 双栏页 RapidOCR 把左右两栏逐行交替排列；字都读到了，左栏材料来源与右栏付款记录却混在一起。这解释了字串检查通过但顺序差错变高。
- 表格样本能读到金额，只覆盖一张简单有线表格。当前 Material 还是线性文字，不存单元格关系，不能据此承诺复杂流水、合并单元格或跨页表格已支持。

## 资源和时间

服务器 2 CPU、约3.7GB物理内存、无检测到 nvidia-smi。RapidOCR 对照使用独立虚拟环境和单线程 ONNX，进程 nice=10；没有安装到业务虚拟环境或改变线上识别器。

本批线上 Tesseract 逐页耗时1.020—3.662秒；RapidOCR 已预热后逐页1.758—2.202秒，包含 PDF 渲染。RapidOCR 首次预热连模型下载5.815秒，测试进程峰值内存1088MiB，包含 Python、模型、渲染、图片和结果，不能当作模型本身的内存。

以上只有每种样本一次，不代表生产吞吐、长卷宗时延、并发能力或普遍识别准确率。特别是该服务器与案审服务共享内存，不宜直接开多个独立 OCR 模型进程。

## 找到的仓库及用途

1. [RapidOCR](https://github.com/RapidAI/RapidOCR)：中英文 OCR，PaddleOCR 模型转换到 ONNX，可在 CPU 离线运行；返回文字框、识别文字和分数。已实际测试3.9.2默认的PP-OCRv6 det/rec small及PP-OCRv4方向分类。代码与所列模型适用Apache-2.0，转换权重来源说明见仓库MODEL_LICENSES.md。默认文本行方向分类只有0/180，不能代替整页四方向判断。
2. [RapidOrientation](https://github.com/RapidAI/RapidOrientation)：PaddleClas方向模型的ONNX封装，README列出0/90/180/270及约6.5MB模型，直接针对横放问题。尚未安装或运行；README Python版本徽章写小于3.12，而项目是3.12，兼容性及许可证需要在采用前进一步核验，不能把已找到当作已可接入。
3. [RapidLayout](https://github.com/RapidAI/RapidLayout)：定位标题、段落、表格与图片位置，提供ONNX部署入口。代码Apache-2.0，具体模型需要核查自身许可。未运行；“定位版面”不自动等于“恢复所有阅读顺序”，还需按区域处理并测试双栏。
4. [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)：更完整的方向纠正、图像矫正、文字识别和PP-StructureV3流程，支持CPU；PP-StructureV3包含表格识别和多栏阅读顺序恢复。代码Apache-2.0。本机未安装整套，不能拿官方公开指标当作本项目实测。
5. [MinerU](https://github.com/opendatalab/MinerU)：整体文档解析候选，当前README的basic ONNX可以CPU运行；标准流程另有模型和资源需求。许可证是基于Apache-2.0附加条件的MinerU许可证，不能写成普通Apache-2.0。未安装测试，在当前共享内存服务器需另做资源评估。
6. [Surya](https://github.com/datalab-to/surya)：文字、版面顺序和表格分析；当前README使用共享视觉语言模型，CPU需要llama.cpp服务。代码Apache-2.0，模型是修改版OpenRAIL-M并有使用条件。未运行，不作为当前最小改造首选。

官方方向与版面说明：

- [PaddleOCR四方向分类](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/module_usage/doc_img_orientation_classification.md)
- [PaddleOCR通用OCR流程](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/OCR.md)
- [PP-StructureV3](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/pipeline_usage/PP-StructureV3.md)

检索日期为2026-10-08；README主要事实摘录保存于tests/evals/results/pdf_ocr_20261008/github-sources.json。没有执行仓库文档中的Skill安装、全局偏好写入或其他代理指令。

## 下一步实现建议

先接入可切换的RapidOCR后端，在识别前解决整页方向，保留原PDF、物理页码和文字框坐标，再按版面区域提取段落。对表格应保留行列对应信息；不同引擎结果不能用模型自动“纠错”后伪装成原文。扫描材料继续提示人工核对，低可信页面需要明确提示而非只要输出非空就继续。

方向/版面流程须再覆盖0/90/180/270、多栏、合并单元格、印章遮挡、手写和金额角色对应；还要检查多人并发的内存占用。当前只是找到方案并完成RapidOCR默认文字能力对照，没有宣称这些功能已经上线。

## 复现和证据

- 生成与生产测试脚本：tests/evals/pdf_ocr_capability_20261008.py。
- RapidOCR对照：tests/evals/rapidocr_comparison_20261008.py；使用rapidocr 3.9.2、onnxruntime 1.30.0、pypdfium2 5.13.0、Pillow 12.3.0，下载模型名称和SHA256在结果JSON中。
- 样本、预期全文、实际全文、字段遗漏和PDF哈希：tests/evals/results/pdf_ocr_20261008/。
- 线上Tesseract为4.1.1；语言库与脚本哈希保存于项目根后端审查/整改/release-20261008-pdf-upload/ocr-runtime.json。
- 初次本地独立测试未加载本地OCR环境路径，8页因缺中文库拒绝，结果保留为local-missing-config.json，不能用作识别准确率。脚本随后明确加载应用环境并用新结果路径重测。

## RapidOCR 已接入并部署（2026-10-08 16:04 北京时间）

用户明确选用 RapidOCR 后，生产扫描页改为 RapidOCR 3.9.2 + ONNX Runtime 1.30.0；先用 RapidOrientation 0.0.11 纠正整页方向，再识别、按行组织文字。简单双栏使用先左后右顺序，有网格的表格保持逐行并用 tab 分隔识别框。不补写或改写识别文字。文字 PDF 继续直接提取。

四个模型固定版本与 SHA256，安装阶段准备到 `models/rapidocr-3.9.2`；每次识别校验本地模型，缺失或损坏明确拒绝，不在上传过程中下载。环境变量 `YINZHENG_RAPIDOCR_MODELS` 可覆盖目录；显式安装命令为 `python -m app.ingest.ocr_models --download`。Dockerfile 已补系统依赖与构建时模型安装，但本轮采用原 systemd 部署，未验证 Docker 构建。

扫描页保留物理页码、来源标记、人工核对提示，并新增引擎名、原页像素框、图像大小、方向、版面方法与模型分数。分数低于 0.8 保存 `ocr_low_confidence`，它不是经校准的正确率；官网继续显示所有扫描材料的核对提示，未增加针对该分数的专用界面。

同一 8 张合成印刷页，实际新解析器在候选与生产环境各运行一次：

| 样本 | 原 Tesseract 字符错误率 | 当前完整流程 |
| --- | ---: | ---: |
| 清晰 | 12.68% | 0.98% |
| 小字 | 3.90% | 0.49% |
| 低分辨率 | 5.85% | 0% |
| 模糊 | 3.90% | 0.49% |
| 倾斜 3° | 3.41% | 0% |
| 横放 90° | 97.56% | 0.98% |
| 有线表格 | 0.99% | 0% |
| 简单双栏 | 15.05% | 0% |

字段字串全部命中。生产单页约 3.5–3.7 秒。补充 0/90/180/270 四方向均正确还原，10 个指定字段全到，坐标在原页范围内；禁止 requests/urllib 下载入口后真实模型仍可识别。资源测试进程峰值 895904 KiB（约 875 MiB，含渲染及模型），无 swap。扫描文件在当前单进程服务内串行，每页子进程结束后释放模型；若未来增加 API worker，进程内锁不能限制跨进程并发，需要另加共享调度。

服务器回归 77 passed / 1 skipped（缺 Windows 中文字体），生成器与压缩包预算测试另 5 passed。中文模型由上述实际样本补测。线上 nginx 的横放扫描 PDF 与 DOCX 混合上传通过，返回 `ocr_engine=rapidocr`、纠正方向 270、物理页 1 和核对标记；无会话凭据读取返回 401，损坏 PDF 返回 422，测试会话删除完成，无付费模型调用。公网 IP health 正常。

这些结果只覆盖合成印刷页和简单版面，不能代表真实卷宗准确率；手写、印章遮挡、合并单元格、多栏流水及复杂页序尚未实测。识别分数和字段出现都不证明事实关联正确。原 PDF 总耗时 180 秒、每页最多 45 秒的限制保留，长扫描件需拆分上传。前端原件核对提示继续保留。

证据位于项目根 `后端审查/整改/release-20261008-rapidocr/`，包括 manifest、准备/发布/验收脚本、候选和生产逐页全文结果、资源及模型哈希。回滚备份 `/opt/yinzheng-backups/pre-rapidocr-20261008T080435Z`。只发布 6 个 OCR/依赖文件，保护配置、模型业务入口、规则及引用定位器哈希均未变，官网无需再次发布。DEPLOY_VERSION.json 追加 rapidocr_release。未提交或推送。
