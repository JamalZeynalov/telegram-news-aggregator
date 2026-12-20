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
# Where this repo lives: the app reads .api_token from here on first run.
/usr/libexec/PlistBuddy -c "Add :NewsAggRepo string $(cd .. && pwd)" "$APP/Contents/Info.plist"
[ -f AppIcon.icns ] && cp AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
cp -R uk.lproj en.lproj "$APP/Contents/Resources/"   # the app's name in each language
codesign --force --deep --sign - "$APP"   # ad-hoc: fine for apps built on this Mac

if [ "${1:-}" = "--install" ]; then
  pkill -x NewsAgg 2>/dev/null || true
  mkdir -p ~/Applications
  rm -rf ~/Applications/"$NAME (меню).app"
  cp -R "$APP" ~/Applications/"$NAME (меню).app"
  # Connect to the server through SSH: host alias from ~/.ssh/config (default "newsagg").
  # NEWSAGG_HOST= (empty) means the aggregator runs on this Mac: no tunnel.
  if [ -n "${NEWSAGG_HOST-newsagg}" ]; then defaults write local.newsagg.menubar sshHost "${NEWSAGG_HOST-newsagg}"
  else defaults delete local.newsagg.menubar sshHost 2>/dev/null || true; fi
  open ~/Applications/"$NAME (меню).app"
  echo "Installed: ~/Applications/$NAME (меню).app"
fi
