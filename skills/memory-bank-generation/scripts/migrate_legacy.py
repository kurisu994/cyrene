#!/usr/bin/env python3
"""把旧版 6 枢纽记忆银行迁移到新版四层结构。

脚本只做机械可判定的部分（建骨架、搬运、暂存、校验），
**合并与拆分需要理解内容，由 AI 完成**——脚本会把待办清单打出来。

用法：
    python3 migrate_legacy.py <项目根目录> --plan     # 只输出计划，不改动
    python3 migrate_legacy.py <项目根目录> --apply    # 执行机械搬运
    python3 migrate_legacy.py <项目根目录> --verify   # 校验事实零丢失

典型流程：--plan 看清楚 → --apply 搬运 → AI 合并/拆分/补 paths → --verify 校验 → 删 .legacy/
"""

from __future__ import annotations

import re
import shutil
import sys
from datetime import date
from pathlib import Path

LEGACY_HUBS = [
    "projectbrief.md",
    "productContext.md",
    "systemPatterns.md",
    "techContext.md",
    "activeContext.md",
    "progress.md",
]
LEGACY_DIR = ".legacy"

# 旧枢纽 → 新位置的处置方式
DISPOSITION = {
    "projectbrief.md": ("00-project.md", "需 AI 合并"),
    "productContext.md": ("00-project.md", "需 AI 合并"),
    "systemPatterns.md": ("1X-*.md", "需 AI 按领域拆分并补 paths"),
    "techContext.md": ("1X-*.md", "需 AI 按领域拆分并补 paths"),
    "activeContext.md": ("active/current.md", "脚本搬运"),
    "progress.md": ("archive/<月份>/progress-legacy.md", "脚本搬运"),
}


def find_bank(root: Path) -> Path | None:
    bank = root / "memory-bank"
    return bank if bank.is_dir() else None


def detect_legacy(bank: Path) -> list[str]:
    """返回存在的旧枢纽文件名。"""
    return [h for h in LEGACY_HUBS if (bank / h).is_file()]


def extract_identifiers(text: str) -> set[str]:
    """提取反引号包裹的技术标识符，用于事实零丢失校验。"""
    body = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S)  # 去 frontmatter
    return {m for m in re.findall(r"`([^`\n]+)`", body) if len(m.strip()) > 1}


def cmd_plan(bank: Path) -> int:
    found = detect_legacy(bank)
    if not found:
        print("  未检测到旧版 6 枢纽结构，无需迁移。")
        return 0

    print(f"  检测到 {len(found)} 个旧枢纽：\n")
    total_ids = set()
    for name in found:
        text = (bank / name).read_text(encoding="utf-8")
        ids = extract_identifiers(text)
        total_ids |= ids
        target, how = DISPOSITION[name]
        print(f"    {name:<22} {len(text):>6,}字符  {len(ids):>3}个标识符")
        print(f"    {'':<22} → {target}  ({how})")

    legacy_archives = sorted((bank / "archive").glob("*-*.md")) if (bank / "archive").is_dir() else []
    if legacy_archives:
        print(f"\n    旧归档 {len(legacy_archives)} 个 → archive/YYYY-MM/<slug>.md（脚本搬运）")

    print(f"\n  待校验的技术标识符共 {len(total_ids)} 个（--verify 会逐个核对）")
    oversized = [n for n in found if len((bank / n).read_text(encoding="utf-8")) > 9000]
    if oversized:
        print(f"\n  ⚠ 超 9,000 字符、拆分后仍需注意体量：{', '.join(oversized)}")
    return 0


