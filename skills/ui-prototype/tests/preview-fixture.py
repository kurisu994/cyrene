#!/usr/bin/env python3
"""创建一次性浏览器回归夹具；退出即清理，不接触真实原型库。"""
from contextlib import redirect_stdout
import argparse
import json
from pathlib import Path
import signal
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from library import SafeRoot, initialize, new_artifact, new_project, sync
from serve import PreviewServer

PROBE = """<!doctype html><html data-kind="doc"><head><meta charset="utf-8">
<title>sandbox-probe</title><meta http-equiv="refresh" content="0; url=/blocked-navigation">
<style>body{font:18px sans-serif}.probe{background-image:url('/blocked-css');height:20px}</style>
</head><body><h1>静态预览隔离探针</h1><p>只有标题应显示；脚本、请求与自动导航必须被阻止。</p>
<div class="probe"></div><img src="/blocked-image" alt="应阻止的资源">
<script>parent.document.documentElement.dataset.sandboxProbe='executed';fetch('/blocked-fetch');window.open('/blocked-popup');</script>
</body></html>"""


def main() -> None:
    """前台提供临时库，并报告 URL；Ctrl-C 或 SIGTERM 都能清理。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    def stop(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    with tempfile.TemporaryDirectory(prefix="ui-prototype-qa-") as temporary:
        with SafeRoot(temporary) as root:
            with redirect_stdout(sys.stderr):
                initialize(root)
                new_project(root, "qa-alpha", "QA 主项目")
                new_project(root, "qa-beta", "QA 次项目")
                for kind in ("wireframe", "hifi", "doc", "component", "slides"):
                    new_artifact(root, "qa-alpha", kind, f"QA {kind}", f"{kind}.html")
                # 构造同一版本族的两份迭代稿，覆盖画廊折叠与工作台版本切换。
                new_artifact(root, "qa-alpha", "hifi", "设置页改版 v1", "20261201-settings-v1.html")
                new_artifact(root, "qa-alpha", "hifi", "设置页改版 v2", "20261204-settings-v2.html")
                root.exclusive("projects/qa-beta/sandbox-probe.html", PROBE.encode())
                sync(root)
            with PreviewServer(root, args.port, watch=False, auto_thumbs=False) as server:
                print(json.dumps({"url": f"http://127.0.0.1:{server.server_port}/", "root": temporary}), flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass


if __name__ == "__main__":
    main()
