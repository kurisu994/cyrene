#!/usr/bin/env python3
"""更新库壳/README；默认保留模板且不备份，分别用 --refresh-templates、--backup 显式启用。"""
import sys
from library import cli


if __name__ == "__main__":
    sys.exit(cli("update"))
