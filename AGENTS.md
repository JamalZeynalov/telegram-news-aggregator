# Для агентів

Налаштування з нуля: [docs/setup.md](docs/setup.md). Обслуговування: [docs/operations.md](docs/operations.md).

## Як влаштовано

- `aggregator.py`: Telethon userbot читає канали людини, бот пересилає пости в групи-теми через службовий канал «Агрегатор · буфер».
- `dedup.py`: дублікати (MiniLM через fastembed + perceptual hash фото), категорії-фільтри, ключові слова.
- `ads.py`: реклама за посиланнями, без AI.
- `api.py`: HTTP API і сторінка `app/index.html` на `127.0.0.1:8765`, заголовок `X-Token` з `.api_token`.
- `native/`: застосунок у рядку меню (Swift, AppKit). Тримає SSH-тунель `127.0.0.1:18765 → сервер:8765`, показує адмінку у WKWebView і передає токен як `window.NEWSAGG`.
- `deploy/`: сервер Ubuntu (systemd `newsagg`, код у `~/newsagg`), SSH-хост `newsagg`.

## Правила

- Секрети ніколи не потрапляють у git, чат і логи: `.env`, `*.session`, `.api_token`, `aggregator.db`. На сервер вони йдуть тільки через `scp` (`deploy/migrate.sh`).
- Сесія Telegram працює тільки в одному місці. Зупини один екземпляр, перш ніж запускати інший, бо інакше буде `AUTH_KEY_DUPLICATED`.
- Без платних API: усе рахується локально.
- Зміни в Python або `app/` викочуються через `deploy/deploy.sh` (копіює лише файли з git). Зміни в `native/` вимагають `native/build.sh --install`.
- Інтерфейс і тексти для людини українською.
