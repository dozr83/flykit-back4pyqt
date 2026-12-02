#!/bin/bash
# 安装 FlyKit：打包并部署到 /Applications（实际工作由 build.sh 完成）
set -e
cd "$(dirname "$0")"
exec ./build.sh "$@"
