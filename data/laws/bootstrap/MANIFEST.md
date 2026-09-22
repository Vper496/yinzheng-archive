# data/laws/bootstrap · P0-2 自备语料清单

> 用途：P0-2 法规 RAG 链路的**临时最小语料**（两部法），打通"条文切分→真实检索→SearchLog 落盘"管线。
> 蒋宇翔线全量快照（413 法+280 指导案例+446 公报案例，8.5MB）落地 `data/laws/raw/` 后，本目录**退役**。

## 来源与锁定

- 仓库：github.com/lttxzmj/chinese-law-corpus（CC0 1.0）——与蒋宇翔锁定的同一来源
- commit：**ce5e48b**（与其锁定一致；经国内镜像 gh-proxy.com 取 archive）
- 文件：`criminal-law.json`（刑法，452 条）、`criminal-procedure-law.json`（刑诉法，308 条，2018-10-26 生效，status=effective）

## ⚠️ 已知数据缺陷（已上报语料线）

**criminal-law.json 为修正案（十二）（2024-03-01 生效）之前的版本**：
- 元数据停在 2009-08-27（修正案七时期），status 为数字 `2`（其余法多为 `effective`，类型不一致）
- 实证：第 165 条仍为"仅国有公司、企业"旧表述（修正案十二已扩展至其他公司、企业）
- **对本项目三罪名无影响**：第 224/266/176 条原文已逐字核对，与现行文本一致（历次修正案未改动这三条）
- 处置：涉及其他罪名的检索结果引用前须以官方源复核；语料线修复快照或换源后替换本文件

## 切分与引用口径（已拍板）

- article **整条**入索引，不拆款；`stable_id`（如 `criminal-law-0224`）为引用锚点
- 引用展示：`《刑法》第224条`（displayNumber 供展示，stable_id 供溯源）
