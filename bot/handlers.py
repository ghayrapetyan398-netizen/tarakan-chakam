"""Обработчики Telegram-бота TaraCoin (aiogram 3)."""
from __future__ import annotations

import logging
from typing import Callable

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, Message,
                           PreCheckoutQuery, WebAppInfo)

from app import game as G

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


def parse_star_payload(payload: str | None) -> str | None:
    if not payload or not payload.startswith("star:"):
        return None
    parts = payload.split(":")
    if len(parts) < 2:
        return None
    item_id = parts[1]
    return item_id if item_id in G.STARS_SHOP_BY_ID else None


def build_router(
    webapp_url: str,
    on_referral: Callable[[dict, int], bool] | None = None,
    stats: Callable[[], dict] | None = None,
    admin_ids: set[int] | None = None,
    admin_usernames: set[str] | None = None,
    on_star_payment: Callable[[dict, str, int, str, str], dict] | None = None,
) -> Router:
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
            "🪳 <b>TaraCoin — как играть:</b>\n"
            "• Тапай по таракану и копи монеты <b>TARA</b>\n"
            "• Покупай улучшения (сила тапа, энергия, авто-тапер)\n"
            "• Выполняй задания и забирай ежедневный бонус\n"
            "• Каждые 5 уровней (до 50-го!) таракан эволюционирует в новую форму\n"
            "• В магазине за ⭐ Telegram Stars доступны бусты и пополнение энергии\n"
            "• Приглашай друзей во вкладке «Друзья» за бонус!",
            reply_markup=game_keyboard(url),
            parse_mode="HTML",
        )

    @router.message(Command("stats"))
    async def stats_cmd(message: Message):
        if not stats or not is_admin(message.from_user):
            return
        s = stats()
        await message.answer(
            f"📊 <b>TaraCoin</b>\n"
            f"Игроков: <b>{s['players']}</b> (за 24ч: {s['active_24h']}, новых: {s['new_24h']})\n"
            f"Тапов: <b>{s['total_taps']:,}</b>\n"
            f"Заработано TARA: <b>{s['total_earned']:,}</b>\n"
            f"Рефералов: <b>{s['referrals']}</b> · Эволюций: <b>{s['skins_unlocked']}</b>\n"
            f"⭐ Покупок: <b>{s.get('star_purchases', 0)}</b> (всего <b>{s.get('stars_earned', 0)} ⭐</b>)",
            parse_mode="HTML",
        )

    @router.pre_checkout_query()
    async def pre_checkout(query: PreCheckoutQuery):
        item_id = parse_star_payload(query.invoice_payload)
        if not item_id:
            await query.answer(ok=False, error_message="Товар не найден")
            return
        await query.answer(ok=True)

    @router.message(F.successful_payment)
    async def successful_payment(message: Message):
        sp = message.successful_payment
        if not sp or not message.from_user:
            return
        item_id = parse_star_payload(sp.invoice_payload)
        if not item_id or not on_star_payment:
            log.warning("Неизвестный платёж Stars: payload=%s", sp.invoice_payload)
            return
        u = message.from_user
        user_dict = {
            "id": u.id,
            "first_name": u.first_name,
            "username": u.username,
            "is_premium": bool(u.is_premium),
        }
        try:
            res = on_star_payment(
                user_dict,
                item_id,
                int(sp.total_amount),
                sp.invoice_payload,
                sp.telegram_payment_charge_id,
            )
            item = res["item"]
            await message.answer(
                f"⭐ <b>Оплата прошла!</b>\n\n"
                f"Получено: <b>{item['title']}</b>\n"
                f"Возвращайся в TaraCoin — бонус уже активен!",
                reply_markup=game_keyboard(url),
                parse_mode="HTML",
            )
        except Exception:
            log.exception("Ошибка начисления Stars-покупки")

    @router.message(F.text)
    async def fallback(message: Message):
        await message.answer("Жми кнопку, чтобы открыть TaraCoin 🪳", reply_markup=game_keyboard(url))

    return router


async def setup_bot(bot: Bot, webapp_url: str) -> None:
    """Настроить команды бота и синюю кнопку меню «Играть» в Telegram."""
    url = webapp_url.rstrip("/") + "/"
    await bot.set_my_commands([
        BotCommand(command="start", description="🪳 Играть в TaraCoin"),
        BotCommand(command="help", description="Как играть"),
    ])
    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="🪳 Играть", web_app=WebAppInfo(url=url)))
