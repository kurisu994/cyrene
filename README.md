# Cyrene

[![CI](https://github.com/kurisu994/cyrene/actions/workflows/ci.yml/badge.svg)](https://github.com/kurisu994/cyrene/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

面向 [Agent Skills](https://agentskills.io/) 生态的自研技能合集仓库，兼容 `npx skills add` 与 Claude Code、Codex、OpenCode、Antigravity、Gemini CLI 等主流 Agent 的技能发现规范。仓库内每个技能均自包含、无私有路径依赖，并由 CI 自动执行回归测试与语法检查。

## 技能清单

| 技能 | 定位 | 核心特性 | 文档入口 |
| --- | --- | --- | --- |
| `ui-prototype` (`v1.0.0`) | 本地单文件 HTML 原型与 Artifacts 创作工作台 | 100% 离线运行时（`_vendor/`）、五类模板（Design / Docs / Slides）、实时 SSE 热刷新、多视口与版本对比、元素点选批注、CSS 变量实时调参写回 | [SKILL.md](skills/ui-prototype/SKILL.md) |
| `memory-bank-generation` | 项目记忆银行（`/memory-bank/`）生成、维护与迁移 | 四层防冲突结构、内置完整方法论、四平台路径触发自动注入 Hook（零外部依赖）、旧版 6 枢纽无损迁移与校验 | [SKILL.md](skills/memory-bank-generation/SKILL.md) |

## 快速安装

### 方式一：使用 `skills` CLI（推荐）

```bash
# 查看本仓库可安装的技能列表
npx skills add kurisu994/cyrene --list

# 按需安装单个技能
npx skills add kurisu994/cyrene --skill ui-prototype
npx skills add kurisu994/cyrene --skill memory-bank-generation
```

### 方式二：手动克隆并软链（适合多 Agent 共享单一真相源）

```bash
git clone https://github.com/kurisu994/cyrene.git
mkdir -p ~/.agents/skills
ln -s "$(pwd)/cyrene/skills/ui-prototype" ~/.agents/skills/ui-prototype
ln -s "$(pwd)/cyrene/skills/memory-bank-generation" ~/.agents/skills/memory-bank-generation
```

> 若使用 Claude Code / Codex / Gemini CLI / Pi 等代理，可将对应工具的技能目录指向 `~/.agents/skills/<skill-name>`，此后只需 `git pull` 即可全机同步更新。

## 技能简介

### 1. `ui-prototype`

将产品原型、组件标本、可视化方案文档与交互演示文稿产出为**零构建、100% 离线、单文件 HTML**，并归档到统一的本地工作台：

- **双模式工作流**：需求明确时极速直出并持续小步迭代；涉及关键歧义、多页大改或修改已确认稿（`data-status="confirmed"`）时先确认且强制派生新 `-vN.html` 版本。
- **内置离线运行时**：预置 Tailwind CSS v4、Lucide 图标、Chart.js v4 及零依赖 `artifact-sdk.js`（本地隔离演示存储与 CSS 变量调参协议），不依赖公网 CDN。
- **本地工作台（`serve.py` + `viewer.html`）**：仅监听 `127.0.0.1` 并做严格路径/跨站校验；提供画廊真实缩略图、SSE 热刷新、桌面/平板/手机多视口、双栏版本对比、Preview/Code/规范三视图、元素点选批注以及 PDF/PNG/独立单文件 HTML 导出。

#### 画廊与工作台预览

![ui-prototype 画廊视图](docs/images/ui-prototype-gallery.png)

![ui-prototype 工作台视图](docs/images/ui-prototype-viewer.png)

### 2. `memory-bank-generation`

为团队项目搭建、增量更新或迁移 `/memory-bank/` 长期记忆体系：

- **四层防冲突设计**：按「变更频率 × 归属」拆分为共识层（`00-project.md` / `1X-*.md`）、任务层（`active/<branch>.md`）、个人层（`journal/<dev>.md`，配合 `.gitattributes` `merge=union` 只追加）与归档层（`archive/YYYY-MM/`）。
- **路径触发自动注入**：通过 `paths:` frontmatter 与单一 Python 引擎，在读写命中源码时自动把对应领域规范注入上下文，原生支持 Claude Code、Codex、OpenCode 与 Antigravity，且零 npm / 第三方 Python 依赖。
- **自包含方法论与旧版迁移**：完整方法论内置于 [references/methodology.md](skills/memory-bank-generation/references/methodology.md)；提供 `scripts/install_hook.py` 幂等安装脚本与 `scripts/migrate_legacy.py` 旧版 6 枢纽搬运及技术标识符零丢失校验脚本。

## 本地验证与测试

仓库配置了 GitHub Actions（[.github/workflows/ci.yml](.github/workflows/ci.yml)），本地也可直接运行同样检查：

```bash
# 1. ui-prototype 回归测试（79 项 Python 标准库测试）
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s skills/ui-prototype/tests -p 'test_scripts.py' -q

# 2. Shell 与 JS 语法检查
bash -n skills/ui-prototype/scripts/*.sh
node --check \
  skills/ui-prototype/scripts/check-page.js \
  skills/ui-prototype/assets/vendor/artifact-sdk.js \
  skills/ui-prototype/tests/browser-smoke.js \
  skills/ui-prototype/tests/qa-regressions.js \
  skills/ui-prototype/tests/gallery-regressions.js \
  skills/memory-bank-generation/assets/opencode-inject-memory-bank.js
```

## 开源协议

本仓库采用 [MIT License](LICENSE)。

`ui-prototype` 内置的离线前端依赖许可证详情见 [skills/ui-prototype/assets/vendor/LICENSES.md](skills/ui-prototype/assets/vendor/LICENSES.md)（均为 MIT / ISC 兼容协议）。
