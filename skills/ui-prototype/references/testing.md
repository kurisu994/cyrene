# 回归测试与视觉验收

脚本回归仅使用 Python 3.10+ 标准库；浏览器验收使用当前代理已有浏览器工具，不为下方示例额外安装依赖。切勿在真实原型库中写入测试探针或运行破坏性操作。

## 1. 单页 QA 脚本调用（`scripts/check-page.js`）

`viewer.html` 顶栏内置了轻量快速 QA 徽章用于即时提示溢出等基础问题，但正式验收仍须直接对目标作品运行 `scripts/check-page.js` 并人工复核截图。

以下是普通 Playwright + Node.js 调用方式（`page` 已打开目标可信作品；源码由宿主读取，不从页面拼接代码）：

```javascript
import { readFile } from 'node:fs/promises';
const skillDir = '<本次加载的技能绝对目录>';
const checkSource = await readFile(`${skillDir}/scripts/check-page.js`, 'utf8');
const report = await page.evaluate(`(${checkSource})(document)`);
console.log({ errors: report.errors, warnings: report.warnings, colorChecks: report.colorChecks });
```

其他代理的浏览器执行工具按参数形态适配（不假定均具备 Node.js 或 `page`）：

| 工具接受的输入 | 宿主构造方式 |
|---|---|
| JavaScript 表达式字符串 | ``const expression = `(${checkSource})(document)`;`` |
| 函数字面量 / 函数代码字段 | ``const functionCode = `() => (${checkSource})(document)`;`` |

不要把 `functionCode` 当作普通 Playwright 的表达式字符串传入（不会自动调用，可能返回 `undefined`）。不要在页面内注入 `eval`、`new Function` 或放宽 CSP/sandbox。

检查 `errors`（须修复）、`warnings`（须核查）与 `colorChecks`（辅助线稿灰阶检查）；**`errors` 为空绝不等于视觉、交互或无障碍验收通过**。

## 2. 脚本回归（Python 标准库）

将 `SKILL_DIR` 设为当前技能绝对目录，按需运行回归检查：

```bash
SKILL_DIR="<当前技能绝对目录>"
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover \
  -s "$SKILL_DIR/tests" -p 'test_scripts.py' -q
bash -n "$SKILL_DIR/scripts/init-playground.sh" \
  "$SKILL_DIR/scripts/new-project.sh" "$SKILL_DIR/scripts/new-artifact.sh"
```

`tests/test_scripts.py` 为每项用例隔离创建 `TemporaryDirectory` 并使用临时端口（`--port 0`）回收自有进程，主要覆盖：
- **安全与路径边界**：路径穿越、软链拒绝（含 macOS `/var` 系统别名例外）、空/空白库根拒绝、排他创建、原子替换失败回滚、`SafeRoot` 目录锁并发竞争（事件/管道屏障，不靠睡眠猜测）与异常/退出释放。
- **元数据与五类作品**：HTML 元信息解析（`data-kind` 含 `slides`、`category`、`data-status`、`data-pinned`、畸形未闭合标题）、版本族 `parse_lineage` 与 `next_version_filename`、五类模板优先级、部分成功与恢复命令、默认无备份/显式 `--backup`/`--refresh-templates` 组合、环境变量 `UI_PROTOTYPE_ROOT` 优先级。
- **运行时与工作台服务**：`_vendor/` 同步与独立单文件打包（`/api/bundle`）、同源回环与 `Host`/`Sec-Fetch-Site` 防护、写 API 强制 `X-UI-Prototype-Client: 1` 请求头、批注持锁增改删（`.comments.json`）、CSS 变量写回与已确认稿自动派生保护、安全归档（`_archived-*`）、后台文件监听与 SSE 首帧（`/api/events?once=1`）。
- 测试 stderr 中的 `403` / `404` / `501` 是拒绝非法 Host、跨站请求、缺客户端头或非 `/api/*` 写请求的预期断言，不表示失败。

本机可用 Node 时，可对 `scripts/check-page.js`、`assets/vendor/artifact-sdk.js`、`tests/browser-smoke.js`、`tests/qa-regressions.js`、`tests/gallery-regressions.js` 执行 `node --check`，并提取模板、画廊与工作台的内联脚本做语法校验（不新建 `package.json` 或装依赖）。

## 3. 浏览器夹具与三大前端套件

```bash
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL_DIR/tests/preview-fixture.py" --port 0
```

