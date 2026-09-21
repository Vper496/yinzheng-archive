# 符景源 · progress（三件套）

> ZCode 每次开工读此文件续上下文，收工更新。最近在上，旧的往下沉。

## task_plan（当前）

- [ ] UI 骨架：对 Mock API 开发（`docs/contracts/api-contract.md`，不等后端）
- [ ] 视觉定稿：警务暗色 #101826 + 金 #D4A94E，字体 MiSans（CDN 引入，无构建链）
- [ ] 三视图：要件覆盖看板（红/绿）/ 时间线（冲突标记）/ 案审问答流
- [ ] 流水线事件流实时渲染（SSE；`blocked` 拦截事件显著可视化——演示高光）
- [ ] 溯源点击互跳：结论 ↔ 原文高亮（用 Material + locator.span）
- [ ] 文书编辑导出（起诉意见书优先；呈请批捕为 P2 可砍项）

## progress（日志）

- 2026-09-22 工作区骨架与契约草案建立（AgentA 代建）。

## findings（踩坑/口径）

- 不引 npm/webpack/vite：Vue3 用 CDN + ES Modules。
- 不用任何地图组件（审图号红线），关系可视化用 ECharts graph。
- 时间线可降级：动画可砍，静态渲染+冲突标记必保（D10）。
