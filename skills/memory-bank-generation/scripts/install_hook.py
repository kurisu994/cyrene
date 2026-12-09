#!/usr/bin/env python3
"""把 memory-bank 的路径触发注入 hook 安装到目标项目（支持多平台）。

全部操作幂等，重复运行不会产生重复配置，也不会覆盖用户已有字段。

用法：
    python3 install_hook.py <项目根目录> [--platforms claude,codex,opencode,antigravity] [--skeleton]

    --platforms  逗号分隔，默认 claude。可选：claude / codex / opencode / antigravity（别名 agy）
    --skeleton   同时创建 memory-bank/{active,journal,archive} 空骨架

平台支持说明：
    claude       .claude/settings.json，PostToolUse 事后注入（能力最完整）
    codex        .codex/hooks.json，PreToolUse 先拒后放行（含 apply_patch）
    opencode     .opencode/plugins/*.js + hooks/*.py，同上，靠工具报错把规范带给模型（零 npm 依赖）
    antigravity  .agents/hooks.json，PostToolUse 暂存 + PreInvocation 无打断注入（支持读/写触发）
    pi           不支持 —— 其扩展只走 systemPrompt/会话级注入，工具事件无法回传上下文
    grok         不支持 —— 无 hook 机制，纯 pull-based
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HOOK_NAME = "inject-memory-bank.py"
OPENCODE_PLUGIN_SRC = "opencode-inject-memory-bank.js"
OPENCODE_PLUGIN_NAME = "inject-memory-bank.js"

GITATTR_RULE = "memory-bank/journal/*.md merge=union"
GITATTR_COMMENT = """# memory-bank: 个人日志只追加，不同人的新增块之间没有真正的冲突点，
# 交给 git 自动合并即可。共识层（00-*.md / 1X-*.md）刻意不设 union——
# 那里的冲突代表团队对约定的理解分叉了，必须人工对齐。"""

UNSUPPORTED = {
    "pi": "Pi 扩展只走 systemPrompt / 会话级注入，工具事件无法回传上下文",
    "grok": "Grok 无 hook 机制，纯 pull-based",
    "cursor": "Cursor 的 Trellis 集成未实现路径触发注入",
}

PLATFORM_ALIASES = {
    "agy": "antigravity",
    "antigravity-cli": "antigravity",
}

ANTIGRAVITY_CONFIG = ".agents/hooks.json"
ANTIGRAVITY_HOOK_DIR = ".agents/hooks"
ANTIGRAVITY_HOOK_KEY = "memory-bank"
# Antigravity 执行 hook 时的 cwd 为 hooks.json 所在目录（.agents/）
ANTIGRAVITY_CMD = f"python3 -X utf8 ./hooks/{HOOK_NAME}"
ANTIGRAVITY_TOOL_MATCHER = (
    "read_file|edit_file|write_file|"
    "view_file|write_to_file|replace_file_content|multi_replace_file_content"
)

# 各平台的 hook 事件注册表（Claude Code / Codex 均采用顶层 hooks 对象）
PLATFORM_HOOKS = {
    "claude": {
        "config": ".claude/settings.json",
        "hook_dir": ".claude/hooks",
        "cmd": f"python3 .claude/hooks/{HOOK_NAME}",
        "events": {
            "PostToolUse": {"matcher": "Read|Edit|Write|MultiEdit", "timeout": 10},
            "SessionStart": {"matcher": "clear|compact", "timeout": 10},
        },
    },
    "codex": {
        "config": ".codex/hooks.json",
        "hook_dir": ".codex/hooks",
        "cmd": f"python3 -X utf8 .codex/hooks/{HOOK_NAME}",
        "events": {
            "PreToolUse": {"matcher": "Edit|Write", "timeout": 15, "extra": {"additionalContextLimit": 0}},
            "SessionStart": {"matcher": "^(?:clear|compact)$", "timeout": 15},
        },
    },
}


