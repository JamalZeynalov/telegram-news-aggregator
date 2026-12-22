# Telegram news aggregator

Collects posts from your channels and forwards them to groups by topic: News, Memes, IT, or any topics of your own. You read a few groups instead of dozens of channels, and the channels themselves sit muted in the archive.

![The admin: a week of statistics, topics on the left, duplicate settings on the right](docs/images/admin.png)

- Duplicates: when five channels post the same story, you get it once. Texts are compared by meaning, photos by image.
- Filters: show a few examples of what you don't want ("All clear" alerts, for instance), and similar posts stop coming.
- Ads: caught without AI, by links to other channels, invites and bots, and by offers with a price, a contact or a call to buy. Free giveaways pass.
- Nothing gets lost: everything stopped is visible in the admin with the reason, and one click forwards it.
- Free: an Oracle Always Free server, no paid APIs.

## How it works

```
Your channels ──► aggregator on a server ──► bot ──► your topic groups
                          ▲
                          │ SSH tunnel
                 menu bar app on your Mac (admin)
```

The aggregator reads channels as you, so all keys live only on your server and your Mac.

The interface is in Ukrainian and English. It starts in Ukrainian: switch with UA/EN in the admin header or in the app's menu. The starter list of places and the ad words are made for Ukrainian channels.

## Screenshots

The menu bar app: status, today's counters and settings.

<img src="docs/images/menu.png" width="460" alt="The menu bar menu: running for 27 h, 93 posts forwarded today, 10 duplicates, 96 filtered">

A duplicate found by meaning: two channels told the same story in different words, and the second post was hidden.

![The Duplicates tab: the original post and its repeat, 90% similar, hidden](docs/images/duplicates.png)

Filters: ads, locations and categories that learn from your examples.

![The Filters page with ads, locations and two categories](docs/images/filters.png)

## Installation

You need a Mac, a Telegram account and a bank card (Oracle uses it for verification, $0). It takes 1-2 hours, about 30 minutes of them yours.

1. Clone the repository:
   ```bash
   cd ~ && git clone https://github.com/JamalZeynalov/telegram-news-aggregator.git && cd telegram-news-aggregator
   ```
2. Start Claude Code (or another agent) in this folder and give it this prompt:
   ```
   Read docs/setup.md and set this project up for me step by step.
   ```

The agent does the work and stops where it needs you:

| Step | What you do |
|---|---|
| Telegram keys | get `api_id` and `api_hash` at my.telegram.org |
| Telegram login | enter your phone number, the code and the 2FA password |
| Oracle server | sign up, switch to Pay As You Go, create the machine |
| First topics | create topics in the admin and assign channels to them |

## Documentation

- [docs/setup.md](docs/setup.md): setup from scratch, step by step (for the agent)
- [docs/usage.md](docs/usage.md): the admin, topics, duplicates, filters
- [docs/operations.md](docs/operations.md): deploy, logs, backup, troubleshooting
- [AGENTS.md](AGENTS.md): how the project is built and the rules for agents
