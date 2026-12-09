# 维护技能与升级原型库

适用于维护 `ui-prototype` 技能本身，或将现有原型库升级至 `v1.0.0`；日常创作按 [SKILL.md](../SKILL.md) 操作。

## 1. 实现分工（`v1.0.0`）

- `scripts/library.py`：纯 Python 3.10+ 标准库共享核心，负责 `SafeRoot` 路径与软链边界、HTML 元信息/状态解析、版本族与 `next_version_filename`、`update_css_tokens`、批注持锁读写（`.comments.json`）、独立单文件打包（`bundle_standalone_html`）、索引同步与库壳升级。
- `scripts/thumbs.py`：纯标准库无头浏览器探测器与 PNG 截屏工具（支持 `UI_PROTOTYPE_BROWSER` 或自动发现本机 Playwright Chromium / Chrome / Edge；无浏览器时静默返回 `None` 触发优雅降级）。
- `scripts/serve.py`：仅绑定 `127.0.0.1` 的多线程回环服务，提供白名单静态资源、受保护同源写 API（`/api/*`）、每 1 秒后台文件监听与自动 `sync`、SSE 热刷新（`/api/events`）及单工作线程防抖缩略图队列（支持 `--no-watch`、`--no-thumbs`）。
- `scripts/init-playground.sh`、`new-project.sh`、`new-artifact.sh`、`sync.py`、`update-library.py`：兼容 CLI 入口，统一委托 `library.py`。
- `assets/gallery.html` → `index.html`：画廊首页（Docs/Slides/Design 三大入口、版本族折叠、多维筛选、悬浮置顶/归档、SSE 热刷新、双级缩略图）。
- `assets/viewer.html` → `viewer.html`：统一工作台外壳（改标题/切状态/置顶、版本切换/双栏对比/派生、多视口、Preview/Code/规范三视图、元素点选批注、CSS 变量调参、重置数据、导出）。
- `assets/vendor/` → `_vendor/`：离线运行时资产（`tailwindcss.js`、`lucide.min.js`、`chart.umd.min.js`、`artifact-sdk.js`）。
- `assets/template-*.html` → `_templates/*.html`：五类模板（`wireframe`、`hifi`、`component`、`doc`、`slides`）。
- `assets/project-design.md` / `project-prototypes.md`：新建项目待填上下文，不随库升级批量补入旧项目。
- `SKILL.md`、`README.playground.md` 与 `references/*.md`：代理规则、复制到库根的用户说明与按需参考。

**架构边界坚持**：保持纯标准库、零前端打包构建、零公网 CDN 依赖、无数据库与无账户系统；如需演进为全栈生产项目，须另行规划项目工程而非改造本技能。

## 2. 代理加载与刷新

- `SKILL_DIR` 取当前代理实际加载的 `SKILL.md` 所在目录，不写死特定安装路径；技能目录自身支持经可信软链安装，但不据此放宽用户原型库的软链拒绝策略。
- Pi 可用 `/skill:ui-prototype` 加载、`/reload` 刷新；其他代理按各自技能发现机制刷新。
- `README.playground.md` 会同步为原型库根的 `README.md`，保持面向库用户，不写入特定代理的安装步骤。

## 3. 安全与兼容边界

### 文件系统与并发边界
- 面向 macOS / Linux（POSIX），基于 `dir_fd`、`O_NOFOLLOW` 逐层打开目录，祖先目录以 `O_SEARCH`/`O_PATH` 遍历、仅库根以 `O_RDONLY` 打开；拒绝空/纯空白库路径、包含 `..` 及一切库内符号链接（仅豁免 macOS 系统别名 `/var`、`/tmp`、`/etc` → `/private/*`）。
- 新作品排他创建（`O_CREAT | O_EXCL | O_NOFOLLOW`）；JSON、元信息/调参写回、缩略图与库壳更新采用同目录临时文件 + `fsync` + `os.replace` 原子替换；归档使用同目录安全重命名（拒绝覆盖已有目标）。
- 索引同步（`sync`）与批注写入（`mutate_comments`）均对库根目录独立打开描述符并加 POSIX `flock` 互斥锁，关闭即释放、不遗留锁文件；跨文件操作非整库事务，创建遇“部分成功”时保留已落盘文件并输出精确 `sync.py` 恢复命令。
- 损坏的 `.project.json` 在扫描时警告并回退项目 ID、在修改该项目时拒绝覆盖；损坏的 `.comments.json` 在读取时警告回退空列表。
- HTML 元信息来自真实 `<html>` / `<head>` 静态解析（忽略注释、`<template>`、`<svg>`、`<math>` 与 `<body>`），不执行页面脚本。

