#!/bin/bash
# Runs ON the Oracle VM (Ubuntu 24.04, user ubuntu). Idempotent: safe to run again.
# deploy.sh copies the code first, then calls this.
set -euo pipefail
cd /home/ubuntu/newsagg

echo "== packages"
sudo apt-get -o DPkg::Lock::Timeout=600 update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -qq python3-venv python3-dev sqlite3

echo "== python"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "== API only on localhost (the Mac app uses an SSH tunnel)"
touch .env
grep -q '^API_HOST=' .env && sed -i "s/^API_HOST=.*/API_HOST=127.0.0.1/" .env || echo "API_HOST=127.0.0.1" >> .env
chmod 600 .env

echo "== service"
sudo cp deploy/newsagg.service /etc/systemd/system/newsagg.service
sudo cp deploy/logrotate.conf /etc/logrotate.d/newsagg
sudo systemctl daemon-reload
sudo systemctl enable newsagg >/dev/null
echo "Ready. Start with: sudo systemctl start newsagg   (after the sessions are copied)"
