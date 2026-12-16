#!/bin/bash
# Runs on the Mac, ONCE: moves the Telegram sessions and the database to the server.
# A session must never run in two places at once, so the Mac service is stopped first.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${NEWSAGG_HOST:-newsagg}
AGENT=com.newsagg.aggregator

echo "== stop and disable the Mac service"
launchctl unload ~/Library/LaunchAgents/$AGENT.plist 2>/dev/null || true
sleep 2
if pgrep -f "python.*aggregator.py" >/dev/null; then echo "aggregator still running on the Mac, stop it first"; exit 1; fi

echo "== copy secrets, sessions and database"
sqlite3 aggregator.db ".backup /tmp/newsagg-migrate.db"
scp -q /tmp/newsagg-migrate.db "$HOST:newsagg/aggregator.db"
rm /tmp/newsagg-migrate.db
scp -q account.session bot.session .api_token "$HOST:newsagg/"
# .env: keep the server's API_HOST line, take everything else from the Mac.
ssh "$HOST" "grep '^API_HOST=' newsagg/.env" > /tmp/newsagg-host || true
grep -v '^API_HOST=' .env | cat - /tmp/newsagg-host | ssh "$HOST" "cat > newsagg/.env && chmod 600 newsagg/.env newsagg/*.session newsagg/.api_token"
rm -f /tmp/newsagg-host

echo "== start on the server"
ssh "$HOST" "sudo systemctl start newsagg && sleep 20 && tail -5 newsagg/aggregator.log"
echo
echo "Server API: http://$(ssh "$HOST" "tailscale ip -4"):8765"
echo "Put that address into the menu bar app: Сервер і токен…"
echo "Rollback: ssh $HOST sudo systemctl stop newsagg; copy the files back; launchctl load ~/Library/LaunchAgents/$AGENT.plist"
