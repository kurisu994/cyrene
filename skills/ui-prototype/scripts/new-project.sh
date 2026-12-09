#!/usr/bin/env bash
# 新建项目或仅更新显示名，不覆盖其他元数据和作品。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/library.py" project "$@"
