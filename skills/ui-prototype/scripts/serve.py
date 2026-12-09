#!/usr/bin/env python3
"""本地原型工作台回环服务：白名单静态资源、受保护同源写 API、自动监听与 SSE 热刷新。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import queue
import stat
import sys
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlsplit

from library import (
    KINDS,
    VENDOR_EXTENSIONS,
    LibraryError,
    MetadataParser,
    SafeRoot,
    bundle_standalone_html,
    default_root,
    html_filename,
    mutate_comments,
    new_artifact,
    new_project,
    next_version_filename,
    project_id,
    project_meta,
    read_comments,
    safe_asset_filename,
    sync,
    update_css_tokens,
    update_html_metadata,
)
import thumbs

PROJECT_ASSET_EXTENSIONS = (".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".css", ".js", ".json")
MAX_API_BODY = 256 * 1024

CSP = "; ".join((
    "default-src 'none'",
    "script-src 'self' 'unsafe-inline'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "frame-src 'self'",
    "frame-ancestors 'self'",
    "form-action 'none'",
    "object-src 'none'",
    "base-uri 'none'",
    "worker-src 'none'",
    "manifest-src 'none'",
))

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".woff2": "font/woff2",
    ".md": "text/markdown; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def content_type_for(relative: str) -> str:
    """根据白名单相对路径后缀返回严格的 Content-Type。"""
    lower = relative.lower()
    for ext, mime in MIME_TYPES.items():
        if lower.endswith(ext):
            return mime
    return "application/octet-stream"


def request_file(target: str) -> str:
    """单次解码请求路径并执行白名单检查，不将 URL 直接拼接成磁盘路径。"""
    if not target.startswith("/") or target.startswith("//") or any(ord(c) < 32 for c in target):
        raise LibraryError("非法请求路径")
    parsed = urlsplit(target)
    if parsed.scheme or parsed.netloc or parsed.fragment:
        raise LibraryError("非法请求路径")
    path = unquote(parsed.path, encoding="utf-8", errors="strict")
    if path == "/":
        return "index.html"
    pieces = SafeRoot.parts(path[1:])
    if any(piece.startswith(".") or piece == "_backups" for piece in pieces):
        raise LibraryError("禁止隐藏文件及备份目录")
    if pieces in (["index.html"], ["viewer.html"], ["registry.json"]):
        return "/".join(pieces)
    if len(pieces) == 2 and pieces[0] == "_templates":
        html_filename(pieces[1])
        return "/".join(pieces)
    if len(pieces) == 2 and pieces[0] == "_vendor":
        safe_asset_filename(pieces[1], VENDOR_EXTENSIONS)
        return "/".join(pieces)
    if len(pieces) == 3 and pieces[0] == "_thumbs":
        project_id(pieces[1])
        if not pieces[2].endswith(".png"):
            raise LibraryError("缩略图必须是 PNG")
        html_filename(pieces[2][:-4])
        return "/".join(pieces)
    if len(pieces) in (3, 4) and pieces[0] == "projects":
        project_id(pieces[1])
        if len(pieces) == 3:
            html_filename(pieces[2])
            return "/".join(pieces)
        if pieces[2] == "_templates":
            html_filename(pieces[3])
            return "/".join(pieces)
        if pieces[2] == "assets":
            safe_asset_filename(pieces[3], PROJECT_ASSET_EXTENSIONS)
            return "/".join(pieces)
    raise LibraryError("非白名单路径")


def _snapshot_projects(root: SafeRoot) -> dict[str, tuple[int, int]]:
    """采集 projects 目录下相关文件的 (mtime_ns, size) 轻量快照用于变更感知。"""
    snap: dict[str, tuple[int, int]] = {}
    try:
        pinfo = root.info("projects")
        if pinfo is None or not stat.S_ISDIR(pinfo.st_mode):
            return snap
        for pid in root.names("projects"):
            try:
                project_id(pid)
            except LibraryError:
                continue
            pdir = f"projects/{pid}"
            try:
                dinfo = root.info(pdir)
                if dinfo is None or not stat.S_ISDIR(dinfo.st_mode):
                    continue
                for name in root.names(pdir):
                    if name.endswith(".html") or name in (".project.json", ".comments.json", "DESIGN.md", "PROTOTYPES.md"):
                        finfo = root.info(f"{pdir}/{name}")
                        if finfo is not None and stat.S_ISREG(finfo.st_mode):
                            snap[f"{pid}/{name}"] = (finfo.st_mtime_ns, finfo.st_size)
            except (OSError, LibraryError):
                continue
    except (OSError, LibraryError):
        pass
    return snap


class PreviewServer(ThreadingHTTPServer):
    """持有固定目录描述符的回环 HTTP 服务，支持可选后台文件监听、SSE 与缩略图队列。"""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, root: SafeRoot, port: int, watch: bool = False, auto_thumbs: bool = False):
        self.root = root
        self.stop_event = threading.Event()
        self._sub_lock = threading.Lock()
        self._subscribers: set[queue.Queue] = set()
        self._thumb_trigger = threading.Event()
        self._watch_enabled = watch
        self._auto_thumbs_enabled = auto_thumbs
        super().__init__(("127.0.0.1", port), PreviewHandler)

        if watch:
            self._watch_thread = threading.Thread(target=self._watch_loop, name="ui-proto-watch", daemon=True)
            self._watch_thread.start()
        if auto_thumbs:
            self._thumb_thread = threading.Thread(target=self._thumb_loop, name="ui-proto-thumbs", daemon=True)
            self._thumb_thread.start()
            self._thumb_trigger.set()

    def subscribe(self) -> queue.Queue:
        """注册一个新的 SSE 客户端事件队列。"""
        q: queue.Queue = queue.Queue(maxsize=16)
        with self._sub_lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        """注销已断开的 SSE 客户端事件队列。"""
        with self._sub_lock:
            self._subscribers.discard(q)

    def broadcast(self, event_name: str = "update", payload: dict | None = None) -> None:
        """向所有在线 SSE 客户端广播变更事件，不阻塞请求线程。"""
        message = (event_name, payload or {"ts": int(time.time() * 1000)})
        with self._sub_lock:
            targets = list(self._subscribers)
        for q in targets:
            try:
                q.put_nowait(message)
            except queue.Full:
                pass

    def request_thumbs(self) -> None:
        """通知后台缩略图线程异步检查并补全缩略图。"""
        if self._auto_thumbs_enabled:
            self._thumb_trigger.set()

    def _watch_loop(self) -> None:
        """每 1 秒检查 projects 变化，自动同步 registry.json 并推送热刷新事件。"""
        last = _snapshot_projects(self.root)
        while not self.stop_event.wait(1.0):
            current = _snapshot_projects(self.root)
            if current != last:
                last = current
                try:
                    sync(self.root)
                    self.broadcast("update", {"ts": int(time.time() * 1000), "source": "watch"})
                    self.request_thumbs()
                except (OSError, ValueError):
                    pass

    def _thumb_loop(self) -> None:
        """单工作线程按需批量生成真实静态缩略图，避免并发启动多个无头浏览器。"""
        while not self.stop_event.is_set():
            triggered = self._thumb_trigger.wait(timeout=2.0)
            if self.stop_event.is_set():
                break
            if not triggered:
                continue
            # 短暂防抖，合并连续保存操作。
            if self.stop_event.wait(0.4):
                break
            self._thumb_trigger.clear()
            try:
                if self.root.check_file("registry.json") is None:
                    data = sync(self.root)
                else:
                    data = json.loads(self.root.read("registry.json")[0].decode("utf-8"))
                artifacts = data.get("artifacts") if isinstance(data, dict) else None
                if not isinstance(artifacts, list) or not artifacts:
                    continue
                base_url = f"http://127.0.0.1:{self.server_address[1]}"
                updated = thumbs.ensure_library_thumbs(self.root, base_url, artifacts)
                if updated > 0:
                    self.broadcast("update", {"ts": int(time.time() * 1000), "source": "thumbs"})
            except (OSError, ValueError):
                pass

    def server_close(self) -> None:
        """优雅通知后台监听、缩略图与 SSE 连接退出。"""
        self.stop_event.set()
        self._thumb_trigger.set()
        self.broadcast("shutdown", {})
        super().server_close()


class PreviewHandler(BaseHTTPRequestHandler):
    """提供受限静态文件读取、SSE 事件流与受同源请求头保护的本地工作台 API。"""

    server_version = "UIPrototype/2"
    sys_version = ""

    def end_headers(self):
        """统一为响应附加严格隔离与缓存控制头。"""
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def valid_host(self) -> bool:
        """约束 Host，防止域名重绑定把本地预览当成远程服务。"""
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1:
            return False
        port = self.server.server_address[1]
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed.update(("127.0.0.1", "localhost"))
        return hosts[0].lower() in allowed

    def check_origin_guard(self, require_client_header: bool = False) -> bool:
        """校验回环 Host、禁跨站请求，并在写操作上强制要求前端自定义请求头。"""
        if not self.valid_host() or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.send_error(403, "Forbidden")
            return False
        if require_client_header and self.headers.get("X-UI-Prototype-Client") != "1":
            self.send_json(403, {"error": "缺少 X-UI-Prototype-Client 请求头"})
            return False
        return True

    def send_json(self, status: int, payload: dict | list) -> None:
        """以 UTF-8 发送 JSON 响应。"""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def read_json_body(self) -> dict:
        """解析限制大小以内的 JSON 请求体。"""
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError as exc:
            raise LibraryError("无效 Content-Length") from exc
        if length <= 0 or length > MAX_API_BODY:
            raise LibraryError("请求体为空或超出 256KB 限制")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise LibraryError("请求体必须是 JSON 对象")
        return data

    def handle_sse(self, query: dict[str, list[str]]) -> None:
        """推送实时刷新事件；带 once=1 参数时发送首帧即关闭，方便自动化校验。"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            self.wfile.write(b": connected\n\n")
            if query.get("once", [""])[0] == "1":
                self.wfile.write(b'event: ready\ndata: {"ok": true}\n\n')
                self.wfile.flush()
                return
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

        q = self.server.subscribe()
        try:
            while not self.server.stop_event.is_set():
                try:
                    event_name, payload = q.get(timeout=15.0)
                    if event_name == "shutdown":
                        break
                    chunk = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.server.unsubscribe(q)

    def handle_api_get(self, path: str, query: dict[str, list[str]]) -> None:
        """处理工作台只读 API（SSE、项目规范、批注、独立打包与实时截图）。"""
        if not self.check_origin_guard(require_client_header=False):
            return
        if path == "/api/events":
            self.handle_sse(query)
            return
        try:
            if path == "/api/context":
                pid = project_id((query.get("project") or [""])[0])
                pdir = f"projects/{pid}"
                info = self.server.root.info(pdir)
                if info is None or not stat.S_ISDIR(info.st_mode):
                    self.send_json(404, {"error": f"项目不存在: {pid}"})
                    return
                meta = project_meta(self.server.root, pid)
                design = ""
                prototypes = ""
                if self.server.root.check_file(f"{pdir}/DESIGN.md") is not None:
                    design = self.server.root.read(f"{pdir}/DESIGN.md")[0].decode("utf-8", errors="replace")
                if self.server.root.check_file(f"{pdir}/PROTOTYPES.md") is not None:
                    prototypes = self.server.root.read(f"{pdir}/PROTOTYPES.md")[0].decode("utf-8", errors="replace")
                self.send_json(200, {"project": pid, "meta": meta, "design": design, "prototypes": prototypes})
                return

            if path == "/api/comments":
                pid = project_id((query.get("project") or [""])[0])
                file_filter = (query.get("file") or [""])[0]
                if file_filter:
                    html_filename(file_filter)
                items = read_comments(self.server.root, pid)
                if file_filter:
                    items = [c for c in items if c.get("file") == file_filter]
                self.send_json(200, {"project": pid, "comments": items})
                return

            if path == "/api/bundle":
                pid = project_id((query.get("project") or [""])[0])
                fname = html_filename((query.get("file") or [""])[0])
                data = bundle_standalone_html(self.server.root, pid, fname)
                stem = fname[:-5]
                download_name = f"{stem}-standalone.html"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Disposition", f"attachment; filename=\"artifact.html\"; filename*=UTF-8''{quote(download_name)}")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/screenshot":
                pid = project_id((query.get("project") or [""])[0])
                fname = html_filename((query.get("file") or [""])[0])
                if self.server.root.check_file(f"projects/{pid}/{fname}") is None:
                    self.send_json(404, {"error": "作品不存在"})
                    return
                width = int((query.get("width") or ["1280"])[0])
                height = int((query.get("height") or ["960"])[0])
                port = self.server.server_address[1]
                target_url = f"http://127.0.0.1:{port}/projects/{quote(pid, safe='')}/{quote(fname, safe='')}"
                png = thumbs.capture_url_png(target_url, width=width, height=height)
                if png is None and self.server.root.check_file(f"_thumbs/{pid}/{fname}.png") is not None:
                    png = self.server.root.read(f"_thumbs/{pid}/{fname}.png")[0]
                if png is None:
                    self.send_json(503, {"error": "未检测到本机无头浏览器，无法生成 PNG 截图"})
                    return
                download_name = f"{fname[:-5]}.png"
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Disposition", f"attachment; filename=\"artifact.png\"; filename*=UTF-8''{quote(download_name)}")
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)
                return

            self.send_json(404, {"error": "未知 API 路径"})
        except (OSError, ValueError, UnicodeError) as exc:
            self.send_json(400, {"error": str(exc)})

    def handle_api_post(self, path: str) -> None:
        """处理受保护的本地工作台写 API（置顶、重命名、状态、建稿、归档、批注、调参写回）。"""
        if not self.check_origin_guard(require_client_header=True):
            return
        try:
            body = self.read_json_body()
            root: SafeRoot = self.server.root

            if path == "/api/artifact-meta":
                pid = project_id(str(body.get("project") or ""))
                fname = html_filename(str(body.get("file") or ""))
                rel = f"projects/{pid}/{fname}"
                raw, _ = root.read(rel)
                text = raw.decode("utf-8", errors="replace")
                pinned = body.get("pinned") if isinstance(body.get("pinned"), bool) else None
                title = str(body["title"]) if "title" in body and body["title"] is not None else None
                status = str(body["status"]) if "status" in body and body["status"] is not None else None
                kind = str(body["kind"]) if "kind" in body and body["kind"] is not None else None
                updated = update_html_metadata(text, title=title, pinned=pinned, status=status, kind=kind)
                root.atomic(rel, updated.encode("utf-8"))
                sync(root)
                self.server.broadcast("update", {"ts": int(time.time() * 1000), "project": pid, "file": fname})
                self.send_json(200, {"ok": True, "project": pid, "file": fname})
                return

            if path == "/api/artifacts":
                pid = project_id(str(body.get("project") or ""))
                project_name = str(body.get("projectName") or "").strip()
                pdir = f"projects/{pid}"
                if root.info(pdir) is None:
                    if not project_name:
                        project_name = pid
                    new_project(root, pid, project_name)
                base_file = str(body.get("baseFile") or "").strip()
                if base_file:
                    html_filename(base_file)
                    src_raw, _ = root.read(f"{pdir}/{base_file}")
                    src_text = src_raw.decode("utf-8", errors="replace")
                    parsed = MetadataParser(src_text).metadata(base_file, 0)
                    new_name = next_version_filename(root.names(pdir), base_file, parsed["group"])
                    title = str(body.get("title") or "").strip() or parsed["title"]
                    # 新派生版本重置为 draft，避免沿用旧稿已确认状态。
                    cloned = update_html_metadata(src_text, title=title, status="draft")
                    root.exclusive(f"{pdir}/{new_name}", cloned.encode("utf-8"))
                    sync(root)
                    created_file = new_name
                else:
                    kind = str(body.get("kind") or "hifi").strip().lower()
                    if kind not in KINDS:
                        raise LibraryError(f"未知 kind: {kind!r}")
                    title = str(body.get("title") or "新建作品").strip() or "新建作品"
                    filename = str(body.get("filename") or "").strip() or None
                    created_file = new_artifact(root, pid, kind, title, filename)
                self.server.request_thumbs()
                self.server.broadcast("update", {"ts": int(time.time() * 1000), "project": pid, "file": created_file})
                viewer_url = f"viewer.html?project={quote(pid, safe='')}&file={quote(created_file, safe='')}"
                self.send_json(200, {"ok": True, "project": pid, "file": created_file, "viewerUrl": viewer_url})
                return

            if path == "/api/archive":
                pid = project_id(str(body.get("project") or ""))
                fname = html_filename(str(body.get("file") or ""))
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                archived = f"_archived-{stamp}-{fname}"
                root.rename_in_dir(f"projects/{pid}/{fname}", f"projects/{pid}/{archived}")
                sync(root)
                self.server.broadcast("update", {"ts": int(time.time() * 1000), "project": pid, "file": fname})
                self.send_json(200, {"ok": True, "archived": archived})
                return

            if path == "/api/comments":
                pid = project_id(str(body.get("project") or ""))
                comments = mutate_comments(root, pid, body)
                sync(root)
                self.server.broadcast("update", {"ts": int(time.time() * 1000), "project": pid})
                self.send_json(200, {"ok": True, "comments": comments})
                return

            if path == "/api/tokens":
                pid = project_id(str(body.get("project") or ""))
                fname = html_filename(str(body.get("file") or ""))
                tokens = body.get("tokens")
                save_as_new = bool(body.get("saveAsNewVersion"))
                pdir = f"projects/{pid}"
                rel = f"{pdir}/{fname}"
                raw, _ = root.read(rel)
                text = raw.decode("utf-8", errors="replace")
                parsed = MetadataParser(text).metadata(fname, 0)
                updated_text = update_css_tokens(text, tokens)
                # 已确认稿默认自动派生新版本，不覆盖历史定稿。
                if save_as_new or parsed["status"] == "confirmed":
                    target_file = next_version_filename(root.names(pdir), fname, parsed["group"])
                    updated_text = update_html_metadata(updated_text, status="draft")
                    root.exclusive(f"{pdir}/{target_file}", updated_text.encode("utf-8"))
                else:
                    target_file = fname
                    root.atomic(rel, updated_text.encode("utf-8"))
                sync(root)
                self.server.request_thumbs()
                self.server.broadcast("update", {"ts": int(time.time() * 1000), "project": pid, "file": target_file})
                viewer_url = f"viewer.html?project={quote(pid, safe='')}&file={quote(target_file, safe='')}"
                self.send_json(200, {"ok": True, "project": pid, "file": target_file, "viewerUrl": viewer_url})
                return

            self.send_json(404, {"error": "未知 API 路径"})
        except FileExistsError as exc:
            self.send_json(409, {"error": f"目标文件已存在: {exc}"})
        except FileNotFoundError as exc:
            self.send_json(404, {"error": f"文件不存在: {exc}"})
        except (OSError, ValueError, UnicodeError) as exc:
            self.send_json(400, {"error": str(exc)})

    def serve_file(self, body: bool) -> None:
        """安全读取白名单普通文件；不重定向、不列目录、不泄露磁盘路径。"""
        if not self.valid_host() or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.send_error(403, "Forbidden")
            return
        try:
            relative = request_file(self.path)
            data, _ = self.server.root.read(relative)
        except (OSError, ValueError, UnicodeError):
            self.send_error(404, "Not Found")
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type_for(relative))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if body:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_GET(self):
        """路由 API 只读请求或静态白名单文件。"""
        parsed = urlsplit(self.path)
        if parsed.path.startswith("/api/"):
            self.handle_api_get(parsed.path, parse_qs(parsed.query, keep_blank_values=False))
            return
        self.serve_file(True)

    def do_HEAD(self):
        """仅返回与静态 GET 相同的响应头。"""
        self.serve_file(False)

    def do_POST(self):
        """仅允许 /api/* 工作台同源写请求；其他路径一律 501 拒绝。"""
        parsed = urlsplit(self.path)
        if not parsed.path.startswith("/api/"):
            self.send_error(501, "Unsupported method ('POST')")
            return
        self.handle_api_post(parsed.path)

    def log_message(self, format, *args):
        """日志写入 stderr，stdout 首行留给实际监听 URL。"""
        super().log_message(format, *args)


def main(argv: list[str] | None = None) -> int:
    """前台启动服务；端口冲突直接报错，不寻找或终止其他进程。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", help="库根；省略时读取 UI_PROTOTYPE_ROOT，空值回退 ~/artifacts")
    parser.add_argument("--port", type=int, default=4321)
    parser.add_argument("--no-watch", action="store_true", help="禁用自动监听文件变化与热刷新")
    parser.add_argument("--no-thumbs", action="store_true", help="禁用后台无头浏览器缩略图抓取")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("端口必须在 0 到 65535 之间")
    try:
        selected_root = args.root if args.root is not None else default_root()
        with SafeRoot(selected_root) as root:
            with PreviewServer(
                root,
                args.port,
                watch=not args.no_watch,
                auto_thumbs=not args.no_thumbs,
            ) as server:
                print(f"http://127.0.0.1:{server.server_address[1]}/", flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
        return 0
    except (OSError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
