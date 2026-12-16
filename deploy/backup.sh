#!/bin/bash
# Runs on the Mac (nightly via launchd): pulls a consistent copy of the server's database.
set -euo pipefail
HOST=${NEWSAGG_HOST:-newsagg}
DIR=~/Backups/newsagg
mkdir -p "$DIR"
ssh "$HOST" "sqlite3 newsagg/aggregator.db '.backup /tmp/agg-backup.db'"
scp -q "$HOST:/tmp/agg-backup.db" "$DIR/aggregator-$(date +%F).db"
ssh "$HOST" "rm -f /tmp/agg-backup.db"
ls -1t "$DIR"/aggregator-*.db | tail -n +15 | xargs rm -f   # keep two weeks
