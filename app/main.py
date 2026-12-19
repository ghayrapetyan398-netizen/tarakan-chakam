"""TaraCoin — веб-сервис: API + фронтенд + Telegram-бот через webhook + Stars."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
import urllib.error
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import game as G

log = logging.getLogger("taracoin")
logging.basicConfig(level=logging.INFO)

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
VERSION = "2.1.0"


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def bot_token() -> str:
    return env("BOT_TOKEN")


def allow_dev_login() -> bool:
    val = env("ALLOW_DEV_LOGIN").lower()
    if val in ("1", "true", "yes"):
        return True
    if val in ("0", "false", "no"):
        return False
    return not bot_token()


def admin_ids() -> set[int]:
    out = set()
    for part in env("ADMIN_IDS").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return out


def admin_usernames() -> set[str]:
    out = set()
    for part in env("ADMIN_USERNAMES").replace(";", ",").split(","):
        part = part.strip().lstrip("@").strip().lower()
        if part:
            out.add(part)
    return out


def is_admin_user(user_id, username: str | None) -> bool:
    try:
        if int(user_id) in admin_ids():
            return True
    except (TypeError, ValueError):
        pass
    name = (username or "").strip().lstrip("@").lower()
    return bool(name) and name in admin_usernames()


def bot_username() -> str:
    return env("BOT_USERNAME", "Tarakan1231_bot").lstrip("@")


# ---------------------------------------------------------------- Telegram Bot API helpers
def tg_api_call(method: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Синхронный вызов Telegram Bot API (для getChatMember / createInvoiceLink)."""
    token = bot_token()
    if not token:
        raise G.GameError("Бот не подключён (не задан BOT_TOKEN)", 503)
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            err_body = json.loads(e.read().decode("utf-8"))
            desc = err_body.get("description", str(e))
        except Exception:
            desc = str(e)
        return {"ok": False, "description": desc, "error_code": e.code}
    except Exception as e:
        return {"ok": False, "description": str(e)}
    return body


def check_channel_subscription(channel_username: str, user_id: int) -> None:
    """Проверяет подписку пользователя на канал через getChatMember."""
    res = tg_api_call("getChatMember", {"chat_id": channel_username, "user_id": int(user_id)})
    if not res.get("ok"):
        raise G.GameError(
            f"Не удалось проверить подписку на {channel_username}. "
            f"Убедись, что бот @{bot_username()} добавлен в администраторы канала.",
            400,
        )
    member = res.get("result") or {}
    status = member.get("status", "")
    if status in ("creator", "administrator", "member"):
        return
    if status == "restricted" and member.get("is_member", True):
        return
    raise G.GameError("Подписка не найдена! Сначала подпишись на канал, затем нажми «Проверить и забрать».", 400)


def create_stars_invoice_link(item: dict, user_id: int) -> tuple[str, str]:
    """Создаёт ссылку на оплату через Telegram Stars (XTR)."""
    payload = f"star:{item['id']}:{int(user_id)}:{int(time.time())}"
    res = tg_api_call(
        "createInvoiceLink",
        {
            "title": item["title"],
            "description": item["desc"],
            "payload": payload,
            "provider_token": "",
            "currency": "XTR",
            "prices": [{"label": item["title"], "amount": int(item["stars"])}],
        },
    )
    if not res.get("ok") or not res.get("result"):
        desc = res.get("description", "ошибка Telegram")
        raise G.GameError(f"Не удалось создать счёт Telegram Stars: {desc}", 502)
    return str(res["result"]), payload


# ---------------------------------------------------------------- Telegram initData
def verify_init_data(init_data: str, token: str, max_age: int = 86400) -> dict:
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received = pairs.pop("hash", None)
    if not received:
        raise ValueError("нет hash")
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        raise ValueError("неверная подпись")
    auth_date = int(pairs.get("auth_date", "0") or 0)
    if max_age and time.time() - auth_date > max_age:
        raise ValueError("initData устарели")
    user = json.loads(pairs.get("user", "{}"))
    if "id" not in user:
        raise ValueError("нет пользователя")
    user["start_param"] = pairs.get("start_param")
    return user


