#!/bin/bash
# 开发态运行 FlyKit（参考 mkvtool 文档里的 `python3 mkvtool.py`）
set -e
cd "$(dirname "$0")"
exec python3 flykit.py "$@"
