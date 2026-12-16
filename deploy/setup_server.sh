#!/bin/bash
# Runs ON the Oracle VM (Ubuntu 24.04, user ubuntu). Idempotent: safe to run again.
# deploy.sh copies the code first, then calls this.
set -euo pipefail
cd /home/ubuntu/newsagg

echo "== packages"
sudo apt-get -o DPkg::Lock::Timeout=600 update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -qq python3-venv python3-dev sqlite3 iptables-persistent

echo "== tailscale"
if ! command -v tailscale >/dev/null; then
  curl -fsSL https://tailscale.com/install.sh | sh
fi
if ! tailscale ip -4 >/dev/null 2>&1; then
  echo ">> Open the link below in your browser to add this server to your Tailscale network:"
  sudo tailscale up --ssh
fi
TS_IP=$(tailscale ip -4)
echo "Tailscale address: $TS_IP"

echo "== firewall: allow everything on tailscale0 (Oracle images reject all but SSH by default)"
sudo iptables -C INPUT -i tailscale0 -j ACCEPT 2>/dev/null || sudo iptables -I INPUT 1 -i tailscale0 -j ACCEPT
sudo netfilter-persistent save >/dev/null

echo "== python"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "== API only on the Tailscale address"
touch .env
grep -q '^API_HOST=' .env && sed -i "s/^API_HOST=.*/API_HOST=$TS_IP/" .env || echo "API_HOST=$TS_IP" >> .env
chmod 600 .env

echo "== service"
sudo cp deploy/newsagg.service /etc/systemd/system/newsagg.service
sudo cp deploy/logrotate.conf /etc/logrotate.d/newsagg
sudo systemctl daemon-reload
sudo systemctl enable newsagg >/dev/null
echo "Ready. Start with: sudo systemctl start newsagg   (after the sessions are copied)"
