# ⚡ LOE bot — график отключений для группы 6.2

Бесплатно, без сервера: крутится на GitHub Actions раз в 10 минут.

- каждый день после 07:00 (Киев) — сводка на сегодня (+ завтра, если уже опубликован);
- график поменялся **в твоей группе** — сообщение «было → стало»;
- появился график на завтра — сообщение;
- сайт ЛОЕ лёг / не пускает — одно предупреждение и одно «починилось», без спама.

Источник — `api.loe.lviv.ua/api/menus?page=1&type=photo-grafic`, тот же JSON, из которого рисуется poweron.loe.lviv.ua. API неофициальное: если ЛОЕ его поменяют, смотри вкладку Actions.

## Настройка (~10 минут)

1. **Бот.** В Telegram: @BotFather → `/newbot` → получишь токен вида `123456:ABC...`.
2. **Chat ID.** Напиши своему боту любое сообщение, потом открой в браузере
   `https://api.telegram.org/bot<ТОКЕН>/getUpdates` и найди `"chat":{"id":123456789`. Это число и есть chat id.
3. **Репозиторий.** github.com → New repository → `loe-bot` → **Public** (минуты Actions бесплатны без лимита; токен всё равно лежит в секретах, а не в коде).
   Залей все файлы, включая скрытую папку `.github/workflows/`.
4. **Секреты.** Settings → Secrets and variables → Actions → New repository secret:
   - `TELEGRAM_BOT_TOKEN` — токен,
   - `TELEGRAM_CHAT_ID` — chat id.
5. **Проверка.** Actions → LOE bot → Run workflow (mode = `now`) — в Telegram должен прийти текущий график.

Дальше всё само. `state.json` бот коммитит сам — так он помнит, что уже присылал (и заодно GitHub не отключит крон за неактивность).

## Настройки

В `.github/workflows/loe-bot.yml`:
- `LOE_GROUP` — группа (по умолчанию `6.2`);
- `DAILY_HOUR` — час ежедневной сводки по Киеву;
- `cron` — частота. Для **приватного** репо ставь `*/30 * * * *`, иначе не влезешь в бесплатные 2000 минут в месяц.

## Если пришло «⚠️ HTTP 403»

Значит ЛОЕ режет IP-адреса GitHub (такое у них бывает). Тот же скрипт без изменений работает на любом Linux с Python 3.9+, например на Oracle Cloud Always Free:

```bash
crontab -e
*/10 * * * * cd ~/loe-bot && TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... python3 loe_bot.py >> bot.log 2>&1
```

## Тесты

```bash
python3 -m unittest -v
```
