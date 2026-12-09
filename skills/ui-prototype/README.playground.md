# 本地原型与 Artifacts 工作台

这里是类似 Claude Artifacts 的本地单文件 HTML 创作工作台与原型库（纯 Python 3.10+ 标准库 + 零构建 + 100% 离线运行时）。各项目独立归档，画廊（`index.html`）提供三大类检索与版本族折叠，点击卡片进入统一工作台（`viewer.html`）实时预览、批注、调参与导出。

## 目录结构

```text
index.html                 画廊首页（按项目/大类筛选、搜索、版本族折叠与新建）
viewer.html                统一工作台（多视口、对比、源码/规范、批注、调参、导出）
registry.json              派生索引，不手改（serve.py 运行时自动同步）
_vendor/                   离线运行时（tailwindcss / lucide / chart / artifact-sdk）
_templates/                库级五类默认模板（wireframe / hifi / component / doc / slides）
_thumbs/                   可选：本机无头浏览器生成的真实 PNG 缩略图（<pid>/<file>.png）
projects/
  <项目id>/
    .project.json          name、desc 等项目元信息
    .comments.json         「指哪改哪」元素视觉批注（open / resolved）
    DESIGN.md              设计基线与规范（可在工作台「规范」视图阅读）
    PROTOTYPES.md          迭代记录、版本关系、确认稿与交付摘要
    _templates/            可选：覆盖库级模板
    assets/                可选：项目私有静态资源（图片/SVG/CSS/JS/JSON）
    *.html                 作品（支持 -vN.html 版本族；_archived-* 为归档稿）
_backups/                  可选：仅显式 --backup 升级时生成，预览服务不公开
```

## 双模式协作与批注闭环

- **极速直出（默认）**：需求大意清晰或说明“直接画 / 先出一版”时，Agent 读取项目规范后直接产出高质量 v1 并给出工作台预览地址，马上就能看效果。
- **严谨确认（按需）**：需求有关键阻塞歧义、多页大改、触及已确认稿（`data-status="confirmed"`）或你明确要求先对齐时，Agent 会先给确认要点等待拍板；修改已确认稿会另存为下一 `-vN.html` 版本，保留历史定稿。画廊「新建作品」弹窗也可勾选“需要先对齐需求确认单”。
- **「指哪改哪」元素批注**：在工作台点开「批注」抽屉 → 开启元素点选 → 点击画面中任意元素写下修改意见（自动写入 `projects/<pid>/.comments.json`）→ 点「复制批注指令给 Agent」或直接说“按批注改”。Agent 改完并标记 `resolved` 后，工作台自动热刷新。

## 库根读取规则

优先级：**命令行显式路径 → 环境变量 `UI_PROTOTYPE_ROOT` → `~/artifacts`**。变量未设置或为空才回退；传空字符串、纯空白或不可用路径直接报错，不悄悄换库或落到当前目录。支持 `~` 展开，建议设置绝对路径。

```bash
export UI_PROTOTYPE_ROOT="$HOME/artifacts"
```

初始化、同步、升级和预览可省略库路径；新建项目/作品保留必填库位置参数，传入 `LIBRARY="${UI_PROTOTYPE_ROOT:-$HOME/artifacts}"` 即可。`sync.py` 不默认使用当前目录，也不会自动修改 shell 配置或搬迁旧库。

## 常用命令

先将 `SKILL_DIR` 设为当前代理加载的 `ui-prototype` 技能绝对目录，`LIBRARY` 设为本库绝对路径：

```bash
SKILL_DIR="<实际技能目录>"
LIBRARY="<本库绝对路径>"

# 启动本地工作台（默认仅绑 127.0.0.1，开启 1 秒自动监听热刷新与后台 PNG 缩略图）
python3 "$SKILL_DIR/scripts/serve.py" "$LIBRARY" --port 4321
# 可选开关：--port 0 自动选端口；--no-watch 关闭监听；--no-thumbs 关闭自动缩略图

# 创建项目与作品（支持 wireframe / hifi / component / doc / slides）
bash "$SKILL_DIR/scripts/new-project.sh" "$LIBRARY" nebula "Nebula"
bash "$SKILL_DIR/scripts/new-artifact.sh" "$LIBRARY" nebula hifi "设置页改版" "20261204-settings-v2.html"

# serve.py 监听中会自动同步；未启服务时可手动刷新索引
python3 "$SKILL_DIR/scripts/sync.py" "$LIBRARY"
```

