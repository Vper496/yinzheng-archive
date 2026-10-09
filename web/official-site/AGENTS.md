# 文书展示注意事项

- 官网已归档在后端仓库`web/official-site`。Tailwind v4必须显式限制src、HTML入口及public扫描范围；默认扫描会把周边文档也计入样式，导致仅移动目录/添加文档就改变构建产物。保持独立官网工作目录与仓库内源码同步，提交发布后核对静态文件哈希。
- 2026-10-08：后端文书 `content_md` 混合 Markdown 与经过 HTML 转义的 `<code>`、`<pre><code>` 标记，不能只按行当纯文本显示。使用 `src/lib/documentPresentation.ts` 分离原文块、解码一次，并由 React 文本节点展示；不要直接执行文书中的 HTML。引用原文可能带换行、标题或脚本样式文字，必须完整当作原文。
- “引注明细”只折叠到下一个二级标题，法律依据、人工确认及落款继续显示在正文。
- 旧 Mock 文书含无引用的个人信息，后端会以 `legacy_free_text_without_source_unit` 省略并标记阻断。前端需说明具体原因；不要为了消除提示而放宽来源核验或把无引用文字补进文书。
- `node --test tests/*.test.mjs` 验证文书拆分、实际 React 渲染及演示结论显示；`npx tsc --noEmit` 和 `npm run build` 验证类型与构建。官网独立于 `印证` 后端 Git 仓库，部署资料存于项目根的 `后端审查/整改`。


- 2026-10-08 PDF 上传：UploadCase 的扩展名过滤和 FileUploadCard 的 accept 要同步接受 .docx/.pdf；后端 MaterialPreview 增加可选 page/text_origin。案审材料返回的 page/meta 也要保留，并在原文区显示“扫描识别文字，请对照原件核对”；不能只在上传页提醒。OCR 提示不能被解释为引文已经与原始扫描图核对通过。

- 2026-10-08 运行恢复：正式案例只持久化工作区对应 run_id，不存原文/结果/口令；刷新恢复必须取该运行冻结原文，不能用当前目录材料替代历史来源。queued/running/cancelling 都是活跃态，cancelled 不是正常 done；SSE取消应正常收尾而非报网络失败。
- 阶段展示优先使用新收到的实际阶段事件，不能让恢复时的 initial.current_stage 永久遮住后续进度；新建任务要读真实管理状态，不能将排队假显示为执行中。超过60秒无新消息只提示等待与可取消，不猜预计耗时或进度百分比。

- 2026-10-08 等待反馈：工作台颜色使用 --wb-accent/--wb-surface/--wb-secondary，不能用未定义的 --primary；浏览器实测曾出现文字正常但进度条与转圈透明。候选进度只读取 review_progress 的 candidate started/processed，完成候选不代表整案完成；后续阶段切回不定进度。

- 2026-10-09 Claude新版仅在独立官网前端目录，仓库web/official-site旧版重建会与旧线上一致，不能据此认定新版已上线。发布前比较两处源码，再同步、分别构建核对全部产物哈希；GLM b055ccd修复已于当天07:14上线，不应凭旧摘要重复重启后端。

- 2026-10-09 案例C的多条关键词未命中属于同一要件的不同词，不是重复模型结果；按element_id汇总并用Set去重关键词，不能只隐藏后几条。完整事件和检索记录保持，主视图只重复一次要件名称。
