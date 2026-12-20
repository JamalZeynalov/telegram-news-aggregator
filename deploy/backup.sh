#!/bin/bash
# Runs on the Mac (nightly via launchd): pulls a consistent copy of the server's database.
# A copy counts only when it is complete and passes SQLite's check; a dropped connection is retried.
set -euo pipefail
HOST=${NEWSAGG_HOST:-newsagg}
DIR=~/Backups/newsagg
OUT="$DIR/aggregator-$(date +%F).db"
PART="$OUT.part"
mkdir -p "$DIR"
trap 'rm -f "$PART"' EXIT

ssh "$HOST" "sqlite3 newsagg/aggregator.db '.backup /tmp/agg-backup.db'"
for try in 1 2 3; do
  if scp -q "$HOST:/tmp/agg-backup.db" "$PART" && [ "$(sqlite3 -readonly "$PART" 'pragma quick_check' 2>&1)" = ok ]; then
    break
  fi
  if [ "$try" = 3 ]; then echo "$(date): no intact copy after 3 tries" >&2; exit 1; fi
  sleep 30
done
mv "$PART" "$OUT"
ssh "$HOST" "rm -f /tmp/agg-backup.db"
ls -1t "$DIR"/aggregator-*.db | tail -n +15 | xargs rm -f   # keep two weeks
