#!/bin/bash
# Runs on the Mac, once: schedules deploy/backup.sh every night at 03:30 (launchd).
set -euo pipefail
SCRIPT="$(cd "$(dirname "$0")" && pwd)/backup.sh"
P=~/Library/LaunchAgents/com.newsagg.backup.plist
mkdir -p ~/Backups
cat > "$P" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.newsagg.backup</string>
<key>ProgramArguments</key><array><string>/bin/bash</string><string>$SCRIPT</string></array>
<key>StartCalendarInterval</key><dict><key>Hour</key><integer>3</integer><key>Minute</key><integer>30</integer></dict>
<key>StandardErrorPath</key><string>$HOME/Backups/newsagg-backup.log</string>
</dict></plist>
PLIST
launchctl unload "$P" 2>/dev/null || true
launchctl load "$P"
bash "$SCRIPT" && echo "Backup scheduled; first copy in ~/Backups/newsagg"
