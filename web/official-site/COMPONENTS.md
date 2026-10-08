# 工作台组件来源与适配

整合及部署日期：2026-09-29。保留已验收的「案件审查 → 印证核验 → 文书初稿」结构。

| 组件 | 来源 | 用途与适配 |
|---|---|---|
| Brand / ThemeSwitcher | 官网现有 Navbar 标识、主题切换 | 提取品牌为共用组件，官网与工作台共用主题令牌；系统/浅色/深色偏好延续 |
| SideNavDock | 工程已有 21st BottomNavBar 适配件 | 三步导航，受控切换、不刷新页面，常显文字；移动端横排，键盘/减少动态模式取消位移动画 |
| Timeline | 工程已有 21st Timeline 原语 | 单列日期节点、连线、冲突标记；材料与事件仍来自当前卷宗，原文按需打开 |
| FileUploadCard | 工程已有 21st 上传卡 | 保留拖拽、多选和真实请求状态，不补虚构百分比 |
| AnimatedBackground | [ibelick / Animated Tabs](https://21st.dev/@ibelick/components/animated-tabs)，21st MCP `get_component` demo 1115 | 筛选控件共享滑动背景；新增受控 value、保留调用方事件及按钮语义、减少动态与键盘静止处理。原样目录代码不是业务逻辑 |
| 页面跳转 | 原有液态玻璃幕布 | 官网与工作台共用归档中的揭幕/盖幕脚本；支持降低动态偏好与路径动画降级；返回官网通过同一幕布函数跳转；Hero 极光在幕布遮挡期间持续渲染，揭幕后背景已就绪 |

新增代码组件 AnimatedBackground 的上游为 [motion-primitives](https://github.com/ibelick/motion-primitives)，采用 [MIT 许可证](https://github.com/ibelick/motion-primitives/blob/main/LICENCE.md)。原版权与许可全文随构建保存在 `public/licenses/motion-primitives.txt`。

此次通过 21st 官方 HTTP MCP 检索并取得代码，没有增加 npm 依赖、运行时外部请求或付费订阅。凭证未写入本工程；前端不需要访问 21st。官网装饰背景仍只在首页使用，未放进案件正文。后端数据、引用、会话隔离、契约与评测口径不变。

检查：TypeScript 与生产构建通过；线上 15 个构建文件与本地 SHA-256 逐一相同，首页/工作台资源及 API 健康、案例、罪名接口均 HTTP 200。原液态玻璃幕布 CSS/JS 与归档页面代码相同。交互最终视觉效果由毕鑫验收。线上地址为 http://49.233.87.80/shell.html?m=review。
