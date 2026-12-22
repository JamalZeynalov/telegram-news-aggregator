# For agents

Setup from scratch: [docs/setup.md](docs/setup.md). Operations: [docs/operations.md](docs/operations.md).

## How it is built

Dependencies point inward. The logic imports neither `sqlite3`, nor Telethon, nor aiohttp: the classes from the Data section give it the database, and `telegram_io.py` gives it Telegram.

Logic:
- `delivery.py`: the path of a new post (ads, filters, duplicates, forwarding). The decision itself is in the pure function `decide`. Every 10 minutes `recover` sends posts from the last 3 hours that Telegram never delivered as an event.
- `moderation.py`: what a person does with a post in the admin: teaches a category, returns a post to the group, blocks a place.
- `dedup.py`: whether a post repeats another one from the last 48 hours (text vector and perceptual hash of the photo). No database: `posts.py` provides the history.
- `reasons.py`: why a post was stopped (kind and detail). The Ukrainian text is only for display.
- `ads.py`: ads by links and by offers of shops, no AI; free giveaways pass. `geo.py`: locations, `PlaceMatcher` works without the database.

Data:
- `database.py`: the whole schema, migrations of old databases and the starter places.
- `posts.py`: posts of the week. `filters.py`: keywords and categories.
- `storage.py`: topics, routes, hidden and muted sources. `settings.py`: all settings, validated.
- `stats.py`: statistics for the week.

Outside world:
- `telegram_io.py`: the only module that talks to Telegram. The person's account (a Telethon userbot) reads channels, the bot forwards posts to topic groups through the service channel "Агрегатор · буфер". An album arrives as separate messages, and `Albums` joins them into one post (Telethon's `Album` event loses an album if its parts take over 0.5 s to arrive).
- `embedder.py`: text to vector, MiniLM through fastembed, local.
- `api.py`: the HTTP API and the page `app/index.html` on `127.0.0.1:8765`, header `X-Token` from `.api_token`. Handlers are thin; `ValueError` returns 400.
- `aggregator.py`: the entry point. It only puts the parts together and subscribes to Telegram events.
- `native/`: the menu bar app (Swift, AppKit). Keeps the SSH tunnel `127.0.0.1:18765 → server:8765`, shows the admin in a WKWebView and passes the token, language and theme as `window.NEWSAGG`.
- `deploy/`: the Ubuntu server (systemd `newsagg`, code in `~/newsagg`), SSH host `newsagg`.

## Rules

- Secrets never get into git, the chat or logs: `.env`, `*.session`, `.api_token`, `aggregator.db`. They go to the server only over `scp` (`deploy/migrate.sh`).
- The Telegram session works in one place only. Stop one instance before starting another, or you get `AUTH_KEY_DUPLICATED`.
- No paid APIs: everything is computed locally.
- Changes in Python or `app/` roll out with `deploy/deploy.sh` (it copies only files from git). Changes in `native/` need `native/build.sh --install`.
- Documentation (`README.md`, `docs/`, this file) is in English.
- The interface and texts for people are in Ukrainian, with a switch to English. The app and the admin share one language (`Settings.language` in `native/`): write new Swift text as `t("…", "…")` (Ukrainian, English), and add a new page phrase to the `window.i18n` dictionary in `app/index.html`.
- Page colors come only from CSS variables (`--bg`, `--panel`, `--ink`…). Each theme sets them in its own `:root[data-theme=…]` block in `app/index.html`. Add a new color as a variable to every theme, and a theme's background to `Theme.swift` as well.
- Before a deploy: `.venv/bin/python -m pytest -q` and `.venv/bin/python -m pyflakes *.py tests/*.py` (dependencies: `requirements-dev.txt`). Telegram and the model are faked in tests (`tests/conftest.py`), so tests don't touch the session. New logic comes with a test.
- A new module talks to Telegram only through `telegram_io.py`, and to the database through the classes from the Data section.