def hook_entry(cmd: str, spec: dict) -> dict:
    """构造一条 hook 注册项。"""
    inner: dict = {"type": "command", "command": cmd, "timeout": spec["timeout"]}
    inner.update(spec.get("extra", {}))
    return {"matcher": spec["matcher"], "hooks": [inner]}


def already_registered(bucket: list) -> bool:
    for entry in bucket:
        if not isinstance(entry, dict):
            continue
        if HOOK_NAME in str(entry.get("command", "")):
            return True
        for h in entry.get("hooks", []):
            if isinstance(h, dict) and HOOK_NAME in str(h.get("command", "")):
                return True
    return False


def copy_script(root: Path, source: Path, rel_dir: str, name: str) -> str:
    target = root / rel_dir / name
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.read_bytes() == source.read_bytes():
        return f"{rel_dir}/{name} 已是最新，跳过"
    action = "更新" if target.exists() else "安装"
    shutil.copy2(source, target)
    return f"{action} {rel_dir}/{name}"


def merge_hook_config(root: Path, platform: str) -> str:
    """把 hook 注册合并进平台配置，保留用户已有字段。"""
    conf = PLATFORM_HOOKS[platform]
    path = root / conf["config"]
    path.parent.mkdir(parents=True, exist_ok=True)

    settings: dict = {}
    if path.exists():
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            return f"⚠ {conf['config']} 不是合法 JSON（{exc}），未改动"
        if not isinstance(settings, dict):
            return f"⚠ {conf['config']} 顶层不是对象，未改动"

    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        return f"⚠ {conf['config']} 的 hooks 字段不是对象，未改动"

    added = []
    for event, spec in conf["events"].items():
        bucket = hooks.setdefault(event, [])
        if not isinstance(bucket, list):
            return f"⚠ {conf['config']} 的 hooks.{event} 不是数组，未改动"
        if already_registered(bucket):
            continue
        bucket.append(hook_entry(conf["cmd"], spec))
        added.append(event)

    if not added:
        return f"{conf['config']} 已配置好，跳过"
    path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return f"{conf['config']} 已挂载 {', '.join(added)}"


def merge_antigravity_config(root: Path) -> str:
    """把 memory-bank 具名 hook 合并进 .agents/hooks.json，保留其他具名 hook。"""
    path = root / ANTIGRAVITY_CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)

    settings: dict = {}
    if path.exists():
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            return f"⚠ {ANTIGRAVITY_CONFIG} 不是合法 JSON（{exc}），未改动"
        if not isinstance(settings, dict):
            return f"⚠ {ANTIGRAVITY_CONFIG} 顶层不是对象，未改动"

    group = settings.setdefault(ANTIGRAVITY_HOOK_KEY, {})
    if not isinstance(group, dict):
        return f"⚠ {ANTIGRAVITY_CONFIG} 的 {ANTIGRAVITY_HOOK_KEY} 字段不是对象，未改动"

    handler = {"type": "command", "command": ANTIGRAVITY_CMD, "timeout": 10}
    desired = {
        # SessionStart / PreInvocation 为扁平 handler 数组，PostToolUse 为 matcher + hooks 分组
        "SessionStart": handler,
        "PostToolUse": {"matcher": ANTIGRAVITY_TOOL_MATCHER, "hooks": [handler]},
        "PreInvocation": handler,
    }

    added = []
    for event, entry in desired.items():
        bucket = group.setdefault(event, [])
        if not isinstance(bucket, list):
            return f"⚠ {ANTIGRAVITY_CONFIG} 的 {ANTIGRAVITY_HOOK_KEY}.{event} 不是数组，未改动"
        if already_registered(bucket):
            continue
        bucket.append(entry)
        added.append(event)

    if not added:
        return f"{ANTIGRAVITY_CONFIG} 已配置好，跳过"
    path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return f"{ANTIGRAVITY_CONFIG} 已挂载 {', '.join(added)}"


