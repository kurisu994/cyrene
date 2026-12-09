#!/usr/bin/env python3
"""原型库共享实现：受限路径、排他创建、原子更新、版本族解析、批注管理与独立打包。"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from html import escape
from html.parser import HTMLParser
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
import uuid
from urllib.parse import quote

KINDS = ("wireframe", "hifi", "component", "doc", "slides")
CATEGORY_BY_KIND = {
    "wireframe": "design",
    "hifi": "design",
    "component": "design",
    "doc": "doc",
    "slides": "slides",
}
STATUSES = ("draft", "review", "confirmed")
VENDOR_EXTENSIONS = (".js", ".css", ".woff2", ".md")

# 技能自身是已安装的可信代码，允许代理通过软链发现；用户原型库仍严格拒绝软链。
SKILL_DIR = Path(__file__).resolve().parent.parent
# 祖先目录只需遍历权，兼容 macOS Seatbelt 沙箱和 Linux 0711 父目录。
SEARCH_DIR_FLAG = getattr(os, "O_SEARCH", getattr(os, "O_PATH", os.O_RDONLY))

_LINEAGE_RE = re.compile(r"^(?:\d{8}-)?(.+?)-[vV](\d+)$")
_CSS_VAR_NAME_RE = re.compile(r"^--[A-Za-z0-9_-]+$")
_VENDOR_SCRIPT_RE = re.compile(
    r'<script\b[^>]*\bsrc=(["\'])(?:/|\.\./\.\./)_vendor/([A-Za-z0-9._-]+\.js)\1[^>]*>\s*</script>',
    re.IGNORECASE,
)
_VENDOR_STYLE_RE = re.compile(
    r'<link\b[^>]*\bhref=(["\'])(?:/|\.\./\.\./)_vendor/([A-Za-z0-9._-]+\.css)\1[^>]*/?>',
    re.IGNORECASE,
)


def default_root() -> Path:
    """省略库路径时读取环境变量，未设置或空值回退 ~/artifacts；纯空白视为坏配置。"""
    raw = os.environ.get("UI_PROTOTYPE_ROOT")
    if not raw:
        return Path.home() / "artifacts"
    if not raw.strip():
        raise LibraryError("UI_PROTOTYPE_ROOT 不能为空白")
    return Path(raw)


class LibraryError(ValueError):
    """表示可向命令行用户直接报告的库错误。"""


def project_id(value: str) -> str:
    """校验公开项目标识，避开画廊保留值和选项形标识。"""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", value) or value.lower() == "all":
        raise LibraryError(f"无效项目 id: {value!r}（首字符必须是字母或数字，且不能为 all）")
    return value


def html_filename(value: str) -> str:
    """只接受非隐藏的 HTML basename，不允许任何路径分隔符。"""
    if (not value or value.startswith((".", "-")) or not value.endswith(".html")
            or value == ".html" or any(c in value for c in "/\\")
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise LibraryError(f"无效 HTML 文件名: {value!r}")
    return value


def safe_asset_filename(value: str, allowed_exts: tuple[str, ...]) -> str:
    """校验静态资源文件名，禁止隐藏前缀、路径分隔符与非法后缀。"""
    if (not value or value.startswith((".", "-")) or any(c in value for c in "/\\")
            or any(ord(c) < 32 or ord(c) == 127 for c in value)
            or not re.fullmatch(r"[A-Za-z0-9._-]+", value)):
        raise LibraryError(f"无效静态资源文件名: {value!r}")
    lower = value.lower()
    if not any(lower.endswith(ext) for ext in allowed_exts):
        raise LibraryError(f"不支持的资源后缀: {value!r}")
    return value


def parse_lineage(filename: str, attrs: dict[str, str | None] | None = None) -> tuple[str, int | None]:
    """解析作品所属版本族与版本号，优先读取显式 data-group/data-version，其次解析 -vN 后缀。"""
    attrs = attrs or {}
    explicit_group = (attrs.get("data-group") or "").strip()
    explicit_version = (attrs.get("data-version") or "").strip()
    if explicit_group:
        version: int | None = None
        if explicit_version.isdigit() and int(explicit_version) > 0:
            version = int(explicit_version)
        return explicit_group, version
    stem = Path(filename).stem
    match = _LINEAGE_RE.match(stem)
    if match:
        version_num = int(match.group(2))
        if version_num > 0:
            return match.group(1), version_num
    return stem, None


def next_version_filename(existing_names: list[str], base_filename: str, group: str | None = None) -> str:
    """根据当前项目现有文件与基准文件名，计算下一个未占用的 -vN.html 版本文件名。"""
    stem = Path(base_filename).stem
    base_group, base_ver = parse_lineage(base_filename)
    target_group = (group or base_group).strip() or stem
    date_match = re.match(r"^(\d{8}-)", stem)
    prefix = date_match.group(1) if date_match else ""
    max_version = base_ver or 1
    existing_set = set(existing_names)
    for name in existing_names:
        if not name.endswith(".html") or name.startswith((".", "_")):
            continue
        item_group, item_ver = parse_lineage(name)
        if item_group == target_group and item_ver is not None and item_ver > max_version:
            max_version = item_ver
    candidate_ver = max_version + 1
    while True:
        candidate = f"{prefix}{target_group}-v{candidate_ver}.html"
        if candidate not in existing_set:
            return html_filename(candidate)
        candidate_ver += 1


def warn(message: str) -> None:
    """将可恢复问题输出到标准错误。"""
    print(f"警告: {message}", file=sys.stderr)


class SafeRoot:
    """用目录描述符固定库边界，内部每层均以 O_NOFOLLOW 打开。"""

    def __init__(self, root: Path | str, create: bool = False):
        if isinstance(root, str) and not root.strip():
            raise LibraryError("库路径不能为空")
        raw = Path(root).expanduser()
        if ".." in raw.parts:
            raise LibraryError("root 不能包含 ..")
        absolute = raw.absolute()
        current = Path(absolute.anchor)
        for part in absolute.parts[1:]:
            current /= part
            if current.is_symlink():
                # macOS 的系统别名不属于库内路径；用户自建软链仍拒绝。
                allowed = (current != absolute and str(current) in ("/var", "/tmp", "/etc")
                           and current.resolve() == Path("/private") / current.name)
                if not allowed:
                    raise LibraryError(f"拒绝 root 路径符号链接: {current}")
        # 只解析上面准许的系统别名；随后每一级用 dir_fd 打开，避免检查后替换软链。
        parts = list(absolute.parts[1:])
        if parts and Path('/' + parts[0]).is_symlink():
            parts = list(Path('/' + parts[0]).resolve().parts[1:]) + parts[1:]
        # 祖先目录使用 SEARCH_DIR_FLAG 仅请求遍历权，仅最终库根目录使用 O_RDONLY。
        anchor_flags = (os.O_RDONLY if not parts else SEARCH_DIR_FLAG) | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(absolute.anchor, anchor_flags)
        try:
            for index, part in enumerate(parts):
                flags = (os.O_RDONLY if index == len(parts) - 1 else SEARCH_DIR_FLAG) | os.O_DIRECTORY | os.O_NOFOLLOW
                try:
                    next_fd = os.open(part, flags, dir_fd=fd)
                except FileNotFoundError:
                    if not create:
                        raise
                    try:
                        os.mkdir(part, dir_fd=fd)
                    except FileExistsError:
                        pass
                    next_fd = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = next_fd
        except BaseException:
            os.close(fd)
            raise
        self.path = Path(absolute.anchor).joinpath(*parts)
        self.fd = fd

    def __enter__(self):
        return self

    def __exit__(self, *_):
        os.close(self.fd)

    @staticmethod
    def parts(relative: str) -> list[str]:
        """校验内部相对路径，禁止空段、点段和控制字符。"""
        pieces = relative.split("/")
        if any(p in ("", ".", "..") or "\\" in p
               or any(ord(c) < 32 or ord(c) == 127 for c in p) for p in pieces):
            raise LibraryError(f"不安全的相对路径: {relative!r}")
        return pieces

    @contextmanager
    def parent(self, relative: str, create: bool = False):
        """逐级打开父目录，不跟随中间层软链。"""
        pieces = self.parts(relative)
        fd = os.dup(self.fd)
        try:
            for piece in pieces[:-1]:
                try:
                    next_fd = os.open(piece, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                except FileNotFoundError:
                    if not create:
                        raise
                    try:
                        os.mkdir(piece, dir_fd=fd)
                    except FileExistsError:
                        pass
                    next_fd = os.open(piece, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = next_fd
            yield fd, pieces[-1]
        finally:
            os.close(fd)

    def info(self, relative: str):
        """返回 lstat 信息；不存在返回 None，软链一律拒绝。"""
        try:
            with self.parent(relative) as (fd, name):
                result = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISLNK(result.st_mode):
                    raise LibraryError(f"拒绝符号链接: {relative}")
                return result
        except FileNotFoundError:
            return None

    def check_file(self, relative: str):
        """在写入前拒绝非普通文件和软链。"""
        info = self.info(relative)
        if info is not None and not stat.S_ISREG(info.st_mode):
            raise LibraryError(f"不是普通文件: {relative}")
        return info

    def mkdir(self, relative: str) -> None:
        """创建受限目录；已有软链或非目录会报错。"""
        with self.parent(relative + "/.probe", create=True):
            pass

    def names(self, relative: str) -> list[str]:
        """列出固定目录描述符内的名称。"""
        with self.parent(relative + "/.probe") as (fd, _):
            return sorted(os.listdir(fd))

    def read(self, relative: str) -> tuple[bytes, os.stat_result]:
        """安全读取普通文件，同时返回同一文件描述符的元信息。"""
        with self.parent(relative) as (fd, name):
            source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(source, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise LibraryError(f"不是普通文件: {relative}")
                return stream.read(), info

    def exclusive(self, relative: str, data: bytes) -> None:
        """排他创建，已有文件和悬空软链均不覆盖。"""
        with self.parent(relative) as (fd, name):
            target = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o644, dir_fd=fd)
            try:
                with os.fdopen(target, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
            except BaseException:
                os.unlink(name, dir_fd=fd)
                raise

    def atomic(self, relative: str, data: bytes, create_parents: bool = False) -> None:
        """同目录临时文件加 replace；失败保留原文件，禁止输出软链。"""
        self.check_file(relative)
        with self.parent(relative, create=create_parents) as (fd, name):
            temporary = f".ui-prototype-{uuid.uuid4().hex}.tmp"
            target = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o644, dir_fd=fd)
            try:
                with os.fdopen(target, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    info = None
                if info is not None and not stat.S_ISREG(info.st_mode):
                    raise LibraryError(f"拒绝非普通输出文件: {relative}")
                os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                try:
                    os.unlink(temporary, dir_fd=fd)
                except FileNotFoundError:
                    pass

    def rename_in_dir(self, src_relative: str, dst_relative: str) -> None:
        """在同一父目录内安全重命名普通文件，拒绝覆盖已有目标或操作软链。"""
        src_info = self.check_file(src_relative)
        if src_info is None:
            raise FileNotFoundError(src_relative)
        if self.info(dst_relative) is not None:
            raise FileExistsError(dst_relative)
        with self.parent(src_relative) as (src_fd, src_name), self.parent(dst_relative) as (dst_fd, dst_name):
            os.replace(src_name, dst_name, src_dir_fd=src_fd, dst_dir_fd=dst_fd)

    def write_json(self, relative: str, value: dict | list) -> None:
        """以 UTF-8 原子保存 JSON。"""
        self.atomic(relative, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())


class MetadataParser(HTMLParser):
    """只读取真实 html/head 中的元信息，并记录可安全替换的位置。"""

    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.text = text
        self.offsets = [0]
        self.offsets.extend(m.end() for m in re.finditer("\n", text))
        self.html_attrs: list[tuple[str, str | None]] = []
        self.html_span = None
        self.title_span = None
        self.head_end = None
        self.in_head = False
        self.head_seen = False
        self.title_start = None
        self.title_parts: list[str] = []
        self.desc = ""
        self.desc_seen = False
        self.ignored: list[str] = []
        self.feed(text)
        self.close()

    def position(self) -> int:
        """将解析器行列位置转换为原文字符位置。"""
        line, column = self.getpos()
        return self.offsets[line - 1] + column

    def handle_starttag(self, tag, attrs):
        """记录文档根与 head 元信息，忽略惰性模板和外来命名空间。"""
        if self.ignored:
            if tag in ("template", "svg", "math"):
                self.ignored.append(tag)
            return
        if tag in ("template", "svg", "math"):
            self.ignored.append(tag)
            return
        start = self.position()
        if tag == "html" and self.html_span is None:
            self.html_attrs = attrs
            self.html_span = (start, start + len(self.get_starttag_text()))
        elif tag == "head" and self.html_span and not self.head_seen:
            self.in_head = True
            self.head_seen = True
        elif tag == "body":
            self.in_head = False
        elif self.in_head and tag == "title" and self.title_start is None and self.title_span is None:
            self.title_start = start
        elif self.in_head and tag == "meta":
            values = dict(attrs)
            if (values.get("name") or "").lower() == "description" and not self.desc_seen:
                self.desc = " ".join((values.get("content") or "").split())
                self.desc_seen = True

    def handle_startendtag(self, tag, attrs):
        """兼容自闭合 meta 等标签，不遗留忽略状态。"""
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        """结束标题或 head，并记录原文替换范围。"""
        if self.ignored:
            if tag == self.ignored[-1]:
                self.ignored.pop()
            return
        if tag == "title" and self.in_head and self.title_start is not None:
            close_index = self.text.find(">", self.position())
            if close_index != -1:
                self.title_span = (self.title_start, close_index + 1)
            self.title_start = None
        elif tag == "head" and self.in_head:
            self.head_end = self.position()
            self.in_head = False

    def handle_data(self, data):
        """收集真实标题文本，实体由 HTMLParser 解码。"""
        if self.in_head and self.title_start is not None and not self.ignored:
            self.title_parts.append(data)

    def metadata(self, filename: str, mtime: float) -> dict:
        """生成与旧 registry 字段兼容、并包含品类/状态/版本族的完整作品信息。"""
        attrs = dict(self.html_attrs)
        kind = (attrs.get("data-kind") or "hifi").strip().lower()
        if kind not in KINDS:
            warn(f"{filename}: 未知 data-kind={kind!r}，回退 hifi")
            kind = "hifi"
        status = (attrs.get("data-status") or "draft").strip().lower()
        if status not in STATUSES:
            status = "draft"
        group, version = parse_lineage(filename, attrs)
        return {
            "title": "".join(self.title_parts).strip() or Path(filename).stem,
            "desc": self.desc,
            "kind": kind,
            "category": CATEGORY_BY_KIND[kind],
            "status": status,
            "pinned": (attrs.get("data-pinned") or "").lower() in ("true", "yes", "1"),
            "group": group,
            "version": version,
            "mtime": datetime.fromtimestamp(mtime, timezone.utc).isoformat().replace("+00:00", "Z"),
        }


def _format_html_tag(attrs: list[tuple[str, str | None]]) -> str:
    """按属性列表安全拼装 <html> 起始标签。"""
    return "<html" + "".join(
        f" {key}" if value is None else f' {key}="{escape(value, quote=True)}"'
        for key, value in attrs
    ) + ">"


def render_template(text: str, kind: str, title: str) -> str:
    """按解析位置替换真实根标签与标题，文本不经过正则替换语法。"""
    parser = MetadataParser(text)
    if parser.html_span is None or not parser.head_seen:
        raise LibraryError("模板缺少真实 html/head 标签")
    attrs = [(key, value) for key, value in parser.html_attrs
             if key not in ("data-kind", "data-pinned", "data-status")]
    attrs.append(("data-kind", kind))
    opening = _format_html_tag(attrs)
    safe_title = "<title>" + escape(title, quote=False) + "</title>"
    edits = [(parser.html_span, opening)]
    if parser.title_span:
        start, end = parser.title_span
        edits.append(((start, end), safe_title))
    elif parser.head_end is not None:
        edits.append(((parser.head_end, parser.head_end), safe_title))
    else:
        raise LibraryError("模板缺少完整 head/title 标签")
    for (start, end), replacement in sorted(edits, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


def update_html_metadata(
    text: str,
    *,
    title: str | None = None,
    pinned: bool | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> str:
    """按 HTMLParser 位置安全修改根标签属性与标题，不破坏文档其余正文。"""
    parser = MetadataParser(text)
    if parser.html_span is None:
        raise LibraryError("文档缺少真实 html 标签")
    attrs = list(parser.html_attrs)

    def set_attr(name: str, value: str | None) -> None:
        nonlocal attrs
        attrs = [(k, v) for k, v in attrs if k != name]
        if value is not None:
            attrs.append((name, value))

    if pinned is not None:
        set_attr("data-pinned", "true" if pinned else None)
    if status is not None:
        clean_status = status.strip().lower()
        if clean_status not in STATUSES:
            raise LibraryError(f"无效状态: {status!r}；允许 {', '.join(STATUSES)}")
        set_attr("data-status", clean_status)
    if kind is not None:
        clean_kind = kind.strip().lower()
        if clean_kind not in KINDS:
            raise LibraryError(f"未知 kind: {kind!r}；允许 {', '.join(KINDS)}")
        set_attr("data-kind", clean_kind)

    edits: list[tuple[tuple[int, int], str]] = [(parser.html_span, _format_html_tag(attrs))]
    if title is not None:
        clean_title = " ".join(title.split())
        if not clean_title:
            raise LibraryError("标题不能为空")
        safe_title = "<title>" + escape(clean_title, quote=False) + "</title>"
        if parser.title_span:
            edits.append((parser.title_span, safe_title))
        elif parser.head_end is not None:
            edits.append(((parser.head_end, parser.head_end), safe_title))
        else:
            raise LibraryError("文档缺少 head/title 标签，无法修改标题")

    for (start, end), replacement in sorted(edits, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


def update_css_tokens(text: str, tokens: dict[str, str]) -> str:
    """安全更新首个 <style> 块中 :root 内的 CSS 自定义变量，不存在的变量追加至 :root 末尾。"""
    if not isinstance(tokens, dict) or not tokens:
        raise LibraryError("tokens 必须是非空对象")
    clean: dict[str, str] = {}
    for key, raw_value in tokens.items():
        if not isinstance(key, str) or not _CSS_VAR_NAME_RE.fullmatch(key):
            raise LibraryError(f"非法 CSS 变量名: {key!r}")
        value = str(raw_value).strip()
        if not value or any(ch in value for ch in "{};<>\r\n"):
            raise LibraryError(f"非法 CSS 变量值: {value!r}")
        clean[key] = value

    style_match = re.search(r"(<style\b[^>]*>)(.*?)(</style>)", text, re.IGNORECASE | re.DOTALL)
    if not style_match:
        raise LibraryError("文档未包含 <style> 块，无法写回 CSS 变量")

    style_body = style_match.group(2)
    root_match = re.search(r"(:root\s*\{)([^}]*)(\})", style_body)
    if root_match:
        block = root_match.group(2)
        pending = []
        for var_name, var_value in clean.items():
            pattern = re.compile(rf"({re.escape(var_name)}\s*:\s*)([^;}}]+)(;)")
            if pattern.search(block):
                block = pattern.sub(lambda m, v=var_value: m.group(1) + v + m.group(3), block, count=1)
            else:
                pending.append(f" {var_name}: {var_value};")
        if pending:
            block = block.rstrip() + "".join(pending) + "\n  "
        new_style_body = style_body[:root_match.start(2)] + block + style_body[root_match.end(2):]
    else:
        decls = " ".join(f"{k}: {v};" for k, v in clean.items())
        new_style_body = f"\n  :root {{ {decls} }}\n" + style_body

    return text[:style_match.start(2)] + new_style_body + text[style_match.end(2):]


def bundle_standalone_html(root: SafeRoot, pid: str, filename: str) -> bytes:
    """将作品引用的 /_vendor/* 静态脚本与样式内联进单个可离线独立打开的 HTML。"""
    project_id(pid)
    html_filename(filename)
    raw, _ = root.read(f"projects/{pid}/{filename}")
    text = raw.decode("utf-8", errors="replace")

    def inline_script(match: re.Match[str]) -> str:
        name = safe_asset_filename(match.group(2), (".js",))
        if root.check_file(f"_vendor/{name}") is None:
            return match.group(0)
        vendor_text = root.read(f"_vendor/{name}")[0].decode("utf-8", errors="replace")
        # 防止脚本内容中出现 </script 提前闭合标签。
        safe_code = re.sub(r"</(script)", r"<\/\1", vendor_text, flags=re.IGNORECASE)
        return f"<script>/* inlined _vendor/{name} */\n{safe_code}\n</script>"

    def inline_style(match: re.Match[str]) -> str:
        name = safe_asset_filename(match.group(2), (".css",))
        if root.check_file(f"_vendor/{name}") is None:
            return match.group(0)
        vendor_css = root.read(f"_vendor/{name}")[0].decode("utf-8", errors="replace")
        safe_css = re.sub(r"</(style)", r"<\/\1", vendor_css, flags=re.IGNORECASE)
        return f"<style>/* inlined _vendor/{name} */\n{safe_css}\n</style>"

    bundled = _VENDOR_SCRIPT_RE.sub(inline_script, text)
    bundled = _VENDOR_STYLE_RE.sub(inline_style, bundled)
    return bundled.encode("utf-8")


