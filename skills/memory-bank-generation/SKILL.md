---
name: memory-bank-generation
description: 当用户要求生成、更新或迁移项目的 `/memory-bank/` 时使用，典型说法有「生成记忆银行」「更新记忆银行」「迁移记忆银行」「update memory-bank」。遵循四层结构（共识层 / 任务层 / 个人层 / 归档层）、paths 路径触发注入、体量预算与多人协作防冲突约定，并负责安装注入 hook。
argument-hint: "[repo-path] [init|update|migrate]"
disable-model-invocation: false
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Edit
  - Grep
  - Glob
  - Bash
---

# Memory Bank 生成与迁移

完整方法论（分层原理、写入门槛、个人日志归属、paths 注入、体量预算、命名约定）在
[references/methodology.md](references/methodology.md)，**写入前必须回读该文件**。本 skill 负责执行流程。

配套脚本（相对本 skill 目录）：

| 脚本 | 用途 |
|---|---|
| `scripts/install_hook.py <项目> [--platforms ...] [--skeleton]` | 安装注入 hook、幂等合并各平台配置、配 `.gitattributes` |
| `scripts/migrate_legacy.py <项目> --plan\|--apply\|--verify` | 旧版 6 枢纽 → 新版四层的机械搬运与事实零丢失校验 |
| `assets/inject-memory-bank.py` | hook 本体（Python），由 install_hook.py 复制，不要手工改目标项目里的副本 |
| `assets/opencode-inject-memory-bank.js` | OpenCode 插件适配层，同上 |

## 平台支持

**目前支持四个平台的路径触发注入**，其余平台受限于自身事件机制无法实现：

| 平台 | 支持 | 机制 | 说明 |
|---|---|---|---|
| Claude Code | ✅ | `.claude/settings.json` + PostToolUse | 事后注入，能力最完整，不打断操作 |
| Codex | ✅ | `.codex/hooks.json` + PreToolUse | 先拒一次再放行；支持 `apply_patch` |
| OpenCode | ✅ | `.opencode/plugins/*.js` 调 Python | 同上，靠抛工具错误把规范带给模型；插件只用 node 内置模块，零 npm 依赖 |
| Antigravity | ✅ | `.agents/hooks.json` + PostToolUse 暂存 / PreInvocation 注入 | 不打断操作，支持读/写文件触发；不支持 `/compact` 自动重置 |
| Pi | ❌ | — | 扩展只走 systemPrompt / 会话级注入，工具事件（`tool_result`）只能返回 `{isError}`，无法回传上下文 |
| Grok | ❌ | — | 无 hook 机制，纯 pull-based，只有 agents / commands |
| Cursor | ❌ | — | 有 `hooks.json`，但没有路径触发注入的实现 |

**不要因为某平台缺 hook 就从别的平台拷文件过去**，先确认它是否支持对应事件。

Codex 与 OpenCode 的 PreToolUse 是「先拒一次」模式：命中规范时拒绝本次工具调用、把规范随错误
返回给模型，模型重试同一次调用时因去重不再触发，操作正常执行。这与「每份规范每会话只注入一次」
的去重机制自洽，不会死循环。

## 三种模式

先判断属于哪种，再执行对应流程：

- **init** — 项目没有 `memory-bank/`，从零建立
- **update** — 已有新版四层结构，增量刷新
- **migrate** — 存在旧版 6 枢纽（`projectbrief.md` / `activeContext.md` / `progress.md` 等），迁移到四层

判断方式：`ls <项目>/memory-bank/` 看有没有 `projectbrief.md`（旧版特征）或 `journal/`（新版特征）。

不要用于：更新助手自身的全局记忆；只写 `AGENTS.md`；纯讲解类任务。

## 模式一：init（新项目初始化）

1. **采集仓库事实**。读 `README.md`、`AGENTS.md`、依赖清单（`package.json` / `Cargo.toml` /
   `pom.xml` / `go.mod`）、主配置与入口文件、目录结构、最近 `git log`。
   用 `rg`/`fd` 定位模块归属，不要线性通读大目录树。文档与代码冲突时**以代码为准**。

2. **按领域划分规范文件**。先看清项目的实际分层（Java 多模块、前后端分离、单体各不相同），
   再定 `1X-*.md` 的切分维度。**切分维度就是 `paths` 的维度**——如果两份规范的 paths
   会完全相同，说明它们该合并。

3. **写 frontmatter**。每份 `1X-*.md` 必须有 `name` / `description` / `paths`。
   写 `paths` 前用 `fd`/`rg` 确认 glob 在项目里真实存在对应代码，**不要凭空猜模块名**。

4. **核对体量**。每份写完用 `wc -m` 检查，超 9,000 字符就按领域继续拆。

