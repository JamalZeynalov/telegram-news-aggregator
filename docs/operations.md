# Обслуговування

## Команди

| Що | Команда |
|---|---|
| Тести перед деплоєм (~1 с) | `.venv/bin/python -m pytest -q` |
| Викотити зміни коду на сервер (~30 с) | `deploy/deploy.sh` |
| Перезібрати застосунок (~1 хв) | `native/build.sh --install` |
| Лог | `ssh newsagg 'tail -50 newsagg/aggregator.log'` |
| Перезапуск | меню газети → Перезапустити агрегатор, або `ssh newsagg sudo systemctl restart newsagg` |
| Стан | `ssh newsagg systemctl status newsagg` |

`deploy.sh` копіює лише файли, які є в git: новий файл спершу додай через `git add`.

## Що де

| | Де |
|---|---|
| Код і дані на сервері | `~/newsagg` (користувач `ubuntu`) |
| Сервіс | systemd `newsagg`: стартує із системою, перезапускається після падіння |
| Лог | `~/newsagg/aggregator.log`, ротується щодня |
| Бекап | щоночі о 03:30 у `~/Backups/newsagg` на Маку, 14 днів |
| Застосунок | `~/Applications/Агрегатор новин (меню).app`, налаштування в `defaults read local.newsagg.menubar` |

Адмінка на сервері слухає лише `127.0.0.1:8765`. Ззовні відкритий тільки SSH із входом за ключем.

## Типові проблеми

| Симптом | Причина й рішення |
|---|---|
| «Out of capacity» при створенні машини в Oracle | немає вільних ARM у регіоні. Перейди на Pay As You Go або повтори пізніше |
| `deploy.sh --setup` падає на apt | свіжа машина ще ставить оновлення. Скрипт чекає на блокування до 10 хв, просто запусти ще раз |
| Застосунок показує «Агрегатор недоступний» | `ssh newsagg` не проходить (інтернет, IP змінився) або сервіс упав. Перевір `ssh newsagg systemctl is-active newsagg` |
| `AUTH_KEY_DUPLICATED` у лозі | сесія запущена у двох місцях. Зупини зайвий екземпляр |
| Пости перестали приходити, хоча сервіс активний | меню газети → Перезапустити агрегатор |

## Повернутись на Мак

1. `ssh newsagg sudo systemctl stop newsagg`
2. `scp newsagg:'newsagg/{aggregator.db,account.session,bot.session}' .`
3. `./install_autostart.sh` (launchd, автозапуск і перезапуск)
4. `NEWSAGG_HOST= native/build.sh --install` (застосунок без тунелю, адреса `http://127.0.0.1:8765`)
