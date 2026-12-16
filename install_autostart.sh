#!/bin/bash
# Installs the aggregator as a macOS LaunchAgent: starts at login, restarts if it crashes.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/Library/LaunchAgents/com.newsagg.aggregator.plist"
sed "s|__DIR__|$DIR|g" "$DIR/com.newsagg.aggregator.plist" > "$DEST"
launchctl unload "$DEST" 2>/dev/null || true
launchctl load "$DEST"
echo "Installed. Logs: $DIR/aggregator.log"
