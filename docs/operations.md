# Operations

## Commands

| What | Command |
|---|---|
| Tests before a deploy (~1 s) | `.venv/bin/python -m pytest -q` |
| Roll out code changes to the server (~30 s) | `deploy/deploy.sh` |
| Rebuild the app (~1 min) | `native/build.sh --install` |
| Log | `ssh newsagg 'tail -50 newsagg/aggregator.log'` |
| Restart | newspaper menu → Restart the aggregator, or `ssh newsagg sudo systemctl restart newsagg` |
| Status | `ssh newsagg systemctl status newsagg` |

`deploy.sh` copies only files that are in git: `git add` a new file first.

## Where things are

| | Where |
|---|---|
| Code and data on the server | `~/newsagg` (user `ubuntu`) |
| Service | systemd `newsagg`: starts with the system, restarts after a crash |
| Log | `~/newsagg/aggregator.log`, rotated daily |
| Backup | every night at 03:30 to `~/Backups/newsagg` on the Mac, kept for 14 days |
| App | `~/Applications/Агрегатор новин (меню).app` (the file name is Ukrainian in both languages), settings in `defaults read local.newsagg.menubar` |

The admin on the server listens only on `127.0.0.1:8765`. From outside, only SSH with key login is open.

## Common problems

| Symptom | Cause and fix |
|---|---|
| "Out of capacity" when creating the machine in Oracle | no free ARM machines in the region. Switch to Pay As You Go or try again later |
| `deploy.sh --setup` fails on apt | a fresh machine is still installing updates. The script waits for the lock for up to 10 min, just run it again |
| The app shows "The aggregator is unreachable" | `ssh newsagg` doesn't get through (internet, the IP changed) or the service is down. Check `ssh newsagg systemctl is-active newsagg` |
| `AUTH_KEY_DUPLICATED` in the log | the session is running in two places. Stop the extra instance |
| Posts stopped coming though the service is active | newspaper menu → Restart the aggregator |

## Moving back to the Mac

1. `ssh newsagg sudo systemctl stop newsagg`
2. `scp newsagg:'newsagg/{aggregator.db,account.session,bot.session}' .`
3. `./install_autostart.sh` (launchd, autostart and restart)
4. `NEWSAGG_HOST= native/build.sh --install` (the app without a tunnel, address `http://127.0.0.1:8765`)
