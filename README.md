# 🪳 TARAKAN CHAKAM

Telegram Mini App игра в жанре **Tap-to-Earn / Clicker / Idle**: тапай по таракану, собирай внутриигровые **TCH**, прокачивайся, открывай новых тараканов и поднимайся в топ.

> TCH — только внутриигровые очки с серверным учётом. Реальных выплат нет.

## ✨ Что есть в игре

- **Тап по таракану** — анимация, всплывающие `+N`, вибрация (Telegram HapticFeedback), мультитач.
- **Энергия** — тратится на тапы, восстанавливается автоматически (и на сервере, и в интерфейсе).
- **Уровни** — 10 рангов: Личинка → Малыш → Уличный → Гангстер → Кибер-боец → Авторитет → Барон → Король → Император → Легенда.
- **Улучшения (Буст)** — сила тапа, запас энергии, скорость восстановления, авто-тапер (пассивный доход до 3 часов офлайн).
- **Задания** — 11 заданий с наградами + ежедневный бонус с серией на 7 дней (+ задание «Подпишись на канал», если задан `CHANNEL_URL`).
- **Коллекция** — 5 тараканов (Чак, Малыш Чак, Гангстер, Кибер-Таракан, Король), каждый даёт множитель дохода. Открытие за TCH + требование уровня, выбор активного.
- **Топ игроков** — живой рейтинг из базы данных + твоё место.
- **Друзья (рефералы)** — личная ссылка `https://t.me/Tarakan1231_bot?start=ref_<id>`, бонус 5 000 TCH тебе и 2 500 TCH другу.
- **Админ-панель** — статистика, начисление TCH, восстановление энергии (для ID из `ADMIN_IDS`), команда бота `/stats`.
- **Защита** — проверка подписи Telegram `initData` (HMAC-SHA256), анти-чит по скорости тапов и энергии, весь баланс считается на сервере.
- **Браузерный режим** — без `BOT_TOKEN` игру можно открыть в обычном браузере для теста.

## 🧱 Структура

```
app/game.py      — игровая логика и база SQLite
app/main.py      — FastAPI: API /api/*, фронтенд /, картинки /assets, webhook бота /tg/webhook
bot/handlers.py  — бот на aiogram 3 (/start, рефералы, кнопка WebApp)
bot/main.py      — отдельный запуск бота (polling), если не нужен webhook
static/          — фронтенд (HTML/CSS/JS, без сборки) и картинки тараканов
tests/           — автотесты API
```

Один веб-сервис отдаёт и игру, и API, и (при `BOT_MODE=webhook`) сам принимает сообщения бота — **деплоить нужно только один сервис**.

## 🚀 Деплой на Render (бесплатно)

1. Зайди на [render.com](https://render.com) через GitHub.
2. **New → Blueprint** → выбери репозиторий `tarakan-chakam` (файл `render.yaml` подхватится сам).
3. Заполни переменные:
   - `BOT_TOKEN` — токен бота от @BotFather;
   - `WEBAPP_URL` — адрес сервиса, например `https://tarakan-chakam.onrender.com` (видно после создания; можно вписать и нажать *Manual Deploy*);
   - `ADMIN_IDS` — твой Telegram ID.
4. После деплоя сервис сам поставит webhook и кнопку меню «🪳 Играть» у бота. Напиши боту `/start`.

⚠️ На бесплатном Render диск временный: при новом деплое база SQLite обнуляется, а после 15 минут простоя сервис засыпает (первое сообщение будит его ~30–60 сек). Для постоянной базы подключи Disk и укажи `DATABASE_URL=sqlite:////var/data/tarakan.db`.

## 🚂 Деплой на Railway

New Project → Deploy from GitHub repo → переменные `BOT_TOKEN`, `WEBAPP_URL` (домен из Settings → Networking → Generate Domain), `ADMIN_IDS`. Сборка по `Dockerfile` (`railway.json`). Для сохранения базы добавь Volume в `/app/data`.

## 💻 Локальный запуск

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload        # http://localhost:8000 — браузерный режим
python -m pytest -q                  # тесты
```

Бот отдельно (polling): `BOT_TOKEN=... WEBAPP_URL=https://... BOT_MODE=off python -m bot.main` (в веб-сервисе тогда поставь `BOT_MODE=off`).

## 🔐 Безопасность

Токен бота **никогда не храни в коде** — только в переменных окружения хостинга. Файл `.env` в `.gitignore`.

## 📡 API

| Метод | Путь | Описание |
|---|---|---|
| GET | /api/health | Проверка сервиса |
| GET | /api/config | Уровни, скины, имя бота |
| POST | /api/init | Вход/регистрация (+ реферал) |
| GET | /api/state | Состояние игрока |
| POST | /api/tap | Пакет тапов `{count}` |
| POST | /api/upgrade | Купить улучшение `{key}` |
| GET/POST | /api/tasks, /api/tasks/claim, /api/daily/claim | Задания и ежедневный бонус |
| GET/POST | /api/skins, /api/skins/unlock, /api/skins/equip | Коллекция |
| GET | /api/leaderboard | Топ игроков |
| GET | /api/referrals | Реферальная ссылка и друзья |
| GET/POST | /api/admin/stats, /api/admin/grant, /api/admin/refill | Админка |

Авторизация: заголовок `X-Telegram-Init-Data` (Telegram.WebApp.initData).
