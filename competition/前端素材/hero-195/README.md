# Hero 195 · 素材包（21st.dev id 2197）

2026-09-23 拉取。原版：shadcnblockscom 的 Hero 195 —— 居中大标题 + 邮箱/下载 CTA +
胶囊 Tabs 切图 + 底部出血主视觉卡片（BorderBeam 流光描边）+ 两侧淡出竖细线。

## 先看什么

**直接双击 `preview.html`** —— 免构建的印证适配预览（深藏青 + 金 + 中文文案 +
真实工作台截图，Tab 可点切换）。看完再决定要不要进正式工程。

## 文件清单

| 文件 | 用途 |
|---|---|
| `preview.html` | 免构建静态预览（手写 CSS/JS，零依赖，离线可开） |
| `preview.png` | 21st 官方原版预览图 |
| `react/hero-195.tsx` | 原版本体复刻（英文文案，React/shadcn） |
| `react/hero-195-yinzheng.tsx` | **印证适配版**（藏青 #101826 + 金 #c9a45c，文案换成我们的，4 个模块 Tab） |
| `react/deps/*.tsx` | 官方整合包附的依赖件：border-beam / button / tabs / card / input / label |
| `react/theme.css` | Tailwind 4 主题（官方包裁剪版，**已补上官方缺失的 animate-border-beam**） |
| `shot-*.png` | 工作台真实截图：全台 / 结论区 / 事件流 / 溯源区（Tab 视觉用） |

## 进正式 React 工程怎么装

官方路径（拿到 100% 原版本体）：

```bash
# 在你的 shadcn 工程根目录
npx shadcn@latest add "https://21st.dev/r/shadcnblockscom/hero-195-1?api_key=$API_KEY_21ST"
npm i @radix-ui/react-slot class-variance-authority @radix-ui/react-tabs @radix-ui/react-label lucide-react
```

不走官方命令的话，把 `react/` 下的文件按 shadcn 目录约定放：
`deps/*.tsx` → `components/ui/`，`hero-195*.tsx` → `components/ui/`，
`theme.css` 并进 `src/index.css`（Tailwind 4）。图片放 `public/hero/`。

喂给 jiro / 21st build 这类 AI 建站工具时，直接把 `hero-195-yinzheng.tsx`
+ `preview.html` 一起贴过去，说"照这个做首屏"即可。

## 印证适配要点（和原版的差异）

- 底色白 → **深藏青 #101826**，主 CTA 用金 #c9a45c，流光渐变金 → 公检法蓝 #1a5fb4
- 标题衬线（Noto Serif SC / 宋体 fallback）出"法典感"：`每一个结论，都有据可查。`
- 五个英文 Tab → 四个产品模块：案件审查 / 证据链核验 / 时间线还原 / 文书生成
- 主视觉用**真实工作台截图**（答辩讲"所见即产品"比 mockup 加分）
- 邮箱收集行去掉（比赛页面不需要），换成信任行：依据 414 部法规 · 双模型异构交叉审计

## 坑与备注

- 官方整合包里的 `hero-195-1.tsx` 只是 Card 基件，**不含 Hero195 本体**——
  本体要么走上面的 npx 命令，要么用本包里的复刻版（按官方预览图 1:1 结构还原）
- 官方 theme 没带 `animate-border-beam` 定义，直接用 BorderBeam 不会动——
  本包 `theme.css` 已补
- 21st 免费额度每日 2 次取码，2026-09-23 已用 1 次（剩 1 次，次日刷新）
- 原组件 license 标注 unknown——比赛作品里建议用适配改版而非逐字原版
