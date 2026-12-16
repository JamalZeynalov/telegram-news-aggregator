#!/bin/bash
# Runs on the Mac: copies the code (git-tracked files only, no secrets) to the server
# and restarts the service.   Usage: deploy/deploy.sh [--setup]
# The server is the SSH host "newsagg" (see ~/.ssh/config).
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${NEWSAGG_HOST:-newsagg}

git ls-files -z | rsync -az --from0 --files-from=- ./ "$HOST:newsagg/"
if [ "${1:-}" = "--setup" ]; then
  ssh -t "$HOST" "bash newsagg/deploy/setup_server.sh"
else
  ssh "$HOST" "cd newsagg && .venv/bin/pip install -q -r requirements.txt && sudo systemctl restart newsagg && sleep 3 && systemctl is-active newsagg"
fi
