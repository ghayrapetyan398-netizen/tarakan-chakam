"""Отдельный запуск бота (long polling).

Используйте, только если бот НЕ работает внутри веб-сервиса (BOT_MODE=webhook).
    BOT_TOKEN=... WEBAPP_URL=https://your-app.onrender.com python -m bot.main
"""
import asyncio
import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiogram import Bot, Dispatcher  # noqa: E402

from bot.handlers import build_router, setup_bot  # noqa: E402


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    token = os.environ.get("BOT_TOKEN", "").strip()
    url = os.environ.get("WEBAPP_URL", "").strip().rstrip("/")
    if not token or not url:
        raise SystemExit("Нужны переменные окружения BOT_TOKEN и WEBAPP_URL")
    bot = Bot(token)
    dp = Dispatcher()
    ids = {int(x) for x in os.environ.get("ADMIN_IDS", "").replace(";", ",").split(",") if x.strip().lstrip("-").isdigit()}
    names = {x.strip().lstrip("@").lower() for x in os.environ.get("ADMIN_USERNAMES", "").replace(";", ",").split(",") if x.strip()}
    dp.include_router(build_router(url, admin_ids=ids, admin_usernames=names))
    await bot.delete_webhook(drop_pending_updates=False)
    await setup_bot(bot, url)
    logging.info("Бот запущен (polling)")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
