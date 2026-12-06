# 🎰 OwlSpinBot — Рулетка + Дуэли + Крестики-нолики

Игровой Telegram-бот на aiogram 3 (SQLite): рулетка 0–12, дуэли 1v1,
крестики-нолики, экономика и админ-панель. Только внутриигровые монеты.

## Запуск 24/7 на GitHub Actions

Бот крутится в `.github/workflows/bot.yml`: каждые 6 часов стартует новый
прогон на ~5 ч 40 мин, база (SQLite) сохраняется в кэше Actions и
восстанавливается на следующем запуске. Публичный репозиторий — без лимита минут.

Нужно один раз добавить секреты: **Settings → Secrets and variables → Actions**:

| Секрет | Значение |
|---|---|
| `BOT_TOKEN` | токен от [@BotFather](https://t.me/BotFather) |
| `ADMIN_IDS` | ваш Telegram ID (например `1276659834`) |

Затем: **Actions → OwlSpinBot 24/7 → Run workflow**.

> Два процесса с одним токеном одновременно нельзя — за это отвечает
> `concurrency` в workflow. Локальный запуск бота остановите.

## Локальный запуск

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # BOT_TOKEN и ADMIN_IDS
python -m bot.main
```

## Команды игрока

| Команда | Что делает |
|---|---|
| `/start` | регистрация, бонус новичка |
| `/profile` `/balance` `/history` `/top` | профиль, баланс, история, топ |
| `/bonus` | ежедневный бонус (только в личке) |
| `/transfer @ник 100` | перевод монет |
| `рулетка` → ставки → `го` | раунд рулетки |
| `дуэль 100` | вызов 1v1 |
| `кн 100` | крестики-нолики 1v1 |

Ставки: `100 к` / `100 ч` / `100з` / `100 7` / `100 3-8` / `ва-банк к`.
Выплаты: красное/чёрное ×2, число 1–12 ×12, зеро ×13, диапазон 13 ÷ чисел внутри
(границы диапазона не играют). Управление: `ставки`, `удвоить`, `отмена`, `повторить`.

## Админ-панель

`/admin` — кнопки, `/adminhelp` — справка. Команды: `/give`, `/take`, `/setbal`,
`/zero`, `/wall`, `/userinfo`, `/ban`, `/unban`, `/recent`, `/stats`, `/broadcast`,
`/setbonus`, `/setwelcome`, `/toggle <roulette|duel|ttt>`, `/limits`, `/setlimits`,
`/adminlogs`. Доступ только для ID из `ADMIN_IDS`.

## Структура

```
bot/main.py          запуск, polling, janitor, heartbeat
bot/handlers/        user (start, profile, balance, games) и admin
bot/services/        economy, settings, roulette, duel, tictactoe, janitor
bot/database/        SQLite-слой, модели и SQL-запросы
bot/keyboards/ bot/middlewares/ bot/utils/
```

Подробные инструкции по VPS и бесплатному хостингу — в `deploy/`
(`FREE_24_7.md` уже в репозитории).
