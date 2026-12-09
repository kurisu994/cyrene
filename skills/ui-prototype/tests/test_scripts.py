"""仅在 TemporaryDirectory 中回归脚本边界、元信息和只读预览服务。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime
import errno
import fcntl
import http.client
import io
import json
import os
from pathlib import Path
import queue
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import quote

SCRIPTS = Path(__file__).absolute().parents[1] / "scripts"
# 测试及其子进程都不在真实技能目录写入字节码。
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.path.insert(0, str(SCRIPTS))
import library
import serve

TEMPLATE = '''<!doctype html><html lang="zh-CN" data-kind="hifi" data-pinned="true">
<head><title>模板标题</title><meta name="description" content="模板说明"></head>
<body>MARKER<script>document.body.dataset.ready = 'yes';</script></body></html>'''


def create_for_sync_race(root, operation, label):
    """走完整创建流程，覆盖项目、指定文件名和自动编号作品。"""
    if operation == "project":
        library.new_project(root, "project-" + label, "项目-" + label)
    else:
        library.new_artifact(root, "demo", "doc", operation + "-" + label,
                             label + ".html" if operation == "named" else None)


@contextmanager
def coordinate_sync_race(label, notify, resume):
    """冻结 A 的扫描结果，用真实 LOCK_NB 区分 B 被阻塞或已完成，不猜测调度。"""
    original_build, original_flock = library.build, fcntl.flock

    def paused_build(root):
        """让 A 在完整扫描之后、写入索引之前等待父测试放行。"""
        data = original_build(root)
        if label() == "a":
            notify("S")
            resume()
        return data

    def observed_flock(fd, operation):
        """保留真实锁行为，仅在 B 确认竞争时通知父测试。"""
        if label() == "b" and operation == fcntl.LOCK_EX:
            try:
                return original_flock(fd, operation | fcntl.LOCK_NB)
            except BlockingIOError:
                notify("L")
        return original_flock(fd, operation)

    with patch.object(library, "build", new=paused_build), patch.object(fcntl, "flock", new=observed_flock):
        yield


def sync_race_child(skill, root_path, operation, label, notify_fd, resume_fd):
    """子进程在临时库执行真实创建；退出场景绕过 finally 验证内核释放锁。"""
    notify_fd, resume_fd = int(notify_fd), int(resume_fd)
    library.SKILL_DIR = Path(skill)

    def notify(phase):
        """通过专用管道报告屏障，不混入命令行输出。"""
        os.write(notify_fd, phase.encode())

    def resume():
        """等待父测试确认持锁状态；超时只用于失败收敛。"""
        ready, _, _ = select.select([resume_fd], [], [], 10)
        if not ready or os.read(resume_fd, 1) != b"R":
            raise AssertionError("未收到扫描屏障放行信号")
        if operation == "exit":
            os._exit(23)

    try:
        with library.SafeRoot(root_path) as root, coordinate_sync_race(lambda: label, notify, resume):
            if operation == "exit":
                library.sync(root)
            else:
                create_for_sync_race(root, operation, label)
        notify("D")
    finally:
        os.close(notify_fd)
        os.close(resume_fd)


class LibraryCase(unittest.TestCase):
    """为每项测试创建独立库、技能资源和库外哨兵文件。"""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.home = self.base / "fake-home"
        self.home.mkdir()
        # 隔离宿主默认库配置，任何省略 root 的回归都只能落在临时目录。
        environment = patch.dict(os.environ, HOME=str(self.home), UI_PROTOTYPE_ROOT="")
        environment.start()
        self.addCleanup(environment.stop)
        self.root = self.base / "library ' 临时库"
        self.root.mkdir()
        self.skill = self.base / "skill ' 新技能位置"
        (self.skill / "assets").mkdir(parents=True)
        (self.skill / "scripts").mkdir()
        (self.skill / "assets/gallery.html").write_text("<html><head><title>新画廊</title></head></html>")
        (self.skill / "assets/viewer.html").write_text("<html><head><title>新工作台</title></head></html>")
        (self.skill / "assets/vendor").mkdir(parents=True)
        (self.skill / "assets/vendor/artifact-sdk.js").write_text("window.ArtifactStorage = {};\n")
        (self.skill / "README.playground.md").write_text("新说明")
        (self.skill / "assets/project-design.md").write_text("# 设计上下文\n待填写；尚未确认。\n")
        (self.skill / "assets/project-prototypes.md").write_text("# 原型记录\n待填写；尚未确认。\n")
        for kind in library.KINDS:
            (self.skill / f"assets/template-{kind}.html").write_text(TEMPLATE.replace("MARKER", "skill-" + kind))
        for name in ("library.py", "thumbs.py", "serve.py", "sync.py", "update-library.py", "init-playground.sh",
                     "new-project.sh", "new-artifact.sh"):
            shutil.copyfile(SCRIPTS / name, self.skill / "scripts" / name)
        self.outside = self.base / "outside"
        self.outside.mkdir()
        (self.outside / "sentinel.html").write_text("不可修改")
        self.output = io.StringIO()
        self.errors = io.StringIO()
        for redirector in (redirect_stdout(self.output), redirect_stderr(self.errors)):
            redirector.__enter__()
            self.addCleanup(redirector.__exit__, None, None, None)
        self.source_patch = patch.object(library, "SKILL_DIR", self.skill)
        self.source_patch.start()
        self.addCleanup(self.source_patch.stop)
        self.safe = library.SafeRoot(self.root)
        self.addCleanup(self.safe.__exit__)

    def project(self, pid="demo"):
        """创建测试项目并返回目录。"""
        library.new_project(self.safe, pid, "示例")
        return self.root / "projects" / pid

    def snapshot(self):
        """保存库中所有普通文件的内容以验证未覆盖行为。"""
        return {str(path.relative_to(self.root)): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file() and not path.is_symlink()}

    def run_cli(self, name, *args, cwd=None, env=None):
        """通过真实命令行接口运行复制到临时技能目录的脚本。"""
        executable = "bash" if name.endswith(".sh") else sys.executable
        return subprocess.run([executable, str(self.skill / "scripts" / name), *map(str, args)],
                              cwd=cwd or self.base, env=env, capture_output=True, text=True, timeout=10)

    def test_project_ids_reject_reserved_traversal_and_options(self):
        for pid in ("all", "ALL", "_draft", ".hidden", "--help", "-x", "../out", "a/b", "a\\b", "", "中文", "a.b"):
            with self.subTest(pid=pid), self.assertRaises(library.LibraryError):
                library.new_project(self.safe, pid, "名称")
        self.assertEqual(self.snapshot(), {})
        for pid in ("A", "project-1", "p_2", "123"):
            self.assertEqual(library.project_id(pid), pid)

    def test_filename_is_html_basename(self):
        for filename in ("../outside.html", "/tmp/a.html", "a/b.html", "a\\b.html", "x.txt", "x.HTML",
                         ".html", ".hidden.html", "-option.html", "x\x00.html", "a\n.html"):
            with self.subTest(filename=filename), self.assertRaises(library.LibraryError):
                library.html_filename(filename)
        self.assertEqual(library.html_filename("中文 #?&% 1.html"), "中文 #?&% 1.html")

    def test_project_metadata_escaped_and_preserved(self):
        pdir = self.project()
        meta = {"name": "原名", "desc": "保留描述", "extra": {"labels": [1, 2]}}
        (pdir / ".project.json").write_text(json.dumps(meta))
        name = '带引号"与\\反斜杠\n换行'
        library.new_project(self.safe, "demo", name)
        meta["name"] = name
        self.assertEqual(json.loads((pdir / ".project.json").read_text()), meta)
        self.assertEqual(json.loads((self.root / "registry.json").read_text())["projects"][0]["desc"], "保留描述")

    def test_bad_metadata_creation_never_overwrites(self):
        pdir = self.project()
        (pdir / "DESIGN.md").unlink()
        (pdir / "PROTOTYPES.md").unlink()
        for original in (b"{broken", b"[]", b"null", b'"string"', b"1", b"\xff"):
            with self.subTest(original=original):
                (pdir / ".project.json").write_bytes(original)
                before = self.snapshot()
                with self.assertRaises(library.LibraryError):
                    library.new_project(self.safe, "demo", "新名")
                with self.assertRaises(library.LibraryError):
                    library.new_artifact(self.safe, "demo", "hifi", "标题", "new.html")
                self.assertEqual(self.snapshot(), before)

    def test_new_project_copies_context_without_substitution(self):
        """新项目原样复制待填写模板，不把用户名字或确认状态写入文档。"""
        library.new_project(self.safe, "demo", "不要插入文档的名字")
        pdir = self.root / "projects/demo"
        for source, destination in (("project-design.md", "DESIGN.md"),
                                    ("project-prototypes.md", "PROTOTYPES.md")):
            self.assertEqual((pdir / destination).read_bytes(),
                             (self.skill / "assets" / source).read_bytes())

    def test_existing_project_neither_fills_nor_overwrites_context(self):
        """旧目录重复调用及改名都不补文档，也不触碰已有上下文或作品。"""
        pdir = self.root / "projects/demo"
        pdir.mkdir(parents=True)
        (pdir / "user.html").write_text("用户作品")
        # 已有目录不依赖新模板，即使技能资源缺失也允许改名。
        (self.skill / "assets/project-design.md").unlink()
        library.new_project(self.safe, "demo", "原名")
        self.assertFalse((pdir / "DESIGN.md").exists())
        self.assertFalse((pdir / "PROTOTYPES.md").exists())
        (pdir / "DESIGN.md").write_text("用户已确认的设计，不得替换")
        protected = (pdir / "DESIGN.md", pdir / "user.html")
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in protected}
        for name in ("原名", "改名"):
            library.new_project(self.safe, "demo", name)
            self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in protected}, before)
            self.assertFalse((pdir / "PROTOTYPES.md").exists())
        (pdir / "PROTOTYPES.md").write_text("用户原型记录")
        protected += (pdir / "PROTOTYPES.md",)
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in protected}
        library.new_project(self.safe, "demo", "再次改名")
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in protected}, before)

    def test_project_missing_context_source_creates_no_directory(self):
        """任一资源缺失都在创建 projects 或项目目录之前失败。"""
        for source in ("project-design.md", "project-prototypes.md"):
            with self.subTest(source=source):
                path = self.skill / "assets" / source
                content = path.read_bytes()
                path.unlink()
                before = self.snapshot()
                with self.assertRaises(FileNotFoundError):
                    library.new_project(self.safe, "demo", "名称")
                self.assertEqual(self.snapshot(), before)
                self.assertFalse((self.root / "projects").exists())
                path.write_bytes(content)

    def test_project_context_source_symlink_rejected_before_creation(self):
        """项目文档沿用安全资源读取，不跟随库外符号链接。"""
        source = self.skill / "assets/project-prototypes.md"
        source.unlink()
        source.symlink_to(self.outside / "sentinel.html")
        with self.assertRaises(OSError):
            library.new_project(self.safe, "demo", "名称")
        self.assertFalse((self.root / "projects").exists())
        self.assertEqual((self.outside / "sentinel.html").read_text(), "不可修改")

    def fail_sync_cli(self, *args):
        """只让派生索引写入失败，保留作品与元数据实际写入路径。"""
        original = library.SafeRoot.write_json
        def fail_registry(root, path, value):
            """模拟索引更新失败，不阻断项目元数据写入。"""
            if path == "registry.json":
                raise OSError("模拟索引写入失败")
            return original(root, path, value)
        self.errors.seek(0)
        self.errors.truncate()
        with patch.object(library.SafeRoot, "write_json", new=fail_registry):
            result = library.cli(argv=list(map(str, args)))
        self.assertNotEqual(result, 0)
        message = self.errors.getvalue()
        self.assertIn("部分成功", message)
        self.assertIn("已落盘并保留", message)
        self.assertIn("不要重复新建", message)
        self.assertIn("模拟索引写入失败", message)
        self.assertNotIn("Traceback", message)
        command = message.splitlines()[-1]
        self.assertEqual(shlex.split(command),
                         ["python3", str(self.skill / "scripts/sync.py"), str(self.safe.path)])
        return message, command

    def recover_sync(self, command):
        """在临时库执行报错中的 shell 命令，验证引号及重复恢复的幂等性。"""
        before = self.snapshot()
        before.pop("registry.json", None)
        for _ in range(2):
            result = subprocess.run(["bash", "-c", command], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            after = self.snapshot()
            after.pop("registry.json", None)
            self.assertEqual(after, before)
        return json.loads((self.root / "registry.json").read_text())

    def assert_artifact_partial_success(self, filename):
        """作品落盘后同步失败仍报告真实路径，恢复同步不会另建作品。"""
        pdir = self.project()
        before_registry = (self.root / "registry.json").read_bytes()
        args = ["artifact", self.root, "demo", "doc", "标题"]
        if filename is not None:
            args.append(filename)
        message, command = self.fail_sync_cli(*args)
        files = list(pdir.glob("*.html"))
        self.assertEqual(len(files), 1)
        self.assertIn(str(files[0].resolve()), message)
        self.assertIn("作品 HTML", message)
        if filename is not None:
            self.assertEqual(files[0].name, filename)
        self.assertEqual((self.root / "registry.json").read_bytes(), before_registry)
        data = self.recover_sync(command)
        self.assertEqual(len(data["artifacts"]), 1)
        self.assertEqual(data["artifacts"][0]["file"], files[0].name)

    def test_named_artifact_sync_failure_partial_success_and_recovery(self):
        """指定文件名的作品同步失败可以只恢复索引。"""
        self.assert_artifact_partial_success("作品 ' #.html")

    def test_auto_artifact_sync_failure_partial_success_and_recovery(self):
        """自动命名的作品同步失败不要求再次运行新建命令。"""
        self.assert_artifact_partial_success(None)

    def test_project_sync_failure_partial_success_and_recovery(self):
        """项目元数据落盘后的索引失败明确报告路径，并可只恢复索引。"""
        for name in ("首次名称", "修改名称"):
            with self.subTest(name=name):
                message, command = self.fail_sync_cli("project", self.root, "demo", name)
                metadata = self.root / "projects/demo/.project.json"
                self.assertIn(str(metadata.resolve()), message)
                self.assertIn("项目元数据", message)
                self.assertEqual(json.loads(metadata.read_text())["name"], name)
                data = self.recover_sync(command)
                self.assertEqual(len(data["projects"]), 1)
                self.assertEqual(data["projects"][0]["name"], name)

    def test_sync_bad_metadata_warns_and_continues(self):
        for pid, value in (("bad", b"[]"), ("broken", b"{"), ("encoding", b"\xff"), ("good", b'{"name":"OK"}')):
            directory = self.root / "projects" / pid
            directory.mkdir(parents=True)
            (directory / ".project.json").write_bytes(value)
            (directory / "one.html").write_text(TEMPLATE)
        result = library.sync(self.safe)
        self.assertEqual(len(result["artifacts"]), 4)
        self.assertEqual({p["name"] for p in result["projects"]}, {"bad", "broken", "encoding", "OK"})
        self.assertIn("警告", self.errors.getvalue())

    def assert_bad_metadata_isolated(self, content):
        """坏元数据严格写入失败，但不妨碍其他项目创建和全库同步。"""
        pdir = self.project("bad")
        path = pdir / ".project.json"
        path.write_text(content)
        for operation in (lambda: library.new_project(self.safe, "bad", "不要覆盖"),
                          lambda: library.new_artifact(self.safe, "bad", "doc", "不要创建", "bad.html")):
            with self.assertRaises(library.LibraryError):
                operation()
        self.assertEqual(path.read_text(), content)
        self.assertFalse((pdir / "bad.html").exists())
        self.project("good")
        library.new_artifact(self.safe, "good", "doc", "正常作品", "good.html")
        result = json.loads((self.root / "registry.json").read_text())
        self.assertEqual(len(result["projects"]), 2)
        self.assertEqual(result["artifacts"][0]["title"], "正常作品")
        self.assertIn("警告", self.errors.getvalue())

    def test_surrogate_metadata_does_not_block_other_projects(self):
        self.assert_bad_metadata_isolated('{"name":"\\ud800"}')

    def test_deep_metadata_does_not_block_other_projects(self):
        # Python 各版本的 JSON 递归限制不同，稳定复现解码器报错分支，而非硬编码深度阈值。
        content = '{"custom":' + '[' * 10000 + '0' + ']' * 10000 + '}'
        original_loads = json.loads
        def limited_loads(value, *args, **kwargs):
            if value == content:
                raise RecursionError("模拟解码器递归深度限制")
            return original_loads(value, *args, **kwargs)
        with patch.object(library.json, "loads", side_effect=limited_loads):
            self.assert_bad_metadata_isolated(content)

    def test_nonstandard_json_numbers_rejected(self):
        self.assert_bad_metadata_isolated('{"custom":NaN}')

    def test_library_id_stable_private_and_root_specific(self):
        first = library.sync(self.safe)
        second = library.sync(self.safe)
        with library.SafeRoot(self.outside) as other:
            third = library.sync(other)
        self.assertEqual(first["libraryId"], second["libraryId"])
        self.assertNotEqual(first["libraryId"], third["libraryId"])
        self.assertNotIn(str(self.root), json.dumps(first))
        self.assertEqual(len(first["libraryId"]), 24)

    def test_template_precedence_and_component_independent(self):
        pdir = self.project()
        (self.root / "_templates").mkdir()
        (pdir / "_templates").mkdir()
        (self.root / "_templates/hifi.html").write_text(TEMPLATE.replace("MARKER", "root-template"))
        (pdir / "_templates/hifi.html").write_text(TEMPLATE.replace("MARKER", "project-template"))
        for filename, expected in (("project.html", "project-template"), ("root.html", "root-template"), ("skill.html", "skill-hifi")):
            library.new_artifact(self.safe, "demo", "hifi", "标题", filename)
            self.assertIn(expected, (pdir / filename).read_text())
            if filename == "project.html":
                (pdir / "_templates/hifi.html").unlink()
            elif filename == "root.html":
                (self.root / "_templates/hifi.html").unlink()
        library.new_artifact(self.safe, "demo", "component", "组件", "component.html")
        self.assertIn("skill-component", (pdir / "component.html").read_text())

    def test_artifact_unknown_type_or_missing_project_has_no_effect(self):
        self.project()
        before = self.snapshot()
        for pid, kind in (("demo", "unknown"), ("missing", "hifi")):
            with self.assertRaises(library.LibraryError):
                library.new_artifact(self.safe, pid, kind, "标题", "new.html")
        self.assertEqual(self.snapshot(), before)

    def test_exclusive_artifact_and_default_numbering(self):
        pdir = self.project()
        library.new_artifact(self.safe, "demo", "doc", "说明", "existing.html")
        old = (pdir / "existing.html").read_bytes()
        with self.assertRaises(FileExistsError):
            library.new_artifact(self.safe, "demo", "hifi", "覆盖", "existing.html")
        self.assertEqual((pdir / "existing.html").read_bytes(), old)
        stamp = datetime.now().strftime("%Y%m%d")
        (pdir / f"{stamp}-doc-1.html").symlink_to(self.outside / "missing.html")
        first = library.new_artifact(self.safe, "demo", "doc", "一", None)
        second = library.new_artifact(self.safe, "demo", "doc", "二", None)
        self.assertEqual((first, second), (f"{stamp}-doc-2.html", f"{stamp}-doc-3.html"))
        self.assertFalse((self.outside / "missing.html").exists())

    def test_new_project_hints_when_gallery_uninitialized(self):
        """未初始化画廊直接建项目时给出提示且不污染 stderr；已初始化后不再提示。"""
        self.output.seek(0)
        self.output.truncate()
        self.errors.seek(0)
        self.errors.truncate()
        library.new_project(self.safe, "first", "首个项目")
        self.assertIn("init-playground.sh", self.output.getvalue())
        self.assertEqual(self.errors.getvalue(), "")
        library.initialize(self.safe)
        self.output.seek(0)
        self.output.truncate()
        library.new_project(self.safe, "second", "第二个项目")
        self.assertNotIn("init-playground.sh", self.output.getvalue())

    def test_exclusive_concurrent_writers(self):
        self.project()
        def create():
            try:
                self.safe.exclusive("projects/demo/race.html", b"winner")
                return True
            except FileExistsError:
                return False
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(lambda _: create(), range(2)))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual((self.root / "projects/demo/race.html").read_bytes(), b"winner")

    def assert_directory_lock(self, held):
        """独立打开同一库目录，以非阻塞实锁检查占用，关闭后不留任何文件。"""
        fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=self.safe.fd)
        try:
            if held:
                with self.assertRaises(BlockingIOError, msg="同步临界区未持有库目录锁"):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)

    def assert_created_index(self, operation):
        """核对创建结果、磁盘扫描与最终索引逐项一致，而非只检查排他写入。"""
        if operation == "project":
            for label in ("a", "b"):
                pdir = self.root / ("projects/project-" + label)
                self.assertEqual(json.loads((pdir / ".project.json").read_text())["name"], "项目-" + label)
                self.assertTrue((pdir / "DESIGN.md").is_file())
                self.assertTrue((pdir / "PROTOTYPES.md").is_file())
        else:
            titles = [library.MetadataParser(path.read_text()).metadata(path.name, 0)["title"]
                      for path in (self.root / "projects/demo").glob("*.html")]
            for label in ("a", "b"):
                self.assertEqual(titles.count(operation + "-" + label), 1)
        actual = json.loads((self.root / "registry.json").read_text())
        expected = library.build(self.safe)
        for key in ("projects", "artifacts", "libraryId"):
            self.assertEqual(actual[key], expected[key], f"两次创建成功后 registry 的 {key} 与磁盘不一致")
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["projects", "registry.json"])

    @contextmanager
    def sync_child(self, operation, label):
        """仅管理本测试创建的进程与管道，成功或失败都先回收再清理临时库。"""
        notify_read, notify_write = os.pipe()
        resume_read, resume_write = os.pipe()
        process = None
        try:
            code = ("import sys; sys.path.insert(0, sys.argv[1]); "
                    "from test_scripts import sync_race_child; sync_race_child(*sys.argv[2:])")
            process = subprocess.Popen(
                [sys.executable, "-B", "-c", code, str(Path(__file__).absolute().parent),
                 str(self.skill), str(self.root), operation, label, str(notify_write), str(resume_read)],
                cwd=self.base, pass_fds=(notify_write, resume_read),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            os.close(notify_write)
            notify_write = None
            os.close(resume_read)
            resume_read = None
            yield process, notify_read, resume_write
        finally:
            if process is not None:
                if process.poll() is None:
                    process.kill()
                process.communicate(timeout=10)
            for fd in (notify_read, notify_write, resume_read, resume_write):
                if fd is not None:
                    os.close(fd)

    def child_phase(self, fd):
        """等待明确的管道事件；超时视为失败，不用超时推断锁是否生效。"""
        ready, _, _ = select.select([fd], [], [], 10)
        self.assertTrue(ready, "子进程未到达预期屏障")
        phase = os.read(fd, 1).decode()
        self.assertIn(phase, ("S", "L", "D"), "子进程提前退出或屏障协议错误")
        return phase

    def test_sync_shared_root_concurrent_creations(self):
        """共享 SafeRoot 的两线程也必须互斥，直接锁 root.fd 或 dup 都会漏索引。"""
        self.project()
        for operation in ("project", "named", "auto"):
            with self.subTest(operation=operation):
                phases, release, owner = queue.Queue(), threading.Event(), threading.local()

                def resume():
                    """A 保留旧扫描结果，直到 B 已完成或被内核确认为等待锁。"""
                    self.assertTrue(release.wait(10), "未收到线程屏障放行信号")

                def create(label):
                    """在同一个 SafeRoot 上执行完整创建并报告成功。"""
                    owner.label = label
                    create_for_sync_race(self.safe, operation, label)
                    if label == "b":
                        phases.put("D")
                    return "success"

                with coordinate_sync_race(lambda: owner.label, phases.put, resume), \
                        ThreadPoolExecutor(max_workers=2) as workers:
                    try:
                        first = workers.submit(create, "a")
                        self.assertEqual(phases.get(timeout=10), "S")
                        second = workers.submit(create, "b")
                        # 旧实现让 B 完成后才放行 A，确定性复现旧快照覆盖；新实现 B 在锁上等待。
                        phase = phases.get(timeout=10)
                        self.assertIn(phase, ("L", "D"))
                    finally:
                        release.set()
                    self.assertEqual(first.result(timeout=10), "success")
                    self.assertEqual(second.result(timeout=10), "success")
                self.assert_created_index(operation)

    def test_sync_cross_process_concurrent_creations(self):
        """独立 Python 进程按固定先扫描后覆盖时序创建，最终索引必须包含双方。"""
        self.project()
        for operation in ("project", "named", "auto"):
            with self.subTest(operation=operation), self.sync_child(operation, "a") as first:
                self.assertEqual(self.child_phase(first[1]), "S")
                with self.sync_child(operation, "b") as second:
                    self.assertIn(self.child_phase(second[1]), ("L", "D"))
                    os.write(first[2], b"R")
                    for process in (first[0], second[0]):
                        stdout, stderr = process.communicate(timeout=10)
                        self.assertEqual(process.returncode, 0, stdout + stderr)
                        self.assertIn("项目就绪" if operation == "project" else "已创建", stdout)
                self.assert_created_index(operation)

    def test_sync_lock_covers_check_scan_and_atomic_write(self):
        """检查输出、实际枚举、扫描返回、原子替换前后都保持同一临界区。"""
        self.project()
        stages = []

        def guarded(stage, original):
            """在真实操作前后探测锁，不替代扫描或原子写入实现。"""
            def call(*args, **kwargs):
                """记录阶段并验证操作全程处于持锁区间。"""
                self.assert_directory_lock(True)
                stages.append(stage + ":before")
                result = original(*args, **kwargs)
                self.assert_directory_lock(True)
                stages.append(stage + ":after")
                return result
            return call

        with patch.object(self.safe, "check_file", new=guarded("check", self.safe.check_file)), \
                patch.object(library, "build", new=guarded("build", library.build)), \
                patch.object(self.safe, "names", new=guarded("scan", self.safe.names)), \
                patch.object(self.safe, "write_json", new=guarded("write", self.safe.write_json)), \
                patch.object(library.os, "replace", new=guarded("replace", os.replace)):
            library.sync(self.safe)
        for stage in ("check", "build", "scan", "write", "replace"):
            self.assertIn(stage + ":before", stages)
            self.assertIn(stage + ":after", stages)
        self.assertEqual(stages[0], "check:before")
        self.assertEqual(stages[-1], "write:after")
        self.assert_directory_lock(False)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["projects", "registry.json"])

    def test_sync_lock_released_on_each_stage_failure(self):
        """预检、扫描、写入与替换异常均释放锁；中断也保留旧表并清理临时文件。"""
        self.project()
        before = self.snapshot()
        for target, name in ((self.safe, "check_file"), (library, "build"),
                             (self.safe, "write_json"), (library.os, "replace")):
            for error in (OSError, KeyboardInterrupt):
                with self.subTest(stage=name, error=error.__name__):
                    def fail(*args, **kwargs):
                        """确认异常确实发生在持锁阶段，再模拟失败或用户中断。"""
                        self.assert_directory_lock(True)
                        raise error("模拟同步中断")
                    with patch.object(target, name, new=fail), self.assertRaises(error):
                        library.sync(self.safe)
                    self.assert_directory_lock(False)
                    os.fstat(self.safe.fd)
                    self.assertEqual(self.snapshot(), before)
                    self.assertFalse(list(self.root.rglob(".ui-prototype-*.tmp")))
        library.sync(self.safe)
        self.assert_directory_lock(False)

    def test_sync_lock_acquisition_failure_closes_only_independent_fd(self):
        """加锁失败关闭独立描述符，不关闭共享 SafeRoot，也不扫描或修改索引。"""
        self.project()
        before, attempted = self.snapshot(), []

        def fail(fd, operation):
            """记录实际尝试加锁的描述符并模拟系统调用失败。"""
            attempted.append(fd)
            raise OSError("模拟加锁失败")

        with patch.object(fcntl, "flock", new=fail), \
                patch.object(library, "build", wraps=library.build) as build:
            with self.assertRaisesRegex(OSError, "模拟加锁失败"):
                library.sync(self.safe)
            build.assert_not_called()
        self.assertEqual(len(attempted), 1)
        self.assertNotEqual(attempted[0], self.safe.fd)
        with self.assertRaises(OSError) as closed:
            os.fstat(attempted[0])
        self.assertEqual(closed.exception.errno, errno.EBADF)
        os.fstat(self.safe.fd)
        self.assertEqual(self.snapshot(), before)
        self.assert_directory_lock(False)

    def test_sync_process_exit_releases_directory_lock(self):
        """持锁子进程直接退出，不执行 Python 清理也能释放目录锁且不留锁文件。"""
        self.project()
        before = self.snapshot()
        with self.sync_child("exit", "a") as (process, notify_fd, resume_fd):
            self.assertEqual(self.child_phase(notify_fd), "S")
            self.assert_directory_lock(True)
            os.write(resume_fd, b"R")
            process.communicate(timeout=10)
            self.assertEqual(process.returncode, 23)
        self.assert_directory_lock(False)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["projects", "registry.json"])
        library.sync(self.safe)

    def test_title_preserves_backslashes_and_escapes_markup(self):
        pdir = self.project()
        title = r'标题\1\g<name> C:\temp\n <b>& "引号"'
        library.new_artifact(self.safe, "demo", "wireframe", title, "title.html")
        text = (pdir / "title.html").read_text()
        self.assertIn(r"C:\temp\n", text)
        self.assertIn("&lt;b&gt;&amp;", text)
        self.assertNotIn("data-pinned", text)
        result = library.build(self.safe)["artifacts"][0]
        self.assertEqual(result["title"], title)
        self.assertEqual(result["kind"], "wireframe")
        self.assertFalse(result["pinned"])

    def test_parser_real_tags_entities_order_comments_and_long_head(self):
        pdir = self.project()
        text = '''<!-- <html data-kind="doc"><head><title>假的</title></head> -->
<html DATA-KIND='component' data-pinned=YES><head>
<template><title>惰性模板</title><meta name=description content=假的></template>
<script>const decoy = '<title>脚本假的</title>';</script>'''
        text += "<!--" + "padding" * 3000 + "-->"
        text += '''<TITLE>真实 &amp; &#x6807;题</TITLE>
<META content="详情 &quot;引号&quot; &amp;  多行\n  信息" NAME='description'></head>
<body data-kind="doc"><title>正文假的</title><meta name=description content=假的></body></html>'''
        (pdir / "long.html").write_text(text)
        result = library.build(self.safe)["artifacts"][0]
        self.assertEqual(result["title"], "真实 & 标题")
        self.assertEqual(result["desc"], '详情 "引号" & 多行 信息')
        self.assertEqual(result["kind"], "component")
        self.assertTrue(result["pinned"])
        rendered = library.render_template(text, "doc", r"新\1")
        self.assertIn("<title>假的</title>", rendered)
        self.assertEqual(library.MetadataParser(rendered).metadata("x.html", 0)["title"], r"新\1")

    def test_parser_fallback_unknown_kind_and_body_metadata_ignored(self):
        pdir = self.project()
        (pdir / "fallback.html").write_text('<html data-kind="bad"><head></head><body data-pinned="true"><title>错</title><meta name="description" content="错"></body></html>')
        result = library.build(self.safe)["artifacts"][0]
        self.assertEqual((result["title"], result["desc"], result["kind"], result["pinned"]), ("fallback", "", "hifi", False))
        self.assertIn("未知", self.errors.getvalue())

    def test_template_title_insert_and_invalid_template(self):
        text = library.render_template("<html><head></head><body>内容</body></html>", "doc", "补标题")
        self.assertIn("<title>补标题</title></head>", text)
        for source in ("<!--<html><head></head>-->", "<html><body>no head</body>", "<html><head>"):
            with self.subTest(source=source), self.assertRaises(library.LibraryError):
                library.render_template(source, "hifi", "标题")

    def test_malformed_unclosed_title_endtag_does_not_corrupt_template(self):
        """畸形未闭合的 </title 不会算出非法切片，也不会重复拼接正文。"""
        parser = library.MetadataParser("<html><head><title>旧</title")
        self.assertIsNone(parser.title_span)
        with self.assertRaises(library.LibraryError):
            library.render_template("<html><head><title>旧</title", "doc", "新标题")

    def test_urls_encode_each_segment_and_count_only_valid_pages(self):
        pdir = self.project()
        filename = "中文 #?%&.html"
        (pdir / filename).write_text(TEMPLATE)
        (pdir / "_draft.html").write_text(TEMPLATE)
        (pdir / ".hidden.html").write_text(TEMPLATE)
        (pdir / "directory.html").mkdir()
        (pdir / "link.html").symlink_to(self.outside / "sentinel.html")
        result = library.build(self.safe)
        self.assertEqual(result["projects"][0]["count"], 1)
        self.assertEqual(result["artifacts"][0]["url"], "projects/demo/" + quote(filename, safe=""))

    def test_root_symlink_and_ancestor_symlink_rejected(self):
        link = self.base / "link"
        link.symlink_to(self.root, target_is_directory=True)
        (self.root / "child").mkdir()
        for path in (link, link / "child", self.root / ".." / "outside"):
            with self.subTest(path=path), self.assertRaises(library.LibraryError):
                library.SafeRoot(path)

    @unittest.skipUnless(sys.platform == "darwin", "仅 macOS 存在 /var -> /private/var")
    def test_macos_system_var_alias_allowed(self):
        resolved = self.root.resolve()
        alias = Path(str(resolved).replace("/private/var/", "/var/", 1))
        with library.SafeRoot(alias) as safe:
            self.assertEqual(safe.path, resolved)

    def test_project_parent_symlinks_rejected(self):
        (self.root / "projects").symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises((OSError, library.LibraryError)):
            library.new_project(self.safe, "demo", "名称")
        self.assertFalse((self.outside / "demo").exists())

    def test_project_symlink_rejected_and_sync_skips(self):
        (self.root / "projects").mkdir()
        (self.root / "projects/demo").symlink_to(self.outside, target_is_directory=True)
        for action in (lambda: library.new_project(self.safe, "demo", "名称"),
                       lambda: library.new_artifact(self.safe, "demo", "hifi", "标题", "a.html")):
            with self.assertRaises((OSError, library.LibraryError)):
                action()
        self.assertEqual(library.sync(self.safe)["projects"], [])
        self.assertEqual((self.outside / "sentinel.html").read_text(), "不可修改")

    def test_metadata_symlink_never_followed(self):
        pdir = self.project()
        (pdir / ".project.json").unlink()
        target = self.outside / "meta.json"
        target.write_text('{"name":"库外秘密"}')
        (pdir / ".project.json").symlink_to(target)
        with self.assertRaises(library.LibraryError):
            library.new_project(self.safe, "demo", "名称")
        self.assertEqual(library.sync(self.safe)["projects"][0]["name"], "demo")
        self.assertEqual(target.read_text(), '{"name":"库外秘密"}')

    def test_output_symlinks_refuse_existing_and_dangling_targets(self):
        pdir = self.project()
        for exists in (False, True):
            target = self.outside / "output.json"
            if exists:
                target.write_text("sentinel")
            registry = self.root / "registry.json"
            registry.unlink()
            registry.symlink_to(target)
            with self.assertRaises(library.LibraryError):
                library.sync(self.safe)
            with self.assertRaises(library.LibraryError):
                library.new_artifact(self.safe, "demo", "doc", "标题", "new.html")
            self.assertFalse((pdir / "new.html").exists())
            self.assertEqual(target.read_text() if target.exists() else None, "sentinel" if exists else None)
            registry.unlink()
            registry.write_text("{}")
        (pdir / "linked.html").symlink_to(self.outside / "sentinel.html")
        with self.assertRaises(FileExistsError):
            library.new_artifact(self.safe, "demo", "doc", "标题", "linked.html")
        self.assertEqual((self.outside / "sentinel.html").read_text(), "不可修改")

    def test_template_file_and_directory_symlinks_rejected(self):
        pdir = self.project()
        root_templates = self.root / "_templates"
        root_templates.mkdir()
        project_templates = pdir / "_templates"
        project_templates.mkdir()
        for location in (project_templates / "hifi.html", root_templates / "hifi.html"):
            location.symlink_to(self.outside / "sentinel.html")
            with self.assertRaises(library.LibraryError):
                library.new_artifact(self.safe, "demo", "hifi", "标题", "unsafe.html")
            location.unlink()
        project_templates.rmdir()
        project_templates.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(OSError):
            library.new_artifact(self.safe, "demo", "hifi", "标题", "unsafe.html")
        self.assertFalse((pdir / "unsafe.html").exists())

    def test_skill_template_symlink_rejected(self):
        self.project()
        template = self.skill / "assets/template-component.html"
        template.unlink()
        template.symlink_to(self.outside / "sentinel.html")
        with self.assertRaises(OSError):
            library.new_artifact(self.safe, "demo", "component", "标题", "unsafe.html")

    def test_atomic_replace_failure_preserves_original_and_cleans_temp(self):
        self.safe.exclusive("registry.json", b"original")
        with patch.object(library.os, "replace", side_effect=OSError("模拟替换失败")):
            with self.assertRaises(OSError):
                self.safe.write_json("registry.json", {"new": True})
        self.assertEqual((self.root / "registry.json").read_bytes(), b"original")
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["registry.json"])

    def test_exclusive_write_failure_removes_incomplete_file(self):
        with patch.object(library.os, "fsync", side_effect=OSError("模拟磁盘写入失败")):
            with self.assertRaises(OSError):
                self.safe.exclusive("incomplete.html", b"data")
        self.assertFalse((self.root / "incomplete.html").exists())

    def test_init_four_templates_idempotent_only_missing(self):
        library.initialize(self.safe)
        self.assertEqual({p.name for p in (self.root / "_templates").iterdir()}, {kind + ".html" for kind in library.KINDS})
        (self.root / "index.html").write_text("用户画廊")
        (self.root / "_templates/hifi.html").write_text("用户模板")
        before = self.snapshot()
        mtimes = {p: (self.root / p).stat().st_mtime_ns for p in before}
        library.initialize(self.safe)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual({p: (self.root / p).stat().st_mtime_ns for p in before}, mtimes)
        (self.root / "_templates/doc.html").unlink()
        library.initialize(self.safe)
        self.assertEqual(self.snapshot(), before)

    def test_init_rejects_existing_shell_symlink(self):
        (self.root / "index.html").symlink_to(self.outside / "sentinel.html")
        with self.assertRaises(library.LibraryError):
            library.initialize(self.safe)
        self.assertEqual((self.outside / "sentinel.html").read_text(), "不可修改")
        self.assertFalse((self.root / "_templates").exists())

    def test_update_backs_up_shell_preserves_templates_artifacts_registry(self):
        library.initialize(self.safe)
        pdir = self.project()
        (pdir / "art.html").write_text("用户作品")
        (self.root / "index.html").write_text("旧画廊")
        (self.root / "README.md").write_text("旧说明")
        (self.root / "_templates/hifi.html").write_text("用户模板")
        (self.root / "_templates/component.html").unlink()
        old_registry = (self.root / "registry.json").read_bytes()
        library.initialize(self.safe, update=True, backup=True)
        backups = list((self.root / "_backups").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "index.html").read_text(), "旧画廊")
        self.assertEqual((backups[0] / "README.md").read_text(), "旧说明")
        self.assertIn("新画廊", (self.root / "index.html").read_text())
        self.assertEqual((self.root / "README.md").read_text(), "新说明")
        self.assertEqual((self.root / "_templates/hifi.html").read_text(), "用户模板")
        self.assertIn("skill-component", (self.root / "_templates/component.html").read_text())
        self.assertEqual((pdir / "art.html").read_text(), "用户作品")
        self.assertEqual((self.root / "registry.json").read_bytes(), old_registry)

    def test_update_default_preserves_history_templates_and_artifacts_without_backup(self):
        """默认只更新库壳，不创建备份，也不改动历史备份和用户内容。"""
        library.initialize(self.safe)
        self.assertFalse((self.root / "_backups").exists())
        pdir = self.project()
        (pdir / "art.html").write_text("用户作品")
        (pdir / "_templates").mkdir()
        (pdir / "_templates/hifi.html").write_text("项目模板")
        (self.root / "_templates/hifi.html").write_text("用户库模板")
        (self.root / "index.html").write_text("旧画廊")
        (self.root / "README.md").write_text("旧说明")
        protected = [p for p in self.root.rglob("*") if p.is_file()
                     and p.name not in ("index.html", "viewer.html", "README.md")
                     and "_vendor" not in p.relative_to(self.root).parts]
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in protected}
        library.initialize(self.safe, update=True)
        self.assertFalse((self.root / "_backups").exists())
        history = self.root / "_backups/历史备份"
        history.mkdir(parents=True)
        (history / "index.html").write_text("历史画廊")
        protected.append(history / "index.html")
        before[history / "index.html"] = ((history / "index.html").read_bytes(),
                                          (history / "index.html").stat().st_mtime_ns)
        history_mtime = history.stat().st_mtime_ns
        library.initialize(self.safe, update=True)
        self.assertIn("新画廊", (self.root / "index.html").read_text())
        self.assertEqual((self.root / "README.md").read_text(), "新说明")
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in protected}, before)
        self.assertEqual(list((self.root / "_backups").iterdir()), [history])
        self.assertEqual(history.stat().st_mtime_ns, history_mtime)

    def test_template_refresh_does_not_enable_backup(self):
        """刷新模板与备份是独立开关，项目模板和作品仍保持原样。"""
        library.initialize(self.safe)
        pdir = self.project()
        (pdir / "_templates").mkdir()
        (pdir / "_templates/hifi.html").write_text("项目专属模板")
        (pdir / "art.html").write_text("用户作品")
        for kind in library.KINDS:
            (self.root / f"_templates/{kind}.html").write_text("旧模板")
        protected = [p for p in pdir.rglob("*") if p.is_file()]
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in protected}
        library.initialize(self.safe, update=True, refresh_templates=True)
        self.assertFalse((self.root / "_backups").exists())
        for kind in library.KINDS:
            self.assertIn("skill-" + kind, (self.root / f"_templates/{kind}.html").read_text())
        self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in protected}, before)

    def test_update_explicit_template_refresh_backed_up_and_project_untouched(self):
        library.initialize(self.safe)
        pdir = self.project()
        (pdir / "_templates").mkdir()
        (pdir / "_templates/hifi.html").write_text("项目专属模板")
        (pdir / "art.html").write_text("用户作品")
        for kind in library.KINDS:
            (self.root / f"_templates/{kind}.html").write_text("旧库模板-" + kind)
        before = self.snapshot()
        library.initialize(self.safe, update=True, dry_run=True, refresh_templates=True, backup=True)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / "_backups").exists())
        library.initialize(self.safe, update=True, refresh_templates=True, backup=True)
        backup = next((self.root / "_backups").iterdir())
        for kind in library.KINDS:
            self.assertEqual((backup / f"_templates/{kind}.html").read_text(), "旧库模板-" + kind)
            self.assertIn("skill-" + kind, (self.root / f"_templates/{kind}.html").read_text())
        self.assertEqual((pdir / "_templates/hifi.html").read_text(), "项目专属模板")
        self.assertEqual((pdir / "art.html").read_text(), "用户作品")

    def test_template_refresh_backup_failure_never_updates_originals(self):
        library.initialize(self.safe)
        # 旧内容必须与资源不同，才能发现备份失败前发生的提前覆盖。
        (self.root / "index.html").write_text("旧画廊")
        for kind in library.KINDS:
            (self.root / f"_templates/{kind}.html").write_text("旧模板-" + kind)
        before = self.snapshot()
        original = self.safe.exclusive
        def fail_template_backup(path, data):
            if "_backups/" in path and "/_templates/" in path:
                raise OSError("模拟模板备份失败")
            return original(path, data)
        with patch.object(self.safe, "exclusive", side_effect=fail_template_backup):
            with self.assertRaises(OSError):
                library.initialize(self.safe, update=True, refresh_templates=True, backup=True)
        for name, data in before.items():
            self.assertEqual((self.root / name).read_bytes(), data)

    def test_update_dry_run_no_changes(self):
        (self.root / "index.html").write_text("旧画廊")
        before = self.snapshot()
        library.initialize(self.safe, update=True, dry_run=True)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / "_templates").exists())
        self.assertFalse((self.root / "_backups").exists())
        self.assertIn("计划更新", self.output.getvalue())
        self.assertNotIn("计划备份", self.output.getvalue())

    def test_update_explicit_backup_dry_run_no_changes(self):
        """显式备份的预演只报告备份计划，不创建目录或修改文件。"""
        (self.root / "index.html").write_text("旧画廊")
        before = self.snapshot()
        library.initialize(self.safe, update=True, dry_run=True, backup=True)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / "_templates").exists())
        self.assertFalse((self.root / "_backups").exists())
        self.assertIn("计划备份并更新", self.output.getvalue())

    def test_update_cli_backup_and_refresh_are_independent(self):
        """真实 CLI 的四种开关组合分别控制备份和模板刷新。"""
        library.initialize(self.safe)
        for backup in (False, True):
            for refresh in (False, True):
                with self.subTest(backup=backup, refresh=refresh):
                    (self.root / "index.html").write_text("旧画廊")
                    (self.root / "_templates/hifi.html").write_text("用户模板")
                    existing = set((self.root / "_backups").glob("*"))
                    options = (["--backup"] if backup else []) + (["--refresh-templates"] if refresh else [])
                    before = self.snapshot()
                    result = self.run_cli("update-library.py", self.root, "--dry-run", *options)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(self.snapshot(), before)
                    self.assertIn("计划备份并更新" if backup else "计划更新", result.stdout)
                    if not backup:
                        self.assertNotIn("计划备份", result.stdout)
                    result = self.run_cli("update-library.py", self.root, *options)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    created = set((self.root / "_backups").glob("*")) - existing
                    self.assertEqual(len(created), int(backup))
                    self.assertIn("新画廊", (self.root / "index.html").read_text())
                    template = (self.root / "_templates/hifi.html").read_text()
                    self.assertIn("skill-hifi" if refresh else "用户模板", template)
                    if backup:
                        saved = created.pop()
                        self.assertEqual((saved / "index.html").read_text(), "旧画廊")
                        self.assertEqual((saved / "_templates/hifi.html").exists(), refresh)
                        if refresh:
                            self.assertEqual((saved / "_templates/hifi.html").read_text(), "用户模板")
        self.assertEqual((self.outside / "sentinel.html").read_text(), "不可修改")

    def test_backup_option_only_available_to_update(self):
        """其他命令不能误把 --backup 当作有效选项。"""
        before = self.snapshot()
        for command in (("init-playground.sh", self.root), ("sync.py", self.root),
                        ("new-project.sh", self.root, "demo"),
                        ("new-artifact.sh", self.root, "demo", "doc")):
            with self.subTest(command=command):
                result = self.run_cli(*command, "--backup")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.snapshot(), before)
        with patch.object(serve, "PreviewServer") as server, self.assertRaises(SystemExit):
            serve.main([str(self.root), "--backup"])
        server.assert_not_called()

    def test_update_missing_source_preserves_all_originals(self):
        library.initialize(self.safe)
        (self.skill / "README.playground.md").unlink()
        before = self.snapshot()
        with self.assertRaises(FileNotFoundError):
            library.initialize(self.safe, update=True)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / "_backups").exists())

    def test_update_backup_symlink_and_write_failure_preserve_shell(self):
        library.initialize(self.safe)
        (self.root / "index.html").write_text("旧画廊")
        (self.root / "README.md").write_text("旧说明")
        before = self.snapshot()
        (self.root / "_backups").symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(OSError):
            library.initialize(self.safe, update=True, backup=True)
        self.assertEqual(self.snapshot(), before)
        (self.root / "_backups").unlink()
        with patch.object(library.os, "replace", side_effect=OSError("模拟更新失败")):
            with self.assertRaises(OSError):
                library.initialize(self.safe, update=True, backup=True)
        for name, data in before.items():
            self.assertEqual((self.root / name).read_bytes(), data)
        self.assertTrue(list((self.root / "_backups").glob("*/index.html")))

    def test_old_cli_interfaces_and_unicode_paths(self):
        root = self.base / "带 空格的库"
        for command in (("init-playground.sh", root), ("new-project.sh", root, "demo", '显示"名'),
                        ("new-artifact.sh", root, "demo", "component", r"标题\1", "中文 #.html"),
                        ("sync.py", root), ("update-library.py", root, "--dry-run")):
            result = self.run_cli(*command)
            self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((root / "registry.json").read_text())
        self.assertEqual(data["artifacts"][0]["title"], r"标题\1")
        result = self.run_cli("new-project.sh", root, "../escape")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)

    def test_trusted_skill_installation_symlink_supported(self):
        """同一技能可由其他代理的技能目录软链发现，不放宽用户库的路径规则。"""
        alias = self.base / "shared-skill"
        alias.symlink_to(self.skill, target_is_directory=True)
        root = self.base / "linked-install-library"
        result = subprocess.run(["bash", str(alias / "scripts/init-playground.sh"), str(root)],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((root / "index.html").is_file())
        self.assertIn("skill-component", (root / "_templates/component.html").read_text())

    def assert_preview_root(self, args, expected):
        """使用真实 SafeRoot 和假服务器检查 CLI 选库，不监听端口。"""
        with patch.object(serve, "PreviewServer") as factory:
            server = factory.return_value.__enter__.return_value
            server.server_address = ("127.0.0.1", 12345)
            self.assertEqual(serve.main(args), 0, self.errors.getvalue())
            factory.assert_called_once()
            self.assertEqual(factory.call_args.args[0].path, expected.resolve())
            self.assertEqual(factory.call_args.args[1], 0)
            server.serve_forever.assert_called_once()

    def test_default_root_unset_and_empty_fall_back_to_home_artifacts(self):
        """未设置和空环境值都回退临时 HOME/artifacts，不沿用宿主配置。"""
        for value in (None, ""):
            with self.subTest(value=value), patch.dict(os.environ):
                if value is None:
                    os.environ.pop("UI_PROTOTYPE_ROOT", None)
                else:
                    os.environ["UI_PROTOTYPE_ROOT"] = value
                self.assertEqual(library.default_root(), self.home / "artifacts")
                result = self.run_cli("init-playground.sh")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((self.home / "artifacts/index.html").is_file())
                self.assert_preview_root(["--port", "0"], self.home / "artifacts")

    def test_default_root_unicode_spaces_and_tilde_expanded_by_safe_root(self):
        """默认值保留原始 ~，仅由 SafeRoot 展开并执行安全检查。"""
        for value, expected in ((str(self.root), self.root),
                                ("~/中文 空格库", self.home / "中文 空格库")):
            with self.subTest(value=value), patch.dict(os.environ, UI_PROTOTYPE_ROOT=value):
                self.assertEqual(library.default_root(), Path(value))
                result = self.run_cli("init-playground.sh")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((expected / "index.html").is_file())
                with library.SafeRoot(library.default_root()) as safe:
                    self.assertEqual(safe.path, expected.resolve())
                self.assert_preview_root(["--port", "0"], expected)
        self.assertFalse((self.home / "artifacts").exists())

    def test_explicit_roots_override_valid_and_bad_environment(self):
        """显式路径始终优先，环境值即使指向符号链接也不参与校验。"""
        bad = self.base / "bad-env-link"
        bad.symlink_to(self.outside, target_is_directory=True)
        for value in (str(self.outside), str(bad)):
            with self.subTest(value=value), patch.dict(os.environ, UI_PROTOTYPE_ROOT=value):
                for command in (("init-playground.sh", self.root),
                                ("new-project.sh", self.root, "demo"),
                                ("sync.py", self.root), ("update-library.py", self.root)):
                    result = self.run_cli(*command)
                    self.assertEqual(result.returncode, 0, result.stderr)
                filename = "显式作品.html" if value == str(self.outside) else "坏环境作品.html"
                result = self.run_cli("new-artifact.sh", self.root, "demo", "doc", "标题", filename)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((self.root / "projects/demo" / filename).is_file())
                self.assert_preview_root([str(self.root), "--port", "0"], self.root)
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["sentinel.html"])
        self.assertEqual((self.outside / "sentinel.html").read_text(), "不可修改")
        self.assertFalse((self.home / "artifacts").exists())

    def test_explicit_root_never_reads_default_root(self):
        """避免在 argparse 默认值中提前调用 default_root，显式参数不读环境。"""
        with patch.object(library, "default_root", side_effect=AssertionError("不应读取默认库")) as default:
            for command in ("init", "sync", "update"):
                self.assertEqual(library.cli(argv=[command, str(self.root)]), 0)
            # serve 可以直接导入或经 library 引用默认值，两种实现都检查惰性读取。
            with patch.object(serve, "default_root", side_effect=AssertionError("不应读取默认库"),
                              create=True) as serve_default:
                self.assert_preview_root([str(self.root), "--port", "0"], self.root)
                serve_default.assert_not_called()
            default.assert_not_called()

    def test_bad_environment_fails_without_falling_back(self):
        """坏环境路径必须报错，不写 cwd、HOME 回退库或软链目标。"""
        fallback = self.home / "artifacts"
        fallback.mkdir()
        (fallback / "index.html").write_text("回退库不可修改")
        (fallback / "registry.json").write_text("{}")
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in fallback.iterdir()}
        bad = self.base / "bad-env-link"
        bad.symlink_to(self.outside, target_is_directory=True)
        for value in (str(bad), str(self.root / ".." / "outside"),
                      str(self.outside / "sentinel.html"), "   "):
            with self.subTest(value=value), patch.dict(os.environ, UI_PROTOTYPE_ROOT=value):
                if value.strip():
                    self.assertEqual(library.default_root(), Path(value))
                else:
                    with self.assertRaises(library.LibraryError):
                        library.default_root()
                for command in ("init-playground.sh", "sync.py", "update-library.py"):
                    result = self.run_cli(command, cwd=self.outside)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertNotIn("Traceback", result.stderr)
                with patch.object(serve, "PreviewServer") as server:
                    self.assertNotEqual(serve.main(["--port", "0"]), 0)
                    server.assert_not_called()
                self.assertEqual({p: (p.read_bytes(), p.stat().st_mtime_ns)
                                  for p in fallback.iterdir()}, before)
                self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["sentinel.html"])
                self.assertEqual((self.outside / "sentinel.html").read_text(), "不可修改")
                self.assertEqual(self.snapshot(), {})

    def test_empty_and_whitespace_explicit_root_rejected(self):
        """显式传入空字符串或纯空白库根必须报错，绝不静默解析为当前工作目录。"""
        for value in ("", "   "):
            with self.subTest(value=value):
                with self.assertRaises(library.LibraryError):
                    library.SafeRoot(value)
                for command in (("init-playground.sh", value), ("sync.py", value),
                                ("update-library.py", value), ("new-project.sh", value, "demo"),
                                ("new-artifact.sh", value, "demo", "doc")):
                    result = self.run_cli(*command, cwd=self.outside)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertNotIn("Traceback", result.stderr)
                with patch.object(serve, "PreviewServer") as server:
                    self.assertNotEqual(serve.main([value, "--port", "0"]), 0)
                    server.assert_not_called()
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["sentinel.html"])
        self.assertEqual((self.outside / "sentinel.html").read_text(), "不可修改")

    def test_sync_omitted_root_uses_environment_not_cwd(self):
        """从其他工作目录同步，仍只更新环境指定库的索引。"""
        pdir = self.project()
        (pdir / "env.html").write_text(TEMPLATE)
        (self.root / "registry.json").unlink()
        with patch.dict(os.environ, UI_PROTOTYPE_ROOT=str(self.root)):
            result = self.run_cli("sync.py", cwd=self.outside)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((self.root / "registry.json").read_text())
        self.assertEqual(data["artifacts"][0]["file"], "env.html")
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["sentinel.html"])
        self.assertFalse((self.home / "artifacts").exists())

    def test_update_and_serve_omitted_root_use_environment(self):
        """update 和 serve 的可选 root 与 init/sync 使用同一环境配置。"""
        library.initialize(self.safe)
        (self.root / "index.html").write_text("旧画廊")
        with patch.dict(os.environ, UI_PROTOTYPE_ROOT=str(self.root)):
            result = self.run_cli("update-library.py", cwd=self.outside)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_preview_root(["--port", "0"], self.root)
        self.assertIn("新画廊", (self.root / "index.html").read_text())
        self.assertFalse((self.root / "_backups").exists())
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["sentinel.html"])
        self.assertFalse((self.home / "artifacts").exists())

    def test_creation_commands_still_require_root(self):
        """新建接口保留必填 root，不把项目 id 或 kind 偷换成默认库参数。"""
        with patch.dict(os.environ, UI_PROTOTYPE_ROOT=str(self.root)):
            for command in (("new-project.sh", "demo"), ("new-artifact.sh", "demo", "doc")):
                result = self.run_cli(*command)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.snapshot(), {})
        self.assertFalse((self.base / "demo").exists())

    def test_default_roots_and_old_default_arguments(self):
        env = dict(os.environ, HOME=str(self.home))
        env.pop("UI_PROTOTYPE_ROOT", None)
        result = self.run_cli("init-playground.sh", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        default_root = self.home / "artifacts"
        self.assertTrue((default_root / "index.html").is_file())
        result = self.run_cli("new-project.sh", default_root, "demo", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_cli("new-artifact.sh", default_root, "demo", "doc", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.run_cli("sync.py", cwd=self.outside, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((default_root / "registry.json").read_text())
        self.assertEqual(data["projects"][0]["name"], "demo")
        self.assertEqual(data["artifacts"][0]["title"], "新建作品")


class ServerCase(unittest.TestCase):
    """只在临时库和临时端口中启动短生命周期服务器。"""

    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.base = Path(cls.temporary.name)
        cls.root = cls.base / "root"
        (cls.root / "projects/demo/_templates").mkdir(parents=True)
        (cls.root / "_templates").mkdir()
        (cls.root / "_backups/old").mkdir(parents=True)
        (cls.root / "index.html").write_text(TEMPLATE)
        (cls.root / "registry.json").write_text('{"projects":[],"artifacts":[]}')
        for name in ("projects/demo/page.html", "projects/demo/中文 #?%.html", "_templates/hifi.html",
                     "projects/demo/_templates/component.html", "projects/demo/.hidden.html", "_backups/old/index.html"):
            (cls.root / name).write_text(TEMPLATE)
        (cls.root / "projects/demo/.project.json").write_text('{"name":"不应公开"}')
        (cls.root / ".secret").write_text("secret")
        cls.outside = cls.base / "outside"
        cls.outside.mkdir()
        (cls.outside / "secret.html").write_text("outside-secret")
        (cls.root / "projects/demo/link.html").symlink_to(cls.outside / "secret.html")
        (cls.root / "projects/linked").symlink_to(cls.outside, target_is_directory=True)
        (cls.root / "_templates/link.html").symlink_to(cls.outside / "secret.html")
        (cls.root / "projects/demo/broken.html").symlink_to(cls.outside / "missing.html")
        (cls.root / "projects/demo/dir.html").mkdir()
        cls.safe = library.SafeRoot(cls.root)
        cls.server = serve.PreviewServer(cls.safe, 0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.safe.__exit__()
        cls.temporary.cleanup()

    def request(self, path, method="GET", headers=None):
        """直接发送原始路径，避免客户端提前归一化穿越请求。"""
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def test_loopback_and_allowed_paths(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertGreater(self.server.server_address[1], 0)
        for path in ("/", "/index.html", "/registry.json", "/projects/demo/page.html?qa=1", "/_templates/hifi.html",
                     "/projects/demo/_templates/component.html", "/projects/demo/" + quote("中文 #?%.html", safe="")):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 200)

    def test_headers_csp_and_head(self):
        for path in ("/", "/projects/demo/page.html", "/missing"):
            status, headers, _ = self.request(path)
            self.assertIn(status, (200, 404))
            csp = headers["Content-Security-Policy"]
            for directive in ("default-src 'none'", "script-src 'self' 'unsafe-inline'", "style-src 'self' 'unsafe-inline'",
                              "frame-src 'self'", "connect-src 'self'", "form-action 'none'", "object-src 'none'", "base-uri 'none'"):
                self.assertIn(directive, csp)
            self.assertNotIn("https:", csp)
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
            self.assertEqual(headers["Cross-Origin-Opener-Policy"], "same-origin")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertNotIn("Access-Control-Allow-Origin", headers)
        status, headers, body = self.request("/", "HEAD")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertGreater(int(headers["Content-Length"]), 0)

    def test_traversal_hidden_backups_and_no_directory_listing(self):
        for path in ("/../outside/secret.html", "/%2e%2e/outside/secret.html", "/projects/demo/../../index.html",
                     "/projects/demo/%2e%2e/index.html", "/projects%2fdemo%2f..%2f..%2findex.html", "/projects/demo/%5c..%5csecret.html",
                     "/projects/demo/%00.html", "/projects/demo/%0a.html", "/.secret", "/%2esecret",
                     "/projects/demo/.project.json", "/projects/demo/.hidden.html", "/_backups/old/index.html",
                     "/%5fbackups/old/index.html", "/projects", "/projects/", "/projects/demo/", "/_templates/",
                     "/README.md", "/projects/demo/dir.html", "/projects/demo/%252e%252e%252fsecret.html"):
            with self.subTest(path=path):
                status, _, body = self.request(path)
                self.assertEqual(status, 404)
                self.assertNotIn(b"outside-secret", body)
                self.assertNotIn(str(self.root).encode(), body)

    def test_symlink_files_and_directories_not_served(self):
        for path in ("/projects/demo/link.html", "/projects/linked/secret.html", "/_templates/link.html", "/projects/demo/broken.html"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)

    def test_dns_rebinding_cross_site_and_no_write_api(self):
        for host in ("evil.example", "evil.example:4321", "127.0.0.1.evil.example", "localhost:1"):
            with self.subTest(host=host):
                self.assertEqual(self.request("/", headers={"Host": host})[0], 403)
        self.assertEqual(self.request("/", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        before = (self.root / "registry.json").read_bytes()
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            with self.subTest(method=method):
                self.assertEqual(self.request("/registry.json", method)[0], 501)
        self.assertEqual((self.root / "registry.json").read_bytes(), before)

    def test_cli_port_zero_first_line_and_owned_process_cleanup(self):
        process = subprocess.Popen([sys.executable, str(SCRIPTS / "serve.py"), str(self.root), "--port", "0"],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            ready, _, _ = select.select([process.stdout], [], [], 5)
            self.assertTrue(ready, "服务未及时输出 URL")
            line = process.stdout.readline().strip()
            self.assertRegex(line, r"^http://127\.0\.0\.1:\d+/$")
            self.assertNotIn(":0/", line)
        finally:
            process.terminate()
            process.communicate(timeout=5)

    def test_cli_occupied_port_fails_without_killing_server(self):
        result = subprocess.run([sys.executable, str(SCRIPTS / "serve.py"), str(self.root), "--port", str(self.server.server_address[1])],
                                capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.request("/")[0], 200)


class StudioV1Case(unittest.TestCase):
    """覆盖 v1.0 新增品类、版本族、独立打包、视觉批注、调参与工作台 API 鉴权。"""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root = self.base / "studio-lib"
        self.root.mkdir()
        self.skill = self.base / "skill"
        (self.skill / "assets/vendor").mkdir(parents=True)
        (self.skill / "assets/gallery.html").write_text("<html><head><title>画廊</title></head></html>")
        (self.skill / "assets/viewer.html").write_text("<html><head><title>工作台</title></head></html>")
        (self.skill / "assets/vendor/artifact-sdk.js").write_text("/* sdk </script> safe */ window.SDK = 1;\n")
        (self.skill / "README.playground.md").write_text("说明")
        (self.skill / "assets/project-design.md").write_text("# 设计基线\n品牌色 #6554df\n")
        (self.skill / "assets/project-prototypes.md").write_text("# 迭代记录\nR1\n")
        for kind in library.KINDS:
            (self.skill / f"assets/template-{kind}.html").write_text(
                f'<!doctype html><html lang="zh-CN" data-kind="{kind}"><head><title>{kind}</title>'
                '<style>:root { --brand: #6554df; --radius: 8px; }</style>'
                '<script src="/_vendor/artifact-sdk.js"></script></head><body><h1>OK</h1></body></html>'
            )
        self.patch = patch.object(library, "SKILL_DIR", self.skill)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.safe = library.SafeRoot(self.root)
        self.addCleanup(self.safe.__exit__)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            library.initialize(self.safe)
            library.new_project(self.safe, "demo", "演示项目")
        self.server = serve.PreviewServer(self.safe, 0, watch=False, auto_thumbs=False)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def api(self, path, method="GET", body=None, headers=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        req_headers = dict(headers or {})
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        try:
            conn.request(method, path, body=payload, headers=req_headers)
            res = conn.getresponse()
            return res.status, dict(res.getheaders()), res.read()
        finally:
            conn.close()

    def test_slides_lineage_and_metadata_updates(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            library.new_artifact(self.safe, "demo", "slides", "汇报 v1", "20261201-pitch-v1.html")
            library.new_artifact(self.safe, "demo", "slides", "汇报 v2", "20261204-pitch-v2.html")
        reg = json.loads((self.root / "registry.json").read_text())
        by_file = {a["file"]: a for a in reg["artifacts"]}
        self.assertEqual(by_file["20261201-pitch-v1.html"]["category"], "slides")
        self.assertEqual(by_file["20261201-pitch-v1.html"]["group"], "pitch")
        self.assertEqual(by_file["20261201-pitch-v1.html"]["version"], 1)
        self.assertEqual(by_file["20261204-pitch-v2.html"]["group"], "pitch")
        self.assertEqual(by_file["20261204-pitch-v2.html"]["version"], 2)
        self.assertEqual(
            library.next_version_filename(["20261201-pitch-v1.html", "20261204-pitch-v2.html"], "20261204-pitch-v2.html"),
            "20261204-pitch-v3.html",
        )

    def test_update_tokens_and_standalone_bundle(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            library.new_artifact(self.safe, "demo", "hifi", "设置页", "settings-v1.html")
        src = (self.root / "projects/demo/settings-v1.html").read_text()
        updated = library.update_css_tokens(src, {"--brand": "#112233", "--custom-gap": "12px"})
        self.assertIn("--brand: #112233;", updated)
        self.assertIn("--custom-gap: 12px;", updated)
        with self.assertRaises(library.LibraryError):
            library.update_css_tokens(src, {"bad-name": "#000"})
        with self.assertRaises(library.LibraryError):
            library.update_css_tokens(src, {"--brand": "red; } body{}"})

        bundled = library.bundle_standalone_html(self.safe, "demo", "settings-v1.html").decode("utf-8")
        self.assertNotIn('src="/_vendor/artifact-sdk.js"', bundled)
        self.assertIn("window.SDK = 1;", bundled)
        self.assertIn("<\\/script>", bundled)

    def test_static_whitelist_for_viewer_vendor_thumbs_and_assets(self):
        (self.root / "_thumbs/demo").mkdir(parents=True)
        (self.root / "_thumbs/demo/page.html.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.root / "projects/demo/assets").mkdir(parents=True)
        (self.root / "projects/demo/assets/logo.svg").write_text("<svg></svg>")
        for path, expected_ct in (
            ("/viewer.html", "text/html"),
            ("/_vendor/artifact-sdk.js", "application/javascript"),
            ("/_thumbs/demo/page.html.png", "image/png"),
            ("/projects/demo/assets/logo.svg", "image/svg+xml"),
        ):
            status, headers, _ = self.api(path)
            self.assertEqual(status, 200, path)
            self.assertIn(expected_ct, headers["Content-Type"])
        self.assertEqual(self.api("/_vendor/secret.py")[0], 404)
        self.assertEqual(self.api("/projects/demo/assets/.hidden.svg")[0], 404)

    def test_api_endpoints_csrf_guard_comments_tokens_and_sse(self):
        # 缺少 X-UI-Prototype-Client 头必须返回 403
        status, _, _ = self.api("/api/artifacts", method="POST", body={"project": "demo", "kind": "doc", "title": "拦截"})
        self.assertEqual(status, 403)

        hdr = {"X-UI-Prototype-Client": "1"}
        # 创建作品
        status, _, raw = self.api("/api/artifacts", method="POST", headers=hdr,
                                  body={"project": "demo", "kind": "hifi", "title": "配置页", "filename": "cfg-v1.html"})
        self.assertEqual(status, 200, raw)
        res = json.loads(raw)
        self.assertEqual(res["file"], "cfg-v1.html")

        # 置顶 + 切状态为 confirmed + 改标题
        status, _, _ = self.api("/api/artifact-meta", method="POST", headers=hdr,
                                body={"project": "demo", "file": "cfg-v1.html", "pinned": True, "status": "confirmed", "title": "配置页定稿"})
        self.assertEqual(status, 200)
        reg = json.loads((self.root / "registry.json").read_text())
        art = reg["artifacts"][0]
        self.assertTrue(art["pinned"])
        self.assertEqual(art["status"], "confirmed")
        self.assertEqual(art["title"], "配置页定稿")

        # 对已确认稿写回 tokens 必须自动派生 cfg-v2.html，保持 cfg-v1.html 原样
        v1_before = (self.root / "projects/demo/cfg-v1.html").read_bytes()
        status, _, raw = self.api("/api/tokens", method="POST", headers=hdr,
                                  body={"project": "demo", "file": "cfg-v1.html", "tokens": {"--brand": "#2563eb"}})
        self.assertEqual(status, 200, raw)
        tok_res = json.loads(raw)
        self.assertEqual(tok_res["file"], "cfg-v2.html")
        self.assertEqual((self.root / "projects/demo/cfg-v1.html").read_bytes(), v1_before)
        self.assertIn("--brand: #2563eb;", (self.root / "projects/demo/cfg-v2.html").read_text())

        # 批注新增、查询、解决与计数
        status, _, raw = self.api("/api/comments", method="POST", headers=hdr,
                                  body={"action": "add", "project": "demo", "file": "cfg-v2.html",
                                        "selector": "h1", "tag": "h1", "textExcerpt": "OK", "note": "把标题字号加大"})
        self.assertEqual(status, 200, raw)
        cid = json.loads(raw)["comments"][0]["id"]
        status, _, raw = self.api("/api/comments?project=demo&file=cfg-v2.html")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(raw)["comments"]), 1)
        status, _, _ = self.api("/api/comments", method="POST", headers=hdr,
                                body={"action": "resolve", "project": "demo", "id": cid})
        self.assertEqual(status, 200)
        status, _, raw = self.api("/api/comments?project=demo&file=cfg-v2.html")
        self.assertEqual(json.loads(raw)["comments"][0]["status"], "resolved")

        # 上下文、打包与 SSE 首帧
        status, _, raw = self.api("/api/context?project=demo")
        self.assertEqual(status, 200)
        self.assertIn("# 设计基线", json.loads(raw)["design"])

        status, headers, raw = self.api("/api/bundle?project=demo&file=cfg-v2.html")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["Content-Disposition"])
        self.assertIn(b"window.SDK = 1;", raw)

        status, headers, raw = self.api("/api/events?once=1")
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", headers["Content-Type"])
        self.assertIn(b"event: ready", raw)

        # 归档不删除文件，仅重命名为 _archived- 移出画廊
        status, _, raw = self.api("/api/archive", method="POST", headers=hdr,
                                  body={"project": "demo", "file": "cfg-v2.html"})
        self.assertEqual(status, 200, raw)
        archived_name = json.loads(raw)["archived"]
        self.assertTrue((self.root / "projects/demo" / archived_name).is_file())
        self.assertFalse((self.root / "projects/demo/cfg-v2.html").exists())


if __name__ == "__main__":
    unittest.main()
