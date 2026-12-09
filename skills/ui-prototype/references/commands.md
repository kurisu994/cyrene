# 命令、元信息、离线运行时与本地 API 速查

进入创建、同步、预览或调试工作台环节时读取本页；工作流边界以 [SKILL.md](../SKILL.md) 为准。

## 1. 路径定位

`SKILL_DIR` 为当前代理实际加载的 `ui-prototype/SKILL.md` 所在目录；`LIBRARY` 为本次目标原型库绝对路径。

```bash
SKILL_DIR="<当前技能绝对目录>"
LIBRARY="${UI_PROTOTYPE_ROOT:-$HOME/artifacts}"
```

- 库根解析优先级：**显式传入路径 → `UI_PROTOTYPE_ROOT` → `~/artifacts`**。未设置或空串才回退；纯空白或坏路径直接报错，不落回当前工作目录。
- `init`、`sync`、`update`、`serve` 允许省略库路径；`new-project.sh`、`new-artifact.sh` 保留必填库路径位置参数，避免与项目 ID 混淆。维护已有库时始终显式传入目标库绝对路径。

## 2. 初始化、创建与文件约定

```bash
# 幂等初始化：补齐 index.html、viewer.html、README.md、_vendor/*、五类 _templates/* 与 registry.json
bash "$SKILL_DIR/scripts/init-playground.sh" "$LIBRARY"

# 新建项目（新目录自带 DESIGN.md 与 PROTOTYPES.md 待填模板；已有项目仅更新显示名）
bash "$SKILL_DIR/scripts/new-project.sh" "$LIBRARY" nebula "Nebula"

# 新建作品（拒绝覆盖已有文件；kind 支持 wireframe / hifi / component / doc / slides）
bash "$SKILL_DIR/scripts/new-artifact.sh" "$LIBRARY" nebula hifi "设置页改版" "20261204-settings-v1.html"
```

也可直接调用统一 Python 入口：`python3 "$SKILL_DIR/scripts/library.py" <init|sync|update|project|artifact> ...`。

- **项目 ID**：首字符为字母或数字，仅含 `A-Za-z0-9_-`，不能为保留值 `all`（忽略大小写）。
- **文件名**：只传 `.html` basename，不含路径分隔符，不能以 `.` 或 `-` 开头。建议 `YYYYMMDD-主题-vN.html`；省略时自动生成 `YYYYMMDD-<kind>-N.html`。
- **模板优先级**：`projects/<pid>/_templates/<kind>.html` → `_templates/<kind>.html` → `技能/assets/template-<kind>.html`。脚手架只改 `<title>` 与 `data-kind`，正文须按需求重写。
- **项目静态资源**：项目私有图片/图标/JSON 可放 `projects/<pid>/assets/`（服务白名单支持 `.svg/.png/.jpg/.jpeg/.webp/.gif/.css/.js/.json`）。

## 3. HTML 元信息与版本族

```html
<!DOCTYPE html>
<html lang="zh-CN" data-kind="hifi" data-status="draft" data-pinned="true" data-group="settings" data-version="2">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>设置页改版</title>
  <meta name="description" content="资料与通知偏好设置；演示数据仅保存在本地浏览器">
```

| 属性 | 取值与行为 |
|---|---|
| `data-kind` | `wireframe` / `hifi` / `component`（归属 `design`）、`doc`（归属 `doc`）、`slides`（归属 `slides`）；未知值警告并回退 `hifi` |
| `data-status` | `draft`（草稿，默认）、`review`（待评审）、`confirmed`（已确认）；非法值回退 `draft` |
| `data-pinned` | `true` / `yes` / `1` 在画廊置顶（不代表已确认） |
| `data-group` / `data-version` | 可选显式版本族名称与正整数版本号；省略时自动解析 `YYYYMMDD-<group>-v<N>.html` 或 `<group>-v<N>.html` |

以 `_` 或 `.` 开头的 HTML（如 `_draft.html`、归档产生的 `_archived-<UTC>-<file>`）不进入 `registry.json` 与画廊（非权限控制）。

## 4. 离线运行时（`_vendor/`）与 `artifact-sdk.js`

`init` / `update` 自动将技能内 `assets/vendor/` 同步到 `<LIBRARY>/_vendor/`。作品按需使用同源绝对路径引入（零公网请求；使用工作台「导出独立单文件 HTML」时，`/api/bundle` 会自动把 `/_vendor/*.js` 与 `.css` 内联打包）：

```html
<script src="/_vendor/tailwindcss.js"></script>
<script src="/_vendor/lucide.min.js"></script>
<script src="/_vendor/chart.umd.min.js"></script>
<script src="/_vendor/artifact-sdk.js"></script>
```

