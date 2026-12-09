#!/usr/bin/env python3
"""扫描原型库并原子生成 registry.json；省略 root 时读取 UI_PROTOTYPE_ROOT，空值回退 ~/artifacts。"""
import sys
from library import cli


if __name__ == "__main__":
    sys.exit(cli("sync"))