5. **安装 hook**。先看项目里有哪些平台目录（`.claude` / `.codex` / `.opencode` / `.agents`），按实际存在的装：
   ```bash
   python3 <skill目录>/scripts/install_hook.py <项目根目录> --platforms=claude,codex,opencode,antigravity --skeleton
   ```
   幂等，重复运行安全；各平台配置里的用户字段会被保留。不传 `--platforms` 时只装 Claude Code；`antigravity` 支持简写别名 `agy`。
   传入 `pi` / `grok` / `cursor` 会跳过并说明原因（见上方平台支持表）。
   四个平台都零 npm 依赖，装完即用。

6. **生成 README.md**。索引 + 路径映射表 + 四层写入约定 + 「写入门槛」 + 「个人日志归属」（正文从 `references/methodology.md` 搬，不要缩写成「只追加」一句）。
   README 应写明：本文缺失相关条款或与项目入口冲突时，回查全局规范或 `memory-bank-generation` 技能内置的 `references/methodology.md`。
   **映射表从各文件 frontmatter 实际抽取**，不要手写（手写必然和真实配置脱节）：
   ```bash
   python3 -c "
   import sys,pathlib,re
   for md in sorted(pathlib.Path('memory-bank').glob('*.md')):
       t=md.read_text(encoding='utf-8')
       if not t.startswith('---'): continue
       fm=t[3:t.find(chr(10)+'---',3)]
       d=re.search(r'^description:\s*(.+)$',fm,re.M)
       p=re.findall(r'^\s*-\s*[\"\']?([^\"\'\n]+)[\"\']?\s*$',fm,re.M)
       if p: print(f\"| \`{md.name}\` | {d.group(1) if d else ''} | {' '.join('\`'+x+'\`' for x in p)} |\")
   "
   ```

7. **验证注入**。模拟 hook 输入，确认碰不同代码路径时注入的规范符合预期：
   ```bash
   # Claude Code
   R=$(pwd); printf '{"tool_name":"Read","tool_input":{"file_path":"%s/<某源码文件>"},"cwd":"%s","session_id":"t","hook_event_name":"PostToolUse"}' "$R" "$R" \
     | python3 .claude/hooks/inject-memory-bank.py

   # Antigravity（先 PostToolUse 暂存，再 PreInvocation 取出 injectSteps）
   R=$(pwd); printf '{"hookEventName":"PostToolUse","conversationId":"t","cwd":"%s","toolCall":{"id":"1","name":"read_file","args":{"Path":"%s/<某源码文件>"}}}' "$R" "$R" \
     | python3 .agents/hooks/inject-memory-bank.py
   R=$(pwd); printf '{"hookEventName":"PreInvocation","conversationId":"t","cwd":"%s"}' "$R" \
     | python3 .agents/hooks/inject-memory-bank.py
   ```
   有输出（Antigravity 的 `PreInvocation` 输出含 `injectSteps`）且命中的规范符合直觉 = 成功；无输出或仅 `{}` 说明 paths 没匹配上，回查 glob。

8. **更新 `AGENTS.md`**，加一段指向 `memory-bank/README.md`，说明四层结构，不复制细节。收尾按写入门槛判断，**禁止**写「每次最终回复前必须追加一条会话流水」。

## 模式二：update（增量刷新）

- 不要盲目重新生成。只改真正变化的部分。
- 新增规范文件时：加 `paths` frontmatter、在 README 映射表补一行、`wc -m` 核对体量。
  hook 按 frontmatter 自动发现，**无需改动 hook 或 settings.json**。
- 改了规范内容后无需做什么，hook 检测到内容哈希变化会自动重新注入。
- 若项目还没装 hook（早期手工建的记忆银行），补跑 `install_hook.py`。
- 检查 `README.md` 是否含「写入门槛」和「个人日志归属」。缺失、过时或与项目 `AGENTS.md` 冲突时，从 `references/methodology.md` 回填对应章节，不要整份重写，不要改他人 `journal/`。
- 检查项目 `AGENTS.md` 的记忆银行段落：收尾应按门槛判断；若仍要求每轮追加流水，改为引用 README，不复制长文。

## 模式三：migrate（旧版 6 枢纽 → 新版四层）

**顺序不能乱**：先迁移，再删旧文件。脚本已经把这个顺序固化了。

1. **看清计划**（不改动任何东西）：
   ```bash
   python3 <skill目录>/scripts/migrate_legacy.py <项目> --plan
   ```
   输出每个旧枢纽的字符数、技术标识符数量和去向。

2. **机械搬运**：
   ```bash
   python3 <skill目录>/scripts/migrate_legacy.py <项目> --apply
   ```
   脚本会：建四层骨架、`activeContext.md` → `active/current.md`、
   `progress.md` → `archive/<月>/progress-legacy.md`、旧归档按月分目录、
   6 个旧枢纽暂存到 `memory-bank/.legacy/`（**不删除**）。