def cmd_apply(bank: Path) -> int:
    found = detect_legacy(bank)
    if not found:
        print("  未检测到旧版结构，无需迁移。")
        return 0

    month = date.today().strftime("%Y-%m")
    for sub in ("active", "journal", f"archive/{month}", LEGACY_DIR):
        (bank / sub).mkdir(parents=True, exist_ok=True)
    print(f"  ✓ 骨架已建（active / journal / archive/{month} / {LEGACY_DIR}）")

    # activeContext → active/current.md
    if "activeContext.md" in found:
        src = bank / "activeContext.md"
        dst = bank / "active" / "current.md"
        if not dst.exists():
            dst.write_text(
                "> 从旧版 activeContext.md 迁移，请按新格式整理为「目标 / 验收标准 / 备注」\n\n"
                + src.read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            print(f"  ✓ activeContext.md → active/current.md")

    # progress → archive/<月>/progress-legacy.md
    if "progress.md" in found:
        dst = bank / "archive" / month / "progress-legacy.md"
        if not dst.exists():
            dst.write_text(
                "> 从旧版 progress.md 迁移，里程碑保留在此；"
                "后续新的会话流水请写 journal/<开发者>.md\n\n"
                + (bank / "progress.md").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            print(f"  ✓ progress.md → archive/{month}/progress-legacy.md")

    # 旧 archive/{stem}-YYYY-MM.md → archive/YYYY-MM/{stem}.md
    old_archive = bank / "archive"
    moved = 0
    if old_archive.is_dir():
        for f in sorted(old_archive.glob("*-*.md")):
            m = re.search(r"^(.*)-(\d{4}-\d{2})\.md$", f.name)
            if not m:
                continue
            stem, ym = m.group(1), m.group(2)
            target_dir = old_archive / ym
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / f"{stem}.md"
            if not target.exists():
                shutil.move(str(f), str(target))
                moved += 1
    if moved:
        print(f"  ✓ {moved} 个旧归档已按月分目录")

    # 6 个枢纽全部暂存到 .legacy/，等 AI 处理完再删
    staged = 0
    for name in found:
        src = bank / name
        dst = bank / LEGACY_DIR / name
        if src.is_file() and not dst.exists():
            shutil.move(str(src), str(dst))
            staged += 1
    print(f"  ✓ {staged} 个旧枢纽已暂存到 {LEGACY_DIR}/（AI 处理完毕并 --verify 通过后再删）")

    print("\n  ── 接下来需要 AI 完成（脚本做不了）──")
    print(f"    1. 读 {LEGACY_DIR}/projectbrief.md + productContext.md → 合并成 00-project.md")
    print(f"    2. 读 {LEGACY_DIR}/systemPatterns.md + techContext.md → 按领域拆成若干 1X-*.md，")
    print("       每份带精准的 paths frontmatter，单份 < 9,000 字符")
    print("    3. 整理 active/current.md 为「目标 / 验收标准 / 备注」格式，按分支名重命名")
    print("    4. 生成 README.md（路径映射表从各文件 frontmatter 实际抽取）")
    print("    5. 跑 --verify 校验事实零丢失，通过后删除 .legacy/")
    return 0


def cmd_verify(bank: Path) -> int:
    legacy = bank / LEGACY_DIR
    if not legacy.is_dir():
        print(f"  没有 {LEGACY_DIR}/ 目录，无从校验（可能尚未 --apply，或已完成清理）")
        return 0

    old_ids: dict[str, set[str]] = {}
    for f in sorted(legacy.glob("*.md")):
        old_ids[f.name] = extract_identifiers(f.read_text(encoding="utf-8"))

    # 收集新结构里的全部文本（排除 .legacy 自身）
    new_text = "\n".join(
        f.read_text(encoding="utf-8")
        for f in bank.rglob("*.md")
        if LEGACY_DIR not in f.parts
    )

    total_missing = 0
    for name, ids in old_ids.items():
        missing = sorted(i for i in ids if i not in new_text)
        total_missing += len(missing)
        status = "✓ 全部保留" if not missing else f"✗ 缺失 {len(missing)} 个"
        print(f"  {name:<22} {len(ids):>3} 个标识符  {status}")
        for m in missing[:12]:
            print(f"      - {m}")
        if len(missing) > 12:
            print(f"      … 另有 {len(missing) - 12} 个")

    if total_missing:
        print(f"\n  ✗ 共 {total_missing} 个技术标识符在新结构中找不到，请补齐后再删 {LEGACY_DIR}/")
        return 1
    print(f"\n  ✓ 事实零丢失校验通过，可以删除 {LEGACY_DIR}/ 了")
    return 0


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    if not args or not (flags & {"--plan", "--apply", "--verify"}):
        print(__doc__)
        return 2

    root = Path(args[0]).expanduser().resolve()
    bank = find_bank(root)
    if bank is None:
        print(f"✗ 找不到 {root}/memory-bank/")
        return 1

    print(f"记忆银行: {bank}\n")
    if "--plan" in flags:
        return cmd_plan(bank)
    if "--apply" in flags:
        return cmd_apply(bank)
    return cmd_verify(bank)


if __name__ == "__main__":
    sys.exit(main())
