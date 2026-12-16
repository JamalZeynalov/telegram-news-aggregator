#!/bin/bash
# Builds "Агрегатор новин.app" (menu bar only) and installs it into ~/Applications.
set -euo pipefail
cd "$(dirname "$0")"

NAME="Агрегатор новин"
APP="build/$NAME.app"

swift build -c release
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp .build/release/NewsAgg "$APP/Contents/MacOS/NewsAgg"
cp Info.plist "$APP/Contents/Info.plist"
[ -f AppIcon.icns ] && cp AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
codesign --force --deep --sign - "$APP"   # ad-hoc: fine for apps built on this Mac

if [ "${1:-}" = "--install" ]; then
  pkill -x NewsAgg 2>/dev/null || true
  mkdir -p ~/Applications
  rm -rf ~/Applications/"$NAME (меню).app"
  cp -R "$APP" ~/Applications/"$NAME (меню).app"
  open ~/Applications/"$NAME (меню).app"
  echo "Installed: ~/Applications/$NAME (меню).app"
fi