3. **AI 完成语义部分**（脚本做不了）：
   - 读 `.legacy/projectbrief.md` + `productContext.md` → 合并成 `00-project.md`
   - 读 `.legacy/systemPatterns.md` + `techContext.md` → **按领域拆成若干 `1X-*.md`**，
     每份带精准 `paths`，单份 < 9,000 字符。这是迁移里工作量最大、最需要判断的一步。
   - 整理 `active/current.md` 为「目标 / 验收标准 / 备注」格式，按分支名重命名
   - 生成 `README.md`（同 init：必含写入门槛与个人日志归属）

4. **安装 hook**（旧版没有）：`python3 <skill目录>/scripts/install_hook.py <项目>`

5. **校验事实零丢失**：
   ```bash
   python3 <skill目录>/scripts/migrate_legacy.py <项目> --verify
   ```
   逐个核对旧文件里反引号包裹的技术标识符是否都在新结构中。**通过之前不要删 `.legacy/`**。

6. **清理**：verify 通过后删除 `memory-bank/.legacy/`，再扫悬空引用：
   ```bash
   rg -l 'memory-bank/(projectbrief|productContext|systemPatterns|techContext|activeContext|progress)'
   ```
   文档里指向旧文件的链接要更新。

## 通用要求

1. **事实优先**。所有版本号、命令、配置值、枚举必须从真实文件提取，不猜测。
   文档与代码冲突时跟随代码，并把偏差作为问题指出来。
2. **paths 必须实测**。写完用 hook 模拟输入验证能命中，不要只靠肉眼看 glob 对不对。
3. **体量用 `wc -m` 数字符**，不是行数——注入预算按字符算，CJK 一个字算一个字符。
4. **不要生成汇总表入库**。"当前活跃任务一览"这类派生数据必冲突且冲突无信息量。
5. 纯文档任务不要默认跑完整测试或构建。事实够用就停止探索。
6. **写个人日志前核实身份**。按全局规范的「个人日志归属」执行；不能根据已有 journal 文件名猜测当前用户。无本人文件则新建；身份冲突先查证。

## 常见问题与修正

- **现象**：规范文件写好了但从来没被自动注入。
  - 原因：缺 `paths` frontmatter，或 glob 写错（如漏了 `**`、模块名拼错）。
  - 修正：用 hook 模拟输入实测；`fd` 确认路径真实存在。不带 `paths` 的文件永远不会注入。

- **现象**：某份规范注入后内容不全，后半截像被砍掉。
  - 原因：超过单份 9,400 字符上限被截断。
  - 修正：按领域拆分，不要靠截断兜底。拆完 `wc -m` 逐个核对。

- **现象**：几份规范的 paths 完全一样。
  - 原因：拆分维度选错了，按篇幅而非按代码位置拆的。
  - 修正：要么合并成一份，要么换成按代码位置的维度重拆。

- **现象**：多人协作时 journal 天天冲突。
  - 原因：改了历史条目，或没配 `.gitattributes` 的 `merge=union`。
  - 修正：journal 只追加、每段结尾留空行；跑 `install_hook.py` 补 gitattributes 规则。

- **现象**：把已有 `journal/<dev>.md` 文件名当成当前用户，写进他人日志。
  - 原因：未核对当前仓库有效 Git 身份与文件内记载的归属。
  - 修正：按全局规范查 `git var GIT_AUTHOR_IDENT` 与 `git config --show-origin`；无本人文件则新建；冲突先查证。误写只撤本任务自己加入的内容，不重写他人历史。

- **现象**：迁移后发现某些技术细节丢了。
  - 原因：合并/拆分时当作"冗余"删掉了。
  - 修正：跑 `--verify`；`.legacy/` 在 verify 通过前不要删，随时可回查。

- **现象**：文档里的链接指向已删除的旧枢纽文件。
  - 原因：迁移时只改了 `memory-bank/` 内部，没扫全项目引用。
  - 修正：`rg -l 'memory-bank/(projectbrief|activeContext|progress)'` 逐个更新。

## 验收清单

1. `README.md` 存在，路径映射表与各文件 frontmatter 实际一致（抽取生成而非手写）。
2. 每份 `1X-*.md` 都有 `paths`，且经过 hook 模拟输入实测能命中。
3. 每份规范 `wc -m` < 9,000 字符。
4. 目标平台 hook 已安装（如 Claude Code 的 `.claude/hooks/inject-memory-bank.py` + `.claude/settings.json`、Antigravity 的 `.agents/hooks/inject-memory-bank.py` + `.agents/hooks.json` 等），且用户原有字段完好。
5. `.gitattributes` 有 `memory-bank/journal/*.md merge=union`。
6. `AGENTS.md` 有一段指向 `memory-bank/README.md`，收尾按门槛判断，不要求每轮追加流水。
7. `README.md` 含「写入门槛」与「个人日志归属」；本轮若写了个人日志，已按归属规则核实身份且未改他人历史。
8. 迁移场景：`--verify` 通过，`.legacy/` 已删除，全项目无指向旧枢纽的悬空引用。
9. 涉及提交时，`git diff --cached --stat` 与预期范围一致。
