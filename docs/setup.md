# Налаштування з нуля (інструкція для агента)

Ти, агент, налаштовуєш цей проєкт для людини, яка щойно склонувала репозиторій. Іди по кроках по черзі. Блок **Людина** означає: зупинись, поясни, що треба зробити, і чекай підтвердження. Після кожного кроку зроби перевірку з блоку **Перевірка**.

Правила на весь час:

- Не виводь у чат і не записуй у git: `api_hash`, токен бота, коди входу, паролі, вміст `.env`, `*.session`, `.api_token`.
- Телефон, код із Telegram, пароль 2FA, картку й реєстрації людина вводить сама.
- Одна сесія Telegram не може працювати у двох місцях. Перш ніж запускати агрегатор на сервері, зупини його на Маку (це робить `deploy/migrate.sh`).
- Якщо крок не вдався двічі, опиши помилку людині й спитай, що робити.

Загалом 1-2 години, з них ~30 хвилин дій людини.

## 1. Перевір Мак

```bash
sw_vers -productVersion; python3 --version; xcode-select -p; git --version
```

**Перевірка:** macOS 13+, Python 3.11+, Command Line Tools встановлені. Якщо `xcode-select -p` дає помилку, попроси людину виконати `xcode-select --install` (потрібен пароль Мака).

## 2. Ключі Telegram API

**Людина** (5 хв):
1. Відкрити https://my.telegram.org, увійти своїм номером.
2. API development tools → створити застосунок (назва й опис будь-які).
3. Скопіювати `api_id` і `api_hash`.

Ти: створи `.env` і відкрий його людині, щоб вона вставила значення сама:

```bash
cp .env.example .env && open -e .env
```

`TG_API_ID` і `TG_API_HASH` заповнює людина, `BOT_TOKEN` лишається порожнім.

**Перевірка:** `grep -c '^TG_API_ID=[0-9]\+$' .env` дає `1`.

## 3. Вхід у Telegram і бот

```bash
python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt
```

**Людина:** запускає вхід сама, бо скрипт питає телефон, код і пароль 2FA. У Claude Code це рядок з `!` на початку:

```
! .venv/bin/python setup_bot.py
```

Скрипт входить в акаунт, створює бота через @BotFather, записує токен у `.env` і натискає Start у боті.

**Перевірка:** є файли `account.session` і `bot.session`, а `grep -c '^BOT_TOKEN=.\+' .env` дає `1`.

## 4. Перший запуск на Маку

Агрегатор створює базу, токен API (`.api_token`) і службовий канал «Агрегатор · буфер». Запусти його у фоні й зупини, коли побачиш `Listening`:

```bash
.venv/bin/python aggregator.py > aggregator.log 2>&1 &
```

**Перевірка:** у `aggregator.log` є `Listening` і `Dedup model ready` (перший раз модель качається ~1 хв), є файли `aggregator.db` і `.api_token`. Після цього зупини процес.

## 5. Сервер Oracle

**Людина** (20-40 хв):
1. Зареєструватися на https://signup.cloud.oracle.com. Домашній регіон обирається назавжди: бери найближчий. Потрібна картка, з неї знімуть і повернуть ~$1 для перевірки.
2. Перейти на Pay As You Go: Billing → Upgrade and Manage Payment. На безкоштовному тріалі ARM-машини часто недоступні («Out of capacity»), а на PAYG вони створюються. Ресурси Always Free і далі коштують $0.
3. Поставити сповіщення: Billing → Budgets → Create budget на $1.

Ти: згенеруй ключ для сервера:

```bash
ssh-keygen -t ed25519 -N "" -C newsagg -f ~/.ssh/newsagg_ed25519 && cat ~/.ssh/newsagg_ed25519.pub
```

**Людина** створює машину (якщо в тебе є доступ до браузера, можеш заповнити форму сам): Compute → Instances → Create instance.

| Поле | Значення |
|---|---|
| Image | Canonical Ubuntu 24.04 |
| Shape | Ampere → VM.Standard.A1.Flex, 2 OCPU, 12 GB (безкоштовно до 4 OCPU / 24 GB) |
| Networking | Create new virtual cloud network, public subnet |
| SSH keys | Paste public key: вміст `~/.ssh/newsagg_ed25519.pub` |
| Boot volume | без змін |

Після створення: instance → Networking → VNIC → IP administration → ⋯ → Edit → Ephemeral public IP → Update. Людина дає тобі цю IP-адресу.

Ти: додай хост (підстав IP):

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

**Перевірка:** `ssh -o StrictHostKeyChecking=accept-new newsagg uname -m` дає `aarch64`.

## 6. Розгортання на сервері

```bash
deploy/deploy.sh --setup
deploy/migrate.sh
```

`--setup` ставить Python, залежності, сервіс systemd і ротацію логів. `migrate.sh` зупиняє агрегатор на Маку і переносить базу, сесії, `.env` і `.api_token` на сервер через `scp`.

**Перевірка:**

```bash
ssh newsagg 'systemctl is-active newsagg; curl -s -H "X-Token: $(cat newsagg/.api_token)" 127.0.0.1:8765/health'
```

Має бути `active` і `"ok": true`.

## 7. Застосунок у рядку меню

```bash
native/build.sh --install
```

Збирає застосунок, ставить його в `~/Applications`, прописує SSH-хост `newsagg` і запускає. Токен застосунок бере з `.api_token` у цьому репозиторії. Якщо хост називається інакше: `NEWSAGG_HOST=<alias> native/build.sh --install`.

**Перевірка:** `curl -s -H "X-Token: $(cat .api_token)" 127.0.0.1:18765/health` дає `"ok": true` (через тунель застосунку).

**Людина:** у меню газети ввімкнути «Запускати при вході».

## 8. Нічний бекап

```bash
deploy/install_backup.sh
```

**Перевірка:** у `~/Backups/newsagg` з'явився файл `aggregator-<дата>.db`.

## 9. Перші теми

**Людина** в адмінці (меню газети → Відкрити адмінку):
1. Внизу зліва «Нова тема» → назва, наприклад «Новини». Агрегатор сам створить групу в Telegram і додасть туди бота.
2. У списку джерел вибрати для каналу тему. Нові пости з нього підуть у цю групу, а сам канал піде в архів без звуку.

Далі див. [usage.md](usage.md). Готово.
