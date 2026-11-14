# 2026 比赛材料

这份索引保存团队留存的原始材料与出处。以比赛提交平台记录为准确认当年各文件实际上交情况。

- [答辩问答预案与 11.12 讲稿](答辩/)是归档时收到的用户原件。
- [答辩 PPT 终版](https://github.com/Vper496/yinzheng-archive/releases/download/club-archive-2026/defense-final.pptx)对应源文件 `印证_答辩PPT_终版 · 暖金讲解版(1).pptx`。文件约 95 MiB，从同一私库的 Release 下载，文件内容和 SHA-256 与原件一致。
- [报名附件](报名材料/)、[项目资料](项目资料/)、[送审资料](送审/)、[前端素材](前端素材/)、[合成解析样例](解析测试_全合成/)和工作台截图可随 Git 克隆。前端素材原目录有一个 0 字节 ZIP 占位，实际四份素材以同目录独立文本保存。
- [Release](https://github.com/Vper496/yinzheng-archive/releases/tag/club-archive-2026)保存大体积附件、历史分支、线上前端和离线 OCR 权重。完整文件名、大小和 SHA-256 见 [Release 附件清单](release-assets.json)。比赛资料原件清单见[文件清单](文件清单.json)。

## 影片及制作工程

- `competition-demo-v9.mp4` 来自 `印证-宣传片-v9-真实上传版.mp4`，4 分 47 秒，H.264/AAC。
- `defense-demo-v11-narrated.mp4` 来自 `印证-答辩演示版-v11-配音版.mp4`，2 分 30 秒，H.264/AAC。
- `video-deliverables-versions.zip` 含其他成片、字幕、配音试听和样片帧。解到新目录的 `视频制作/交付/`。
- `video-editable-*.zip` 含视频文档、Remotion 工程、制作脚本、合成卷宗、分镜、字体和音频等。各帧包 `video-capture-frames-*`、`video-promo2-frames-*`、`video-v10-capture-*`、`video-v10-film-live-*` 是制作过程中的大体积截图序列。从仓库旁建一个新工作目录，分别向同一目录解压，ZIP 内路径以 `视频制作/` 开头。先读里面的 `00-从这里开始.md` 与对应版本文档。旧渲染与录屏依赖 Playwright、浏览器、FFmpeg 及原工作机路径，需要按新环境调整。归档时使用 Playwright 1.60.0。v10/film 使用 Three.js 0.170.0，当地目录没有锁文件，恢复时可进入 v10/film 执行 `npm install --no-save --no-package-lock three@0.170.0`。promo2 和 remotion 各自保留 package-lock.json，可执行 npm ci。
- `source-gitee-branches.bundle` 收录从 Gitee 读取的 27 条原项目分支，含最终演示方案、地点更正和影片制作记录。用 `git bundle list-heads source-gitee-branches.bundle` 查看其中的提交。
- `engineering-research.tar.gz` 保存整改记录、评测工作副本、独立官网工作副本。持续开发用仓库内主分支源码。
- 解压前核对 SHA-256。例 `gh release download club-archive-2026 -R Vper496/yinzheng-archive -p 'ocr-models.tar.gz' -p 'SHA256SUMS.txt'`。可用 `Get-FileHash -Algorithm SHA256` 或 `sha256sum` 核对下载文件。