### `window.ArtifactStorage`（本地隔离演示存储）
- 自动按 `ui-prototype:state:<project>:<slug>` 隔离命名空间（`<slug>` 优先取 `data-group`，其次取去掉 `-vN` 后的文件名），使同版本族或多页同组共享演示数据；`localStorage` 受限时优雅退化内存。
- 方法：`get(key, fallback = null)`、`set(key, value)`、`remove(key)`、`clear()`、`all()`、`subscribe(fn)`（返回取消订阅函数）；属性：`namespace`、`persistent`。
- 自动监听工作台发出的 `ui-prototype:reset-storage` 消息：点击顶栏「重置数据」即清空命名空间并刷新页面。

### `window.ArtifactControls`（实时 CSS 变量调参协议）
- 无需额外代码即可由工作台自动扫描首个 `<style>` `:root` 中的颜色与 `px`/`rem`/`em`/`%` 变量，生成取色器与滑块。
- 如需自定义中文标签、范围或步长，可在脚本中显式注册：
  ```js
  window.ArtifactControls?.define([
    { name: '--brand', label: '主品牌色', type: 'color' },
    { name: '--radius', label: '卡片圆角', type: 'range', min: 4, max: 24, step: 2, unit: 'px' },
  ]);
  ```
- 方法：`define(defs)`、`inspect(doc)`、`apply(tokens, doc)`、`reset(doc)`；自动响应工作台调参与还原消息。

## 5. 预览服务、自动监听与手动同步

```bash
# 启动工作台回环服务（stdout 首行打印实际监听 URL）
python3 "$SKILL_DIR/scripts/serve.py" "$LIBRARY" --port 4321

# 常用选项：
# --port 0       由系统分配临时端口
# --no-watch     禁用每 1 秒文件监听、自动 sync 与 SSE 热刷新
# --no-thumbs    禁用后台本机无头浏览器 PNG 缩略图抓取
```

- **直达地址**：画廊首页 `http://127.0.0.1:<port>/`，单稿工作台 `http://127.0.0.1:<port>/viewer.html?project=<pid>&file=<filename>`。
- **缩略图浏览器探测**：可选环境变量 `UI_PROTOTYPE_BROWSER` 指定本机 Chromium/Chrome 可执行路径；未设置时自动探测 Playwright headless shell 与常见系统 Chrome/Chromium/Edge，无可用浏览器时静默降级为画廊静态 `srcdoc` 预览。
- **索引同步与部分成功恢复**：`serve.py` 开启监听时修改 HTML 后约 1 秒自动同步 `registry.json` 并推送热刷新，日常无需手动跑 `sync.py`。未启动服务或需要显式重建索引时运行：
  ```bash
  python3 "$SKILL_DIR/scripts/sync.py" "$LIBRARY"
  ```
  若创建脚本返回“部分成功”，文件已安全落盘；修复报错原因后**只运行提示中的 `sync.py` 恢复命令**，不要重复新建。
- 端口占用时换端口或用 `--port 0`，绝不按端口终止陌生进程；切勿将 home、代码仓库或密钥目录作为服务根。

## 6. 工作台本地同源 API 速查

所有 API 仅监听 `127.0.0.1`，校验回环 `Host` 并阻止 `Sec-Fetch-Site: cross-site`；全部 `POST` 写端点还强制要求请求头 `X-UI-Prototype-Client: 1` 且 JSON 请求体 ≤ 256KB。

| 方法与路径 | 用途 |
|---|---|
| `GET /api/events` | SSE 实时刷新事件流（`?once=1` 发送首帧即断开，便于检测） |
| `GET /api/context?project=<pid>` | 读取项目的 `.project.json`、`DESIGN.md`、`PROTOTYPES.md`（供工作台「规范」视图） |
| `GET /api/comments?project=<pid>[&file=<f>]` | 读取项目或指定作品的视觉批注（`.comments.json`） |
| `GET /api/bundle?project=<pid>&file=<f>` | 将 `/_vendor/*` 内联后下载为独立单文件 HTML |
| `GET /api/screenshot?project=<pid>&file=<f>[&width=1280&height=960]` | 调用本机无头浏览器导出高清 PNG 截图（无浏览器时回退 `_thumbs/` 或返回 503） |
| `POST /api/artifact-meta` | 修改作品 `title`、`status`、`pinned`、`kind` 并自动同步 |
| `POST /api/artifacts` | 新建模板草稿，或传入 `baseFile` 派生下一 `-vN.html`（派生版自动重置为 `draft`） |
| `POST /api/archive` | 同目录原子重命名为 `_archived-<UTC>-<file>` 并同步 |
| `POST /api/comments` | `action`: `add` / `resolve` / `reopen` / `delete`，持库目录锁更新 `.comments.json` |
| `POST /api/tokens` | 将 `tokens` 写回首个 `<style>` 的 `:root`；`saveAsNewVersion: true` 或原稿 `confirmed` 时自动派生新 `-vN.html` 草稿 |

升级旧库、刷新模板与 `--backup` 操作见 [维护说明](maintenance.md)。