def read_comments(root: SafeRoot, pid: str) -> list[dict]:
    """读取项目元素批注清单；不存在或损坏时安全回退为空列表。"""
    project_id(pid)
    path = f"projects/{pid}/.comments.json"
    try:
        if root.check_file(path) is None:
            return []
        data = json.loads(root.read(path)[0].decode("utf-8"))
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        warn(f"{path} 格式不是数组，忽略旧批注")
        return []
    except (OSError, ValueError, UnicodeError) as exc:
        warn(f"{path} 无法读取: {exc}")
        return []


def mutate_comments(root: SafeRoot, pid: str, payload: dict) -> list[dict]:
    """在库目录锁保护下新增、解决、重开或删除项目批注并原子写盘。"""
    project_id(pid)
    action = str(payload.get("action") or "").strip().lower()
    if action not in ("add", "resolve", "reopen", "delete"):
        raise LibraryError(f"不支持的批注操作: {action!r}")
    directory = f"projects/{pid}"
    info = root.info(directory)
    if info is None or not stat.S_ISDIR(info.st_mode):
        raise LibraryError(f"项目不存在: {pid}")

    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root.fd)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        comments = read_comments(root, pid)
        if action == "add":
            file_name = html_filename(str(payload.get("file") or ""))
            note = str(payload.get("note") or "").strip()
            if not note:
                raise LibraryError("批注内容不能为空")
            selector = str(payload.get("selector") or "").strip()[:300]
            tag = str(payload.get("tag") or "").strip()[:40]
            excerpt = " ".join(str(payload.get("textExcerpt") or "").split())[:120]
            item = {
                "id": uuid.uuid4().hex[:10],
                "file": file_name,
                "selector": selector,
                "tag": tag,
                "textExcerpt": excerpt,
                "note": note[:1000],
                "status": "open",
                "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
            comments.append(item)
        else:
            comment_id = str(payload.get("id") or "").strip()
            if not comment_id:
                raise LibraryError("缺少批注 id")
            matched = False
            next_list = []
            for item in comments:
                if item.get("id") == comment_id:
                    matched = True
                    if action == "delete":
                        continue
                    updated = dict(item)
                    updated["status"] = "resolved" if action == "resolve" else "open"
                    updated["updatedAt"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                    next_list.append(updated)
                else:
                    next_list.append(item)
            if not matched:
                raise LibraryError(f"未找到批注: {comment_id}")
            comments = next_list
        root.write_json(f"{directory}/.comments.json", comments)
        return comments
    finally:
        os.close(fd)


def project_meta(root: SafeRoot, pid: str, strict: bool = False) -> dict:
    """读取项目字典；创建操作严格失败，扫描操作警告后回退。"""
    path = f"projects/{pid}/.project.json"
    try:
        if root.check_file(path) is None:
            return {}
        value = json.loads(root.read(path)[0].decode("utf-8"))
        if not isinstance(value, dict):
            raise LibraryError("项目元数据必须是 JSON 对象")
        # json.loads 可接受孤立代理码点和非标准数值，提前校验，避免拖垮整库索引写入。
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return value
    except (OSError, ValueError, UnicodeError, RecursionError) as exc:
        if strict:
            raise LibraryError(f"{path} 无法读取，保留原文件: {exc}") from exc
        warn(f"{path} 无法读取，回退项目 id: {exc}")
        return {}


def build(root: SafeRoot) -> dict:
    """扫描有效项目及 HTML，统计未解决批注与缩略图路径，孤立损坏元数据。"""
    root.mkdir("projects")
    projects, artifacts = [], []
    thumbs_exists = root.info("_thumbs") is not None
    for pid in root.names("projects"):
        try:
            project_id(pid)
        except LibraryError:
            continue
        directory = f"projects/{pid}"
        try:
            info = root.info(directory)
            if info is None or not stat.S_ISDIR(info.st_mode):
                continue
            names = root.names(directory)
        except (OSError, LibraryError) as exc:
            warn(f"跳过项目 {pid}: {exc}")
            continue
        meta = project_meta(root, pid)
        open_comment_counts: dict[str, int] = {}
        for item in read_comments(root, pid):
            if item.get("status") == "open" and isinstance(item.get("file"), str):
                fname = item["file"]
                open_comment_counts[fname] = open_comment_counts.get(fname, 0) + 1

        project = {
            "id": pid,
            "name": str(meta.get("name") or pid),
            "desc": str(meta.get("desc") or ""),
            "count": 0,
        }
        for name in names:
            if name.startswith(("_", ".")) or not name.endswith(".html"):
                continue
            try:
                html_filename(name)
                data, info = root.read(f"{directory}/{name}")
                parsed = MetadataParser(data.decode("utf-8", errors="replace")).metadata(name, info.st_mtime)
            except (OSError, ValueError) as exc:
                warn(f"跳过作品 {directory}/{name}: {exc}")
                continue
            thumb_url = None
            if thumbs_exists:
                try:
                    if root.check_file(f"_thumbs/{pid}/{name}.png") is not None:
                        thumb_url = "/".join(quote(part, safe="") for part in ("_thumbs", pid, f"{name}.png"))
                except LibraryError:
                    thumb_url = None
            artifacts.append({
                "project": pid,
                "projectName": project["name"],
                "file": name,
                "url": "/".join(quote(part, safe="") for part in ("projects", pid, name)),
                "viewerUrl": f"viewer.html?project={quote(pid, safe='')}&file={quote(name, safe='')}",
                "thumbUrl": thumb_url,
                "openComments": open_comment_counts.get(name, 0),
                **parsed,
            })
            project["count"] += 1
        projects.append(project)
    return {
        "generated": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "libraryId": hashlib.sha256(str(root.path).encode("utf-8")).hexdigest()[:24],
        "projects": projects,
        "artifacts": artifacts,
    }


def sync(root: SafeRoot) -> dict:
    """以库目录锁串行执行输出检查、扫描和原子刷新，避免旧快照覆盖新索引。"""
    # 独立 open 而非 dup/root.fd，保证共享 SafeRoot 的线程也使用不同的锁所有权。
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root.fd)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        root.check_file("registry.json")
        data = build(root)
        root.write_json("registry.json", data)
    finally:
        # 关闭独立描述符即释放锁；异常或进程退出不遗留锁文件。
        os.close(fd)
    print(f"✓ {len(data['projects'])} 个项目 / {len(data['artifacts'])} 个作品 → registry.json")
    return data


def sync_created(root: SafeRoot, relative: str, label: str) -> None:
    """同步新写入内容；失败时保留文件并报告只刷新索引的恢复命令。"""
    try:
        sync(root)
    except (OSError, ValueError, UnicodeError) as exc:
        command = shlex.join(["python3", str(SKILL_DIR / "scripts/sync.py"), str(root.path)])
        raise LibraryError(
            f"部分成功：{label}已落盘并保留: {root.path / relative}\n"
            f"索引同步失败: {exc}\n"
            f"不要重复新建；修复同步错误后仅运行恢复命令:\n{command}"
        ) from exc


def scaffold_sources(sources: SafeRoot | None = None) -> list[tuple[str, str]]:
    """返回库壳（画廊/工作台/说明）、离线运行时与五类模板的源文件映射。"""
    items: list[tuple[str, str]] = [
        ("assets/gallery.html", "index.html"),
        ("README.playground.md", "README.md"),
    ]
    if sources is not None:
        if sources.check_file("assets/viewer.html") is not None:
            items.append(("assets/viewer.html", "viewer.html"))
        vendor_info = sources.info("assets/vendor")
        if vendor_info is not None and stat.S_ISDIR(vendor_info.st_mode):
            for name in sources.names("assets/vendor"):
                if name.startswith("."):
                    continue
                if any(name.lower().endswith(ext) for ext in VENDOR_EXTENSIONS):
                    items.append((f"assets/vendor/{name}", f"_vendor/{name}"))
    else:
        items.append(("assets/viewer.html", "viewer.html"))
    items.extend((f"assets/template-{kind}.html", f"_templates/{kind}.html") for kind in KINDS)
    return items


def initialize(root: SafeRoot, update: bool = False, dry_run: bool = False,
               refresh_templates: bool = False, backup: bool = False) -> None:
    """幂等补齐库；默认保留模板、不备份，刷新模板和备份分别显式启用。"""
    if (refresh_templates or backup) and not update:
        raise LibraryError("刷新已有模板或备份仅适用于显式 update 操作")
    root.check_file("registry.json")
    for directory in ("projects", "_templates", "_vendor"):
        info = root.info(directory)
        if info is not None and not stat.S_ISDIR(info.st_mode):
            raise LibraryError(f"不是目录: {directory}")
    plans = []
    needs_vendor_dir = False
    with SafeRoot(SKILL_DIR) as sources:
        for source, destination in scaffold_sources(sources):
            existing = root.check_file(destination)
            is_shell = destination in ("index.html", "viewer.html", "README.md") or destination.startswith("_vendor/")
            if existing is None or (update and (refresh_templates or is_shell)):
                if destination.startswith("_vendor/"):
                    needs_vendor_dir = True
                plans.append((destination, sources.read(source)[0], existing is not None))
    if dry_run:
        for destination, _, exists in plans:
            action = ("备份并更新" if backup else "更新") if exists else "新增"
            print(f"计划{action}: {destination}")
        return
    root.mkdir("projects")
    root.mkdir("_templates")
    if needs_vendor_dir:
        root.mkdir("_vendor")
    # 只有显式要求才备份；所有输入预读成功后进行，备份失败时绝不替换原文件。
    if update and backup:
        backup_dir = "_backups/" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") + "-" + uuid.uuid4().hex[:8]
        replacements = [(dst, data) for dst, data, exists in plans if exists]
        if replacements:
            root.mkdir(backup_dir)
            for destination, _ in replacements:
                if "/" in destination:
                    root.mkdir(f"{backup_dir}/{destination.rsplit('/', 1)[0]}")
                root.exclusive(f"{backup_dir}/{destination}", root.read(destination)[0])
            print(f"已备份旧库壳: {root.path / backup_dir}")
    for destination, data, existing in plans:
        if existing:
            root.atomic(destination, data)
        else:
            root.exclusive(destination, data)
        print(f"{'更新' if existing else '创建'}: {destination}")
    # init 只补缺失文件；已有派生表需要刷新时显式运行 sync。
    if root.check_file("registry.json") is None:
        sync(root)


def new_project(root: SafeRoot, pid: str, name: str) -> None:
    """仅为新目录创建待填写文档；更新显示名时保留已有文档、元数据和作品。"""
    project_id(pid)
    root.check_file("registry.json")
    directory = f"projects/{pid}"
    info = root.info(directory)
    created = False
    contexts = []
    if info is None:
        # 两份资源全部预读后再建目录，缺源时不留下半创建的项目。
        with SafeRoot(SKILL_DIR) as sources:
            for source, destination in (("project-design.md", "DESIGN.md"),
                                        ("project-prototypes.md", "PROTOTYPES.md")):
                contexts.append((destination, sources.read(f"assets/{source}")[0]))
        with root.parent(directory, create=True) as (fd, leaf):
            try:
                os.mkdir(leaf, dir_fd=fd)
                created = True
            except FileExistsError:
                pass
        info = root.info(directory)
    if info is None or not stat.S_ISDIR(info.st_mode):
        raise LibraryError(f"不是目录: {directory}")
    meta = project_meta(root, pid, strict=True)
    # 仅本次实际创建的目录写入文档；并发创建者或旧项目不自动补写。
    if created:
        for destination, data in contexts:
            root.exclusive(f"{directory}/{destination}", data)
    meta["name"] = name
    metadata_path = f"{directory}/.project.json"
    root.write_json(metadata_path, meta)
    sync_created(root, metadata_path, "项目元数据")
    print(f"项目就绪: {root.path / 'projects' / pid}")
    try:
        if root.info("index.html") is None:
            print("提示: 当前库尚未初始化画廊，预览前请先运行 init-playground.sh")
    except LibraryError:
        pass


def new_artifact(root: SafeRoot, pid: str, kind: str, title: str, filename: str | None) -> str:
    """按项目、库、技能顺序选择模板，并排他创建作品。"""
    project_id(pid)
    if kind not in KINDS:
        raise LibraryError(f"未知 kind: {kind!r}；允许 {', '.join(KINDS)}")
    if filename:
        html_filename(filename)
    root.check_file("registry.json")
    directory = f"projects/{pid}"
    info = root.info(directory)
    if info is None or not stat.S_ISDIR(info.st_mode):
        raise LibraryError(f"项目不存在: {pid}（先跑 new-project.sh）")
    project_meta(root, pid, strict=True)
    template = None
    for candidate in (f"{directory}/_templates/{kind}.html", f"_templates/{kind}.html"):
        if root.check_file(candidate) is not None:
            template = root.read(candidate)[0]
            break
    if template is None:
        with SafeRoot(SKILL_DIR) as sources:
            template = sources.read(f"assets/template-{kind}.html")[0]
    content = render_template(template.decode("utf-8"), kind, title).encode("utf-8")
    if filename:
        root.exclusive(f"{directory}/{filename}", content)
    else:
        stamp = datetime.now().strftime("%Y%m%d")
        number = 1
        while True:
            filename = f"{stamp}-{kind}-{number}.html"
            try:
                root.exclusive(f"{directory}/{filename}", content)
                break
            except FileExistsError:
                number += 1
    sync_created(root, f"{directory}/{filename}", "作品 HTML")
    print(f"已创建: {root.path / directory / filename}")
    return filename


def cli(command: str | None = None, argv: list[str] | None = None) -> int:
    """保留旧位置参数接口，并统一友好的失败输出。"""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "sync", "update", "project", "artifact"):
        sub = commands.add_parser(name)
        if name in ("init", "sync", "update"):
            sub.add_argument("root", nargs="?", help="库根；省略时读取 UI_PROTOTYPE_ROOT，空值回退 ~/artifacts")
        else:
            sub.add_argument("root")
        if name == "update":
            sub.add_argument("--dry-run", action="store_true", help="只打印计划，不创建备份或改动文件")
            sub.add_argument("--refresh-templates", action="store_true", help="替换库级五模板；不修改项目模板或作品，不自动备份")
            sub.add_argument("--backup", action="store_true", help="显式备份将被替换的文件；默认不备份")
        if name in ("project", "artifact"):
            sub.add_argument("id")
        if name == "project":
            sub.add_argument("name", nargs="?")
        elif name == "artifact":
            sub.add_argument("kind")
            sub.add_argument("title", nargs="?", default="新建作品")
            sub.add_argument("filename", nargs="?")
    args = parser.parse_args(([command] if command else []) + (sys.argv[1:] if argv is None else argv))
    try:
        if args.command in ("project", "artifact"):
            project_id(args.id)
        selected_root = args.root if args.root is not None else default_root()
        with SafeRoot(selected_root, create=args.command in ("init", "project")) as root:
            if args.command in ("init", "update"):
                initialize(root, update=args.command == "update", dry_run=getattr(args, "dry_run", False),
                           refresh_templates=getattr(args, "refresh_templates", False),
                           backup=getattr(args, "backup", False))
                print("预览命令: " + shlex.join(["python3", str(SKILL_DIR / "scripts/serve.py"),
                                                str(root.path), "--port", "4321"]))
            elif args.command == "sync":
                sync(root)
            elif args.command == "project":
                new_project(root, args.id, args.name if args.name is not None else args.id)
            else:
                new_artifact(root, args.id, args.kind, args.title, args.filename)
        return 0
    except (OSError, ValueError, UnicodeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(cli())