### 本地服务与同源写 API 护栏（`serve.py`）
- 仅监听 `127.0.0.1`，严格校验唯一 `Host`（`127.0.0.1:<port>` 或 `localhost:<port>`）防 DNS 重绑定，拦截 `Sec-Fetch-Site: cross-site`。
- 静态白名单仅开放 `index.html`、`viewer.html`、`registry.json`、`_templates/*.html`、`_vendor/*`（限 `.js/.css/.woff2/.md`）、`_thumbs/<pid>/<file>.png`、`projects/<pid>/*.html`、`projects/<pid>/_templates/*.html`、`projects/<pid>/assets/*`（限常见静态资源后缀）；禁止目录列表、一切隐藏文件（如 `.project.json`、`.comments.json`）、库根 `README.md` 与 `_backups/` 经静态路径直接访问。
- 写 API 仅开放 `POST /api/*`（其他路径 POST 或其他写方法一律 `501`），强制要求自定义请求头 `X-UI-Prototype-Client: 1` 与 ≤ 256KB JSON 对象体，杜绝跨站简单请求或表单盲打。
- 已确认稿兜底保护：派生新版本重置 `data-status="draft"`；`/api/tokens` 写回 `confirmed` 稿件时强制派生下一 `-vN.html`；`/api/archive` 非破坏性重命名为 `_archived-<UTC>-<file>`。

## 4. 预览策略与双级缩略图模型

- `serve.py` 统一返回严格响应头：`Content-Security-Policy`（`default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; frame-src 'self'; frame-ancestors 'self'; form-action 'none'; object-src 'none'; base-uri 'none'; worker-src 'none'; manifest-src 'none'`）、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`Cross-Origin-Resource-Policy: same-origin`、`Cross-Origin-Opener-Policy: same-origin`、`X-Frame-Options: SAMEORIGIN`、`Cache-Control: no-store`。零外部网络放行，同时完整支持同源 `/_vendor/*`、工作台 iframe 预览与 SSE。
- **双级缩略图**：
  1. 开启自动缩略图时，单后台线程按防抖队列调用 `thumbs.py` 以无头 Chromium 渲染本机回环页，原子写入 `_thumbs/<pid>/<file>.png`（比对源码 `mtime` 增量更新）并广播更新；
  2. 无本机无头浏览器、`--no-thumbs` 或缩略图尚未生成时，画廊自动回退空 `sandbox=""` + 禁脚本/禁外联 CSP 的 `srcdoc` 静态预览（绝不放宽 `allow-same-origin` 或 `allow-scripts`）。
- 工作台与新标签裸页允许运行本地脚本交互，因此仍须仅打开可信作品；不要把本地服务改绑定为全网卡 `0.0.0.0`。

## 5. 更新现有库（含升级至 `v1.0.0`）

从旧版本（如 `0.3.x`）升级已有库时，默认 `update-library.py` 会刷新 `index.html`、`README.md`，新增 `viewer.html`、`_vendor/*` 与缺失的 `_templates/slides.html`，**保留全部现有作品、项目上下文与已有定制模板**，且默认不生成备份。

建议流程：
1. 核查 `_templates/` 是否存在用户定制模板，不凭文件名臆断可覆盖。
2. 记录关键作品与 `.project.json` 的 hash，便于升级后核验未受影响。
3. 显式传入目标库绝对路径运行 `--dry-run` 查看变更计划。
4. 执行更新；仅在用户明确授权时按需追加 `--refresh-templates`（覆盖五个库级模板，不影响项目专属模板）或 `--backup`（先备份被替换项到 `_backups/<UTC时间戳-随机后缀>/`，备份失败绝不覆写原文件）。
5. 显式运行 `sync.py` 刷新 `registry.json`（补齐 `category`、`status`、`group`、`version`、`viewerUrl`、`openComments` 等字段），并在浏览器核查画廊与工作台。
6. 比对原文件 hash 并报告结果及未验证项；已有历史备份不自动删除。

```bash
SKILL_DIR="<当前技能绝对目录>"
LIBRARY="<本次授权维护的原型库绝对目录>"

python3 "$SKILL_DIR/scripts/update-library.py" "$LIBRARY" --dry-run
python3 "$SKILL_DIR/scripts/update-library.py" "$LIBRARY"
python3 "$SKILL_DIR/scripts/sync.py" "$LIBRARY"

# 明确需要刷新库级五模板（不自动备份）：
python3 "$SKILL_DIR/scripts/update-library.py" "$LIBRARY" --refresh-templates
# 明确需要备份被替换文件：
python3 "$SKILL_DIR/scripts/update-library.py" "$LIBRARY" --backup
```

旧作品不会自动套用新模板或自动引入 `_vendor/`，按需逐稿迭代即可。

## 6. 索引字段与前端状态

- `registry.json` 是派生索引，包含 `generated`、`libraryId`（规范库根路径的 24 位 SHA-256 摘要，不存绝对路径）、`projects` 与 `artifacts`（兼容旧字段，新增 `category`、`status`、`group`、`version`、`viewerUrl`、`thumbUrl`、`openComments`）。
- 画廊通过 URL 查询参数 `project`、`category`、`q`、`view`、`sort`、`fold` 持久化筛选与视图状态并支持 `popstate` 恢复；失效参数自动回退且保留无关查询参数。
- 本地打开记录按 `libraryId` 存于当前浏览器 `localStorage`，用于“最近活跃”排序；移动库路径会改变 `libraryId`，不要将其当作多设备同步或访问审计。