class Auth:
    def __init__(self, user: dict):
        self.user = user
        self.id = int(user["id"])
        self.is_admin = is_admin_user(self.id, user.get("username"))


def get_auth(
    x_telegram_init_data: str | None = Header(default=None),
    x_dev_user_id: str | None = Header(default=None),
    x_dev_user_name: str | None = Header(default=None),
) -> Auth:
    token = bot_token()
    if x_telegram_init_data and token:
        try:
            return Auth(verify_init_data(x_telegram_init_data, token, int(env("INIT_DATA_MAX_AGE", "86400"))))
        except ValueError as e:
            raise HTTPException(401, f"Telegram auth failed: {e}")
    if allow_dev_login():
        if x_telegram_init_data and not token:
            pairs = dict(parse_qsl(x_telegram_init_data))
            try:
                user = json.loads(pairs.get("user", "{}"))
                if "id" in user:
                    user["start_param"] = pairs.get("start_param")
                    return Auth(user)
            except ValueError:
                pass
        raw = (x_dev_user_id or "1").strip()
        if not raw.isdigit():
            raise HTTPException(400, "bad dev user id")
        return Auth({"id": -int(raw), "first_name": (x_dev_user_name or "Гость")[:32], "username": None})
    raise HTTPException(401, "Открой игру через Telegram")


# ---------------------------------------------------------------- приложение
_game: G.Game | None = None


def get_game() -> G.Game:
    global _game
    if _game is None:
        _game = G.Game(G.db_path_from_env())
    return _game


def reset_game(path: str) -> G.Game:
    global _game
    _game = G.Game(path)
    return _game


_tg = {"bot": None, "dp": None, "secret": None}


