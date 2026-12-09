#!/usr/bin/env python3
"""本地无头浏览器真实缩略图与高清截图工具（纯标准库，无可用浏览器时静默降级）。"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from library import SafeRoot, html_filename, project_id, sync


def _version_key(path: Path) -> tuple[int, str]:
    """按目录名中的构建号倒序挑选最新版 Playwright headless shell。"""
    match = re.search(r"(\d+)", path.parent.parent.name)
    return (int(match.group(1)) if match else 0, str(path))


def find_browser() -> str | None:
    """按优先级探测本机可用的无头 Chromium / Chrome 可执行文件。"""
    explicit = (os.environ.get("UI_PROTOTYPE_BROWSER") or "").strip()
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit

    cache_roots = (
        Path.home() / "Library/Caches/ms-playwright",
        Path.home() / ".cache/ms-playwright",
    )
    candidates: list[Path] = []
    for cache_root in cache_roots:
        if not cache_root.is_dir():
            continue
        for shell_bin in cache_root.glob("chromium_headless_shell-*/chrome-headless-shell-*/chrome-headless-shell"):
            if shell_bin.is_file() and os.access(shell_bin, os.X_OK):
                candidates.append(shell_bin)
        for chrome_bin in cache_root.glob("chromium-*/chrome-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"):
            if chrome_bin.is_file() and os.access(chrome_bin, os.X_OK):
                candidates.append(chrome_bin)
    if candidates:
        candidates.sort(key=_version_key, reverse=True)
        return str(candidates[0])

    for fixed in (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ):
        if os.path.isfile(fixed) and os.access(fixed, os.X_OK):
            return fixed

    for name in ("chromium", "google-chrome", "google-chrome-stable"):
        resolved = shutil.which(name)
        if resolved:
            return resolved
    return None


def capture_url_png(url: str, width: int = 1240, height: int = 960, timeout: float = 12.0) -> bytes | None:
    """使用无头浏览器对指定本机回环 URL 截屏并返回 PNG 字节；失败返回 None。"""
    browser = find_browser()
    if not browser:
        return None
    safe_width = max(320, min(int(width), 2560))
    safe_height = max(240, min(int(height), 3200))
    with tempfile.TemporaryDirectory(prefix="ui-proto-shot-") as tmpdir:
        out_path = Path(tmpdir) / "shot.png"
        profile_dir = Path(tmpdir) / "profile"
        cmd = [
            browser,
            "--headless",
            f"--user-data-dir={profile_dir}",
            f"--screenshot={out_path}",
            f"--window-size={safe_width},{safe_height}",
            "--hide-scrollbars",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--virtual-time-budget=1200",
            url,
        ]
        try:
            result = subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            )
            if result.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                return out_path.read_bytes()
        except (OSError, subprocess.TimeoutExpired):
            return None
    return None


def ensure_library_thumbs(
    root: SafeRoot,
    base_url: str,
    artifacts: list[dict],
    force: bool = False,
) -> int:
    """为缺失或已过期的作品批量生成 _thumbs/<pid>/<file>.png 缩略图，并在有更新时同步索引。"""
    if not find_browser():
        return 0
    updated = 0
    base = base_url.rstrip("/")
    for item in artifacts:
        pid = item.get("project")
        fname = item.get("file")
        rel_url = item.get("url")
        if not pid or not fname or not rel_url:
            continue
        try:
            project_id(pid)
            html_filename(fname)
            src_info = root.check_file(f"projects/{pid}/{fname}")
            if src_info is None:
                continue
            thumb_rel = f"_thumbs/{pid}/{fname}.png"
            thumb_info = root.check_file(thumb_rel)
            if not force and thumb_info is not None and thumb_info.st_mtime >= src_info.st_mtime:
                continue
            png_bytes = capture_url_png(f"{base}/{rel_url}", width=1240, height=960)
            if png_bytes:
                root.atomic(thumb_rel, png_bytes, create_parents=True)
                updated += 1
        except (OSError, ValueError):
            continue
    if updated > 0:
        try:
            sync(root)
        except (OSError, ValueError):
            pass
    return updated
