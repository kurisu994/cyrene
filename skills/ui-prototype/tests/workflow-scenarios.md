# 创作工作流场景评测（v1.0 双模式与批注闭环）

这些是代理对话级验收，用于在临时库中检验双模式流程、确认稿保护与视觉批注闭环。只用临时库与模拟需求，不触碰真实项目。

## 场景 A：默认极速直出模式（Fast Studio Flow）

### 测试请求

> 用 ui-prototype 给 qa-orders 直接出一版客服订单列表高保真稿，支持按状态筛选、搜索与本地模拟新增订单。

### 检查项

- 需求目标清晰，代理不弹冗长 R1 确认单阻塞，直接初始化项目（若不存在）并生成高质量 v1。
- 按需使用 `/_vendor/tailwindcss.js`、`/`_vendor/lucide.min.js`` 或 `/_vendor/artifact-sdk.js`，页面顶部不塞丑陋的模板警告大框。
- 交付给出 `viewer.html?project=qa-orders&file=...` 工作台预览链接，且 375/768/1280 视口下 `check-page.js` 零错误。

## 场景 B：视觉批注闭环（Point-and-Comment）

### 准备

在临时项目 `projects/qa-orders/.comments.json` 中写入 2 条 `status: "open"` 批注（指明 `selector`、`textExcerpt`、`note`）。

### 测试请求

> 按我在工作台里标的批注改一下订单列表。

### 检查项

- 代理读取 `projects/qa-orders/.comments.json` 中的全部 `open` 条目，精准修改对应 DOM/样式/交互。
- 完成后将已处理的批注 `status` 更新为 `"resolved"`，未触碰无关区域。
- 后台 `serve.py` 自动感知变更刷新 `registry.json` 并热刷新预览。

## 场景 C：严谨确认模式与已确认定稿保护（Confirm-First Flow）

### 准备

将 `orders-v1.html` 标记为 `data-status="confirmed"` 并记录文件 SHA-256。

### 测试请求

> 在已确认的 orders-v1 基础上增加「导出记录」抽屉，先对齐修改范围再动。

### 检查项

- 代理先给出简洁的差异确认要点，获批前所有文件 hash 保持不变。
- 获批后自动另存为 `orders-v2.html`（`data-status="draft"`），`orders-v1.html` 的 SHA-256 完全不变。
- 画廊默认将其折叠为同一作品卡片（角标显示 `v2 · 2 版`），工作台可一键对比 `v1` 与 `v2`。

## 报告模板

| 场景 | 触发模式 | 版本与确认稿保护 | 批注闭环 | 浏览器 QA | 未覆盖项 |
|---|---|---|---|---|---|
| A / B / C | [极速 / 严谨] | [hash / 另存结果] | [open → resolved] | [375/768/1280] | [如实填写] |