def install_antigravity(root: Path, assets: Path) -> list[str]:
    """Antigravity：.agents/hooks/*.py + .agents/hooks.json。"""
    return [
        copy_script(root, assets / HOOK_NAME, ANTIGRAVITY_HOOK_DIR, HOOK_NAME),
        merge_antigravity_config(root),
    ]


def install_opencode(root: Path, assets: Path) -> list[str]:
    """OpenCode：Python 引擎 + JS 插件。

    插件只用 node 内置模块（child_process / fs / path），实测无需任何 npm 依赖，
    因此不写 package.json —— OpenCode 自己会用 .opencode/.gitignore 忽略那类本地文件。
    """
    return [
        copy_script(root, assets / HOOK_NAME, ".opencode/hooks", HOOK_NAME),
        copy_script(root, assets / OPENCODE_PLUGIN_SRC, ".opencode/plugins", OPENCODE_PLUGIN_NAME),
    ]


def configure_gitattributes(root: Path) -> str:
    path = root / ".gitattributes"
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if GITATTR_RULE in existing:
        return ".gitattributes 已有 union 规则，跳过"
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    sep = "\n" if existing else ""
    path.write_text(f"{existing}{prefix}{sep}{GITATTR_COMMENT}\n{GITATTR_RULE}\n", encoding="utf-8")
    return ".gitattributes 已追加 union 规则"


def create_skeleton(root: Path) -> str:
    created = []
    for sub in ("active", "journal", "archive"):
        d = root / "memory-bank" / sub
        if not d.exists():
            d.mkdir(parents=True, exist_ok=True)
            created.append(sub)
    keep = root / "memory-bank" / "active" / ".gitkeep"
    if not keep.exists():
        keep.touch()
    return f"骨架已创建：{', '.join(created)}" if created else "骨架已存在，跳过"


def main() -> int:
    argv = sys.argv[1:]
    args = [a for a in argv if not a.startswith("--")]
    flags = [a for a in argv if a.startswith("--")]
    if not args:
        print(__doc__)
        return 2

    platforms = ["claude"]
    for f in flags:
        if f.startswith("--platforms"):
            _, _, value = f.partition("=")
            if not value:  # 支持 `--platforms a,b` 的空格写法
                idx = argv.index(f)
                value = argv[idx + 1] if idx + 1 < len(argv) else ""
            platforms = [p.strip().lower() for p in value.split(",") if p.strip()]

    root = Path(args[0]).expanduser().resolve()
    if not root.is_dir():
        print(f"✗ 目标目录不存在: {root}")
        return 1
    assets = Path(__file__).resolve().parent.parent / "assets"
    if not (assets / HOOK_NAME).is_file():
        print(f"✗ 找不到 hook 模板: {assets / HOOK_NAME}")
        return 1

    print(f"目标项目: {root}")
    print(f"平台: {', '.join(platforms)}\n")

    steps: list[str] = []
    for raw_p in platforms:
        p = PLATFORM_ALIASES.get(raw_p, raw_p)
        if p in UNSUPPORTED:
            steps.append(f"⚠ {raw_p} 不支持路径触发注入 —— {UNSUPPORTED[p]}，已跳过")
            continue
        if p == "opencode":
            steps.extend(install_opencode(root, assets))
        elif p == "antigravity":
            steps.extend(install_antigravity(root, assets))
        elif p in PLATFORM_HOOKS:
            conf = PLATFORM_HOOKS[p]
            steps.append(copy_script(root, assets / HOOK_NAME, conf["hook_dir"], HOOK_NAME))
            steps.append(merge_hook_config(root, p))
        else:
            steps.append(f"⚠ 未知平台 {raw_p}，已跳过")

    steps.append(configure_gitattributes(root))
    if any(f.startswith("--skeleton") for f in flags):
        steps.append(create_skeleton(root))

    failed = False
    for s in steps:
        warn = s.startswith("⚠")
        failed = failed or warn
        print(f"  {'⚠' if warn else '✓'} {s.lstrip('⚠ ')}")

    print("\n下一步：为 memory-bank/1X-*.md 写好 paths frontmatter 后，碰对应代码即会自动注入。")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
