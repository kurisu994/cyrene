#!/usr/bin/env bash
# 按模板优先级排他创建作品，沿用旧位置参数接口。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/library.py" artifact "$@"