async def _start_bot_webhook() -> None:
    token, url = bot_token(), env("WEBAPP_URL").rstrip("/")
    if not token or not url or env("BOT_MODE", "webhook").lower() != "webhook":
        log.info("Бот в веб-сервисе выключен (нужны BOT_TOKEN, WEBAPP_URL и BOT_MODE=webhook)")
        return
    try:
        from aiogram import Bot, Dispatcher
        from bot.handlers import build_router, setup_bot

        bot = Bot(token)
        dp = Dispatcher()
        dp.include_router(
            build_router(
                url,
                on_referral=lambda u, r: get_game().register_referral(u, r),
                stats=lambda: get_game().admin_stats(),
                admin_ids=admin_ids(),
                admin_usernames=admin_usernames(),
                on_star_payment=lambda u, item_id, stars, payload, charge_id: get_game().fulfill_star_purchase(
                    u, item_id, stars, payload, charge_id
                ),
            )
        )
        secret = hashlib.sha256(("wh:" + token).encode()).hexdigest()[:48]
        await bot.set_webhook(
            f"{url}/tg/webhook",
            secret_token=secret,
            drop_pending_updates=False,
            allowed_updates=["message", "callback_query", "pre_checkout_query"],
        )
        await setup_bot(bot, url)
        _tg.update(bot=bot, dp=dp, secret=secret)
        log.info("Webhook бота установлен: %s/tg/webhook", url)
    except Exception as e:
        log.exception("Не удалось запустить бота: %s", e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_game()
    await _start_bot_webhook()
    yield
    if _tg["bot"] is not None:
        await _tg["bot"].session.close()


app = FastAPI(title="TaraCoin", version=VERSION, lifespan=lifespan)


@app.exception_handler(G.GameError)
async def game_error_handler(_: Request, exc: G.GameError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status)


class InitBody(BaseModel):
    start_param: str | None = None
    ref: str | None = None


class TapBody(BaseModel):
    count: int = Field(ge=1, le=1000)


class KeyBody(BaseModel):
    key: str


class TaskBody(BaseModel):
    task_id: str


class SponsorClaimBody(BaseModel):
    task_id: int


class SponsorCreateBody(BaseModel):
    title: str
    url: str
    reward: int = Field(ge=1, le=1_000_000_000)
    channel_username: str | None = None
    require_sub: bool = False


class StarInvoiceBody(BaseModel):
    item_id: str


class SkinBody(BaseModel):
    skin_id: str


class TargetBody(BaseModel):
    player_id: int | None = None
    player: str | None = None

    def target(self):
        if self.player is not None and str(self.player).strip():
            return self.player
        if self.player_id is not None:
            return self.player_id
        raise G.GameError("Укажи ID или @username игрока")


class GrantBody(TargetBody):
    amount: int


class PlayerBody(TargetBody):
    pass


class LevelBody(TargetBody):
    level: int = Field(ge=1, le=G.MAX_LEVEL)


class ImportPlayersBody(BaseModel):
    players: list[dict[str, Any]]


def parse_ref(*vals: str | None) -> int | None:
    for v in vals:
        if not v:
            continue
        s = str(v).strip()
        if s.startswith("ref_"):
            s = s[4:]
        if s.lstrip("-").isdigit():
            return int(s)
    return None


@app.get("/api/health")
def health():
    g = get_game()
    return {"ok": True, "service": "taracoin", "version": VERSION, "db": "postgres" if g.is_pg else "sqlite", "time": time.time()}


@app.get("/api/config")
def config():
    return {
        "bot_username": bot_username(),
        "version": VERSION,
        "levels": [{"level": i + 1, "name": n, "from": t} for i, (t, n) in enumerate(G.LEVELS)],
        "skins": G.SKINS,
        "stars_shop": G.STARS_SHOP,
        "max_level": G.MAX_LEVEL,
        "currency": G.CURRENCY,
        "daily_rewards": G.DAILY_REWARDS,
        "dev_login": allow_dev_login(),
    }


@app.post("/api/init")
def api_init(body: InitBody, a: Auth = Depends(get_auth)):
    ref = parse_ref(a.user.get("start_param"), body.start_param, body.ref)
    return get_game().init(a.user, ref, a.is_admin)


@app.get("/api/state")
def api_state(a: Auth = Depends(get_auth)):
    return get_game().state(a.user, a.is_admin)


@app.post("/api/tap")
def api_tap(body: TapBody, a: Auth = Depends(get_auth)):
    return get_game().tap(a.user, body.count, a.is_admin)


@app.post("/api/upgrade")
def api_upgrade(body: KeyBody, a: Auth = Depends(get_auth)):
    return get_game().upgrade(a.user, body.key, a.is_admin)


@app.get("/api/tasks")
def api_tasks(a: Auth = Depends(get_auth)):
    return get_game().tasks(a.user)


@app.post("/api/tasks/claim")
def api_task_claim(body: TaskBody, a: Auth = Depends(get_auth)):
    return get_game().claim_task(a.user, body.task_id, a.is_admin)


@app.post("/api/sponsor_tasks/claim")
def api_sponsor_task_claim(body: SponsorClaimBody, a: Auth = Depends(get_auth)):
    g = get_game()
    task = g.get_sponsor_task(body.task_id)
    if not task or not task["active"]:
        raise G.GameError("Рекламное задание не найдено или отключено", 404)
    if g.has_claimed_sponsor_task(a.id, body.task_id):
        raise G.GameError("Награда за это задание уже получена")
    if task["require_sub"] and task["channel_username"]:
        check_channel_subscription(task["channel_username"], a.id)
    return g.claim_sponsor_task(a.user, body.task_id, a.is_admin)


@app.get("/api/stars/shop")
def api_stars_shop(a: Auth = Depends(get_auth)):
    return {"items": G.STARS_SHOP}


@app.post("/api/stars/invoice")
def api_stars_invoice(body: StarInvoiceBody, a: Auth = Depends(get_auth)):
    item = G.STARS_SHOP_BY_ID.get(body.item_id)
    if not item:
        raise G.GameError("Товар не найден", 404)
    url, payload = create_stars_invoice_link(item, a.id)
    return {"invoice_url": url, "payload": payload, "item": item}


@app.post("/api/daily/claim")
def api_daily(a: Auth = Depends(get_auth)):
    return get_game().claim_daily(a.user, a.is_admin)


@app.get("/api/skins")
def api_skins(a: Auth = Depends(get_auth)):
    return get_game().skins(a.user)


@app.post("/api/skins/unlock")
def api_skin_unlock(body: SkinBody, a: Auth = Depends(get_auth)):
    return get_game().unlock_skin(a.user, body.skin_id, a.is_admin)


@app.post("/api/skins/equip")
def api_skin_equip(body: SkinBody, a: Auth = Depends(get_auth)):
    return get_game().equip_skin(a.user, body.skin_id, a.is_admin)


@app.get("/api/leaderboard")
def api_leaderboard(a: Auth = Depends(get_auth)):
    return get_game().leaderboard(a.user)


@app.get("/api/referrals")
def api_referrals(a: Auth = Depends(get_auth)):
    return get_game().referrals(a.user, bot_username())


def require_admin(a: Auth = Depends(get_auth)) -> Auth:
    if not a.is_admin:
        raise HTTPException(403, "Только для администратора")
    return a


@app.get("/api/admin/stats")
def api_admin_stats(_: Auth = Depends(require_admin)):
    return get_game().admin_stats()


@app.post("/api/admin/grant")
def api_admin_grant(body: GrantBody, _: Auth = Depends(require_admin)):
    return get_game().admin_grant(body.target(), body.amount)


@app.post("/api/admin/refill")
def api_admin_refill(body: PlayerBody, _: Auth = Depends(require_admin)):
    return get_game().admin_reset_energy(body.target())


@app.post("/api/admin/set_level")
def api_admin_set_level(body: LevelBody, _: Auth = Depends(require_admin)):
    return get_game().admin_set_level(body.target(), body.level)


@app.get("/api/admin/players")
def api_admin_players(
    q: str = "",
    limit: int = 100,
    offset: int = 0,
    sort: str = "newest",
    _: Auth = Depends(require_admin),
):
    return get_game().admin_players(q, limit, offset, sort)


@app.post("/api/admin/import_players")
def api_admin_import_players(body: ImportPlayersBody, _: Auth = Depends(require_admin)):
    return get_game().admin_import_players(body.players)


@app.get("/api/admin/sponsor_tasks")
def api_admin_sponsor_tasks(_: Auth = Depends(require_admin)):
    return {"tasks": get_game().admin_list_sponsor_tasks()}


@app.post("/api/admin/sponsor_tasks")
def api_admin_create_sponsor_task(body: SponsorCreateBody, _: Auth = Depends(require_admin)):
    return get_game().admin_create_sponsor_task(
        title=body.title,
        url=body.url,
        reward=body.reward,
        channel_username=body.channel_username,
        require_sub=body.require_sub,
    )


@app.post("/api/admin/sponsor_tasks/{task_id}/toggle")
def api_admin_toggle_sponsor_task(task_id: int, _: Auth = Depends(require_admin)):
    return get_game().admin_toggle_sponsor_task(task_id)


@app.delete("/api/admin/sponsor_tasks/{task_id}")
def api_admin_delete_sponsor_task(task_id: int, _: Auth = Depends(require_admin)):
    return get_game().admin_delete_sponsor_task(task_id)


@app.post("/tg/webhook")
async def tg_webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    if _tg["bot"] is None:
        raise HTTPException(404, "bot disabled")
    if not hmac.compare_digest(x_telegram_bot_api_secret_token or "", _tg["secret"] or ""):
        raise HTTPException(403, "bad secret")
    from aiogram.types import Update

    update = Update.model_validate(await request.json(), context={"bot": _tg["bot"]})
    await _tg["dp"].feed_update(_tg["bot"], update)
    return {"ok": True}


# ---------------------------------------------------------------- фронтенд
app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
