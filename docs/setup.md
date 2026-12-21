# Setup from scratch (instructions for the agent)

You, the agent, are setting this project up for a person who has just cloned the repository. Follow the steps in order. A **Person** block means: stop, explain what to do, and wait for confirmation. After each step, run the check from its **Check** block.

Rules for the whole setup:

- Never print in the chat or commit to git: `api_hash`, the bot token, login codes, passwords, the contents of `.env`, `*.session`, `.api_token`.
- The person enters the phone number, the Telegram code, the 2FA password, the card and all sign-up details themselves.
- One Telegram session can't work in two places. Before starting the aggregator on the server, stop it on the Mac (`deploy/migrate.sh` checks this).
- If a step fails twice, describe the error to the person and ask what to do.

1-2 hours in total, about 30 minutes of them the person's.

## 1. Check the Mac

```bash
pwd; sw_vers -productVersion; xcode-select -p; python3 --version; brew --version
```

**Check:**
- macOS 13+.
- The repository is not in `~/Desktop`, `~/Documents` or `~/Downloads`: macOS doesn't let background jobs (the backup) in there without a separate permission. If it is, suggest moving it, for example to `~/telegram-news-aggregator`.
- Command Line Tools are installed. If `xcode-select -p` fails, the person runs `xcode-select --install` (needs the Mac password, ~10 min).
- Python 3.10+. The system Python in macOS is 3.9, which is too old. In that case run `brew install python@3.12` and use `python3.12` instead of `python3` from here on. If Homebrew is missing too, the person installs it with the command from https://brew.sh (needs the Mac password).

## 2. Telegram API keys

**Person** (5 min):
1. Open https://my.telegram.org and log in with your phone number.
2. API development tools → create an application (any name and description).
3. Copy `api_id` and `api_hash`.

You: create `.env` and open it for the person so they paste the values themselves:

```bash
cp .env.example .env && open -e .env
```

The person fills in `TG_API_ID` and `TG_API_HASH`; `BOT_TOKEN` stays empty.

**Check:** `grep -c '^TG_API_ID=[0-9]\+$' .env` prints `1`.

## 3. Telegram login and the bot

```bash
python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt
```

The **Person** runs the login in their own terminal (Terminal.app or the terminal panel of the agent's app), because the script asks for the phone number, the code and the 2FA password. Give them the command with the full path:

```bash
cd <path to the repository> && .venv/bin/python setup_bot.py
```

The script logs in to the account, creates a bot through @BotFather, writes the token to `.env` and presses Start in the bot.

**Check:** the files `account.session` and `bot.session` exist, and `grep -c '^BOT_TOKEN=.\+' .env` prints `1`.

## 4. First run on the Mac

The aggregator creates the database, the API token (`.api_token`) and a service channel named "Агрегатор · буфер" (Aggregator · buffer), and downloads the model for duplicates (~1 min):

```bash
.venv/bin/python aggregator.py > aggregator.log 2>&1 &
```

**Check:** `aggregator.log` has `Listening` and `Dedup model ready`, and the files `aggregator.db` and `.api_token` exist. Then stop the process and make sure it is gone:

```bash
pkill -f "python.*aggregator.py"; sleep 3; pgrep -f "python.*aggregator.py" || echo stopped
```

## 5. Oracle server

**Person** (20-40 min):
1. Sign up at https://signup.cloud.oracle.com. The home region is chosen for good: take the closest one. A card is required; ~$1 is charged and returned for verification.
2. Switch to Pay As You Go: Billing → Upgrade and Manage Payment. ARM machines are often unavailable on the free trial ("Out of capacity"), while on PAYG they get created. Always Free resources still cost $0.
3. Set an alert: Billing → Budgets → Create budget for $1.

You: generate a key for the server:

```bash
ssh-keygen -t ed25519 -N "" -C newsagg -f ~/.ssh/newsagg_ed25519 && cat ~/.ssh/newsagg_ed25519.pub
```

The **Person** creates the machine (if you have browser access, you can fill in the form yourself): Compute → Instances → Create instance.

| Field | Value |
|---|---|
| Image | Canonical Ubuntu 24.04 |
| Shape | Ampere → VM.Standard.A1.Flex, 2 OCPU, 12 GB (free up to 4 OCPU / 24 GB) |
| Networking | Create new virtual cloud network, public subnet |
| SSH keys | Paste public key: the contents of `~/.ssh/newsagg_ed25519.pub` |
| Boot volume | no changes |

After it is created: instance → Networking → VNIC → IP administration → ⋯ → Edit → Ephemeral public IP → Update. The person gives you this IP address.

You: add the host (put in the IP):

```bash
cat >> ~/.ssh/config <<'EOF'

Host newsagg
  HostName <IP>
  User ubuntu
  IdentityFile ~/.ssh/newsagg_ed25519
  IdentitiesOnly yes
  ServerAliveInterval 30
EOF
```

**Check:** `ssh -o StrictHostKeyChecking=accept-new newsagg uname -m` prints `aarch64`. If the connection hangs, the machine is still booting: wait 2 min and try again.

## 6. Deploy to the server

```bash
deploy/deploy.sh --setup
deploy/migrate.sh
```

`--setup` copies the code and installs Python, the dependencies, the systemd service and log rotation (~5 min; on a fresh machine it also waits up to 10 min for Ubuntu to finish its updates). `migrate.sh` moves the database, the sessions, `.env` and `.api_token` over `scp` and starts the service. It refuses to run if the aggregator is still running on the Mac.

**Check:**

```bash
ssh newsagg 'systemctl is-active newsagg; curl -s -H "X-Token: $(cat newsagg/.api_token)" 127.0.0.1:8765/health'
```

It should print `active` and `"ok": true`.

## 7. The menu bar app

```bash
native/build.sh --install
```

Builds the app, puts it in `~/Applications`, sets the SSH host `newsagg` and starts it. The app takes the token from `.api_token` in this repository. If the host has another name: `NEWSAGG_HOST=<alias> native/build.sh --install`.

**Check:** `curl -s -H "X-Token: $(cat .api_token)" 127.0.0.1:18765/health` prints `"ok": true` (through the app's tunnel).

**Person:** the app starts in Ukrainian. For English, open the newspaper menu → Мова → English. Then turn on Open at login in the same menu and allow notifications if macOS asks.

## 8. Nightly backup

```bash
deploy/install_backup.sh
```

**Check:** a file `aggregator-<date>.db` has appeared in `~/Backups/newsagg`.

## 9. First topics

The **Person**, in the admin (newspaper menu → Open admin):
1. New topic at the bottom left → a name, for example News. The aggregator creates the Telegram group and adds the bot to it.
2. In the list of sources, pick a topic for a channel. Its new posts will go to this group, and the channel itself goes to the archive muted.

Next, see [usage.md](usage.md). Done.
