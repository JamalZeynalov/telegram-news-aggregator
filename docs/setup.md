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
pwd; sw_vers -productVersion; xcode-select -p; python3 --version; brew --version
```

**Перевірка:**
- macOS 13+.
- Репозиторій лежить не в `~/Desktop`, `~/Documents` чи `~/Downloads`: туди macOS не пускає фонові задачі (бекап) без окремого дозволу. Якщо лежить, запропонуй перенести, наприклад у `~/telegram-news-aggregator`.
- Command Line Tools є. Якщо `xcode-select -p` дає помилку, людина виконує `xcode-select --install` (потрібен пароль Мака, ~10 хв).
- Python 3.10+. Системний Python у macOS 3.9, його мало. Тоді `brew install python@3.12` і далі всюди замість `python3` пиши `python3.12`. Якщо немає й Homebrew, людина ставить його командою з https://brew.sh (потрібен пароль Мака).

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

**Людина** запускає вхід сама у своєму терміналі (Terminal.app або панель терміналу в застосунку агента), бо скрипт питає телефон, код і пароль 2FA. Дай їй команду з повним шляхом:

```bash
cd <шлях до репозиторію> && .venv/bin/python setup_bot.py
```

Скрипт входить в акаунт, створює бота через @BotFather, записує токен у `.env` і натискає Start у боті.

**Перевірка:** є файли `account.session` і `bot.session`, а `grep -c '^BOT_TOKEN=.\+' .env` дає `1`.

## 4. Перший запуск на Маку

Агрегатор створює базу, токен API (`.api_token`) і службовий канал «Агрегатор · буфер», а ще качає модель для дублікатів (~1 хв):

```bash
.venv/bin/python aggregator.py > aggregator.log 2>&1 &
```

**Перевірка:** у `aggregator.log` є `Listening` і `Dedup model ready`, є файли `aggregator.db` і `.api_token`. Тоді зупини процес і переконайся, що він зник:

```bash
pkill -f "python.*aggregator.py"; sleep 3; pgrep -f "python.*aggregator.py" || echo stopped
```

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

**Перевірка:** `ssh -o StrictHostKeyChecking=accept-new newsagg uname -m` дає `aarch64`. Якщо з'єднання висне, машина ще завантажується: зачекай 2 хв і повтори.

## 6. Розгортання на сервері

```bash
deploy/deploy.sh --setup
deploy/migrate.sh
```

`--setup` копіює код і ставить Python, залежності, сервіс systemd і ротацію логів (~5 хв; на свіжій машині ще до 10 хв чекає, поки Ubuntu доставить оновлення). `migrate.sh` переносить базу, сесії, `.env` і `.api_token` через `scp` і запускає сервіс. Він відмовиться працювати, якщо агрегатор ще запущений на Маку.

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

**Людина:** у меню газети ввімкнути «Запускати при вході» і дозволити сповіщення, якщо macOS спитає.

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
