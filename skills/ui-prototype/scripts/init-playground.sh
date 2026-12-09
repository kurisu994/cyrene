#!/usr/bin/env bash
# 保留旧位置参数接口，安全逻辑集中在标准库 Python 实现中。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/library.py" init "$@"