创建若提示“部分成功”，文件已保留；修复原因后只跑 `sync.py`，不要重复新建。端口占用时换端口或用 `--port 0`，不要终止陌生进程；不要把 home、代码仓库或密钥目录作为服务根。

## 3 大类别 × 5 种作品与离线运行时

| 类别 | `data-kind` | 用途 |
|---|---|---|
| **Design** | `hifi` / `wireframe` / `component` | 高保真交互稿、中性灰阶低保真线稿、独立组件标本 |
| **Docs** | `doc` | 方案设计、页面评审、PRD 与对比报告 |
| **Slides** | `slides` | 可交互单文件 HTML 演示文稿（键盘翻页、全览网格、打印导出 PDF） |

模板按 `项目/_templates` → `库/_templates` → `技能/assets` 选择。所有作品均可零公网依赖直接引用库内 `_vendor/`：

- `/_vendor/tailwindcss.js`（Tailwind CSS v4 运行时）
- `/_vendor/lucide.min.js`（Lucide SVG 图标）
- `/_vendor/chart.umd.min.js`（Chart.js v4 图表）
- `/_vendor/artifact-sdk.js`（`window.ArtifactStorage` 本地隔离演示数据与一键重置；`window.ArtifactControls` 实时 CSS 变量调参协议）

## 元信息与版本族

```html
<html lang="zh-CN" data-kind="hifi" data-status="draft" data-pinned="true">
<head>
  <title>设置页改版</title>
  <meta name="description" content="通知设置与主题切换；演示数据仅存本地浏览器">
```

- `data-status`：`draft`（草稿，默认）、`review`（待评审）、`confirmed`（已确认）。
- 版本族：文件名带 `-vN.html`（如 `20261204-settings-v1.html` / `v2.html`）或显式声明 `data-group` / `data-version` 时，画廊默认折叠展示最新版，工作台自动聚合版本切换与双栏对比。
- 以下划线或点开头的文件（如 `_draft.html`、归档后的 `_archived-*.html`）不进画廊（非权限控制）。

## 工作台与画廊边界

- **画廊（`index.html`）**：支持顶部 Docs / Slides / Design 一键新建草稿或复制提示词、项目/大类/关键词/排序筛选、历史版本折叠/展开、快捷置顶与归档；筛选与视图状态保存在 URL（勿在搜索词输入敏感信息）。缩略图优先展示 `_thumbs/` 真实 PNG，无本机无头浏览器时自动回退严格禁脚本空 `sandbox` `srcdoc` 静态预览。
- **工作台（`viewer.html`）**：支持在线改标题/切状态/置顶、版本切换与双栏对比、一键派生 `-vN` 新版本、视口切换（自适应/`1280`/`768`/`375`）、预览/源码/项目规范三视图、实时 CSS 变量调参写回（已确认稿自动另存新版）、一键重置本地演示数据、导出（打印 PDF、高清 PNG 截图、内联 `_vendor/` 的独立单文件 HTML、新标签裸页）。
- **本地安全边界**：`serve.py` 仅监听 `127.0.0.1`，校验 `Host` 与跨站请求，写 API（`/api/*`）强制校验同源与 `X-UI-Prototype-Client: 1` 头；静态服务禁止外网资源加载与表单提交，不暴露隐藏文件与 `_backups/`。请勿在原型中写入密钥、真实客户数据或生产接口。

## 更新库壳与离线运行时

```bash
python3 "$SKILL_DIR/scripts/update-library.py" "$LIBRARY" --dry-run
python3 "$SKILL_DIR/scripts/update-library.py" "$LIBRARY"
```

更新会刷新 `index.html`、`viewer.html`、`README.md` 与 `_vendor/`，并补齐缺失模板（如旧库补 `slides.html`），保留所有作品、项目上下文与已有定制模板；默认不生成备份。需要替换库级模板时显式追加 `--refresh-templates`，需要备份时显式追加 `--backup`（备份到 `_backups/` 且不自动清理）。
