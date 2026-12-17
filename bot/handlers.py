"""Обработчики Telegram-бота TaraCoin (aiogram 3)."""
from __future__ import annotations

import logging
from typing import Callable

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, Message,
                           WebAppInfo)

log = logging.getLogger("taracoin.bot")

WELCOME = (
    "🪳 <b>Добро пожаловать в TaraCoin!</b>\n\n"
    "Тапай по своему таракану, собирай монеты <b>TARA</b>, прокачивай силу и энергию "
    "и проходи 50 уровней! Каждые 5 уровней твой таракан эволюционирует 🔥\n\n"
    "🏆 Поднимайся в топ игроков.\n"
    "👥 Приглашай друзей — получай бонусы за каждого.\n\n"
    "Жми кнопку ниже и начинай игру 👇"
)


def game_keyboard(url: str, ref: int | None = None) -> InlineKeyboardMarkup:
    app_url = url + (f"/?ref={ref}" if ref else "/")
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🪳 Играть в TaraCoin", web_app=WebAppInfo(url=app_url))],
    ])


def parse_ref(arg: str | None) -> int | None:
    if arg and arg.startswith("ref_") and arg[4:].isdigit():
        return int(arg[4:])
    return None


def build_router(webapp_url: str, on_referral: Callable[[dict, int], bool] | None = None,
                 stats: Callable[[], dict] | None = None, admin_ids: set[int] | None = None,
                 admin_usernames: set[str] | None = None) -> Router:
    url = webapp_url.rstrip("/")
    router = Router()
    admin_names = {n.strip().lstrip("@").lower() for n in (admin_usernames or set()) if n.strip()}

    def is_admin(user) -> bool:
        if not user:
            return False
        if user.id in (admin_ids or set()):
            return True
        return bool(user.username) and user.username.lower() in admin_names

    @router.message(CommandStart())
    async def start(message: Message, command: CommandObject):
        ref = parse_ref(command.args)
        if ref and message.from_user and ref != message.from_user.id and on_referral:
            try:
                u = message.from_user
                on_referral({"id": u.id, "first_name": u.first_name, "username": u.username,
                             "is_premium": bool(u.is_premium)}, ref)
            except Exception:
                log.exception("referral error")
        await message.answer(WELCOME, reply_markup=game_keyboard(url, ref), parse_mode="HTML")

    @router.message(Command("help"))
    async def help_cmd(message: Message):
        await message.answer(
            "ℹ️ <b>Как играть в TaraCoin</b>\n\n"
            "• Тапай по таракану — получай TARA\n"
            "• Энергия тратится на тапы и сама восстанавливается\n"
            "• Покупай улучшения: сила тапа, энергия, авто-тапер\n"
            "• Выполняй задания и забирай ежедневный бонус\n"
            "• 50 уровней: каждые 5 уровней таракан эволюционирует (10 обликов) и даёт больше за тап\n"
            "• Приглашай друзей — бонус тебе и другу",
            reply_markup=game_keyboard(url), parse_mode="HTML")

    @router.message(Command("stats"))
    async def stats_cmd(message: Message):
        if not stats or not is_admin(message.from_user):
            return
        s = stats()
        await message.answer("📊 Статистика TaraCoin\n" + "\n".join(f"{k}: {v}" for k, v in s.items()))

    @router.message(F.text)
    async def any_text(message: Message):
        await message.answer("Жми кнопку, чтобы открыть игру 👇", reply_markup=game_keyboard(url))

    return router


async def setup_bot(bot: Bot, webapp_url: str) -> None:
    """Кнопка меню «Играть» и список команд."""
    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="🪳 Играть", web_app=WebAppInfo(url=webapp_url.rstrip("/") + "/")))
        await bot.set_my_commands([BotCommand(command="start", description="Запустить игру"),
                                   BotCommand(command="help", description="Как играть")])
    except Exception:
        log.exception("setup_bot failed")
