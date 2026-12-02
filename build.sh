#!/bin/bash
# 打包 FlyKit.app（PySide6 + Python 工具库）。
# 覆盖构建目录：FLYKIT_BUILD=/可写/绝对路径 ./build.sh
set -e
cd "$(dirname "$0")"

BUILD="${FLYKIT_BUILD:-$HOME/build/FlyKit}"
mkdir -p "$BUILD"
rm -rf "$BUILD"/*
find tools -name "__pycache__" -type d -prune -exec /bin/rm -rf {} +
python3 gen_icon.py
python3 -m PyInstaller flykit.spec --noconfirm \
  --workpath "$BUILD/work" \
  --distpath "$BUILD/dist"

APP="$BUILD/dist/FlyKit.app"
codesign --force --deep -s - "$APP" 2>/dev/null || true
echo "✅ 产物：$APP  ($(du -sh "$APP" | cut -f1))"

DEPLOY_APP="/Applications/FlyKit.app"
DEPLOY_SH="$(mktemp -t flykit_deploy).sh"
cat > "$DEPLOY_SH" <<EOF
pkill -x FlyKit 2>/dev/null || true
for i in \$(seq 1 20); do
  pgrep -x FlyKit >/dev/null || break
  sleep 0.5
done
pgrep -x FlyKit >/dev/null && kill -9 \$(pgrep -x FlyKit) 2>/dev/null || true
/bin/rm -rf "$DEPLOY_APP"
/usr/bin/ditto "$APP" "$DEPLOY_APP"
/usr/bin/xattr -dr com.apple.quarantine "$DEPLOY_APP" 2>/dev/null || true
EOF
if osascript -e "do shell script \"bash $DEPLOY_SH\"" >/dev/null 2>&1; then
  /bin/rm -f "$DEPLOY_SH"
  echo "✅ 已部署：$DEPLOY_APP"
else
  /bin/rm -f "$DEPLOY_SH"
  echo "⚠️ 自动部署失败（可手动执行一次属主修正后重试）："
  echo "   sudo chown -R \"\$(id -u):\$(id -g)\" \"$DEPLOY_APP\""
fi