- stdout 首行输出包含 `url` 和临时 `root` 的 JSON；初始化与 HTTP 日志输出到 stderr。
- 前台运行按 Ctrl-C 停止，SIGTERM 也会自动清理临时目录；自动化只终止自己启动的 PID，不按端口批量 kill。
- 夹具包含 `qa-alpha`、`qa-beta` 两个临时项目、多类作品及含脚本/外联/自动跳转的隔离探针 `sandbox-probe.html`（**不要直接打开探针作品页，仅通过画廊静态缩略图验证其隔离**；夹具默认不开启后台无头缩略图，以确保测试覆盖空 `sandbox` `srcdoc` 隔离）。

在浏览器打开夹具 URL 后，宿主依次读取四份源码（`checkSource`、`smokeSource`、`qaSource`、`gallerySource`），**按顺序执行**（勿并发改动同一页面）：

- `scripts/check-page.js`：`checkPage(document)`
- `tests/browser-smoke.js`：`runBrowserSmoke(checkPage)` — 覆盖五类模板（含 `slides` 翻页与全览模式）、画廊（三大入口、项目绑定提示词、静态 `sandbox=""` 隔离探针）与 `viewer.html` 工作台（版本族聚合、双栏对比、源码/规范视图）在 `375 / 768 / 1280` 视口下的布局与交互。
- `tests/qa-regressions.js`：`runQaRegressions(checkPage)` — 覆盖双轴裁切（含 `html`/`body`）、`data-qa-allow-clip` 豁免边界、可访问名称规则、实际绘制边框与 SVG 彩色线条检测。
- `tests/gallery-regressions.js`：`runGalleryRegressions()` — 覆盖 URL 恢复/刷新/`popstate`、键盘焦点保留、同组历史版本折叠/展开、按中文类型/文件名/大类筛选、双模式创作弹窗提示词切换与空库建项目入口。

Playwright 执行示例：

```javascript
const smoke = await page.evaluate(`(${smokeSource})(${checkSource})`);
const qa = await page.evaluate(`(${qaSource})(${checkSource})`);
const gallery = await page.evaluate(`(${gallerySource})()`);
console.log({ smoke, qa, gallery });
```

## 4. 真实交互与截图核查清单

- **五类作品实测**：在 `1280` 与 `375` 视口截图检查视觉层级、留白与重组；`hifi` 验证浅/深/系统主题与本地保存/取消；`component` 验证键盘 Tab/Space 焦点与表单校验；`slides` 验证左右方向键/按钮翻页、全览网格切换及打印样式无内容裁切。
- **工作台核心闭环（`viewer.html`）**：核查 `1280/768/375` 视口切换、版本下拉切换与双栏对比、派生新版本（确认重置为 `draft`）、开启「指哪改哪」点选写批注与刷新持久化、调参滑块实时变色及「写回源码 / 另存新版」、一键「重置数据」、以及导出独立单文件 HTML / PNG。
- **隔离与控制台检查**：确认探针加载后父文档无 `dataset.sandboxProbe`、iframe 为 `sandbox=""` 且日志无 `/blocked-*` 请求；被阻止的探针报错属预期，但正常打开模板、画廊与工作台时不应出现运行时 JS 异常。
- **已知边界提示**：
  - 线稿 SVG/灰阶斜纹触发颜色复核、`normal` 行高多行省略返回 `clamp-review-required`、仅依赖隐藏原生 `label` 返回 `accessible-name-review-required` 均为有意设计，须截图或查可访问性树人工复核。
  - 若自动化工具模拟主页面 DPR=1 与跨进程沙箱 frame 宿主 DPR 不一致导致缩略图错位，应在匹配设备比例的上下文复查，**勿为工具偏差修改生产 CSS 或取消 sandbox**。

## 5. 对话级工作流评测

按 [对话场景](../tests/workflow-scenarios.md) 在一次性临时库评测代理行为：
- 极速直出模式（需求明确时直出高质量 v1 并交付工作台地址）；
- 严谨确认模式（歧义追问、多页改版或显式要求确认单时确认前零写入）；
- 已确认稿保护（改动 `data-status="confirmed"` 稿必先确认并另存 `-vN.html`，原稿 SHA-256 不变）；
- 「指哪改哪」批注闭环（读取 `.comments.json` 中 `open` 条目精准改写 HTML 并更新状态为 `resolved`）。

如实记录前后 hash、真实浏览器验证项与未验证项；未执行场景不得计入通过，技术测试通过也不能替代代理对话评测。

## 6. 覆盖范围说明

当前主验证环境为 macOS（Python 3.10+ 与 Chromium）。尚未全面覆盖 Windows、Firefox/Safari、断电恢复、恶意并发目录移动或超大库压测；本机无 Chromium/Chrome 时缩略图与 `/api/screenshot` 按设计自动降级。生产级鉴权、真实持久化与安全审计不属于本测试保证范围。
