"""TaraCoin — веб-сервис: API + фронтенд + (опционально) Telegram-бот через webhook."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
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
VERSION = "2.0.0"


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
    return not bot_token()  # по умолчанию: без токена — режим разработки


def admin_ids() -> set[int]:
    out = set()
    for part in env("ADMIN_IDS").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return out


def admin_usernames() -> set[str]:
    """ADMIN_USERNAMES=GEV229,@other — через запятую, без учёта регистра, @ необязателен."""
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


# ---------------------------------------------------------------- Telegram initData
def verify_init_data(init_data: str, token: str, max_age: int = 86400) -> dict:
    """Проверка подписи Telegram WebApp initData (HMAC-SHA256). Возвращает dict user + start_param."""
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
            # без токена подпись проверить нельзя — используем данные как есть (только dev)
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
        # браузерные (dev) игроки получают отрицательный id, чтобы не пересекаться с Telegram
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
    """Для тестов: переключить базу."""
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
        dp.include_router(build_router(url, on_referral=lambda u, r: get_game().register_referral(u, r),
                                       stats=lambda: get_game().admin_stats(), admin_ids=admin_ids(),
                                       admin_usernames=admin_usernames()))
        secret = hashlib.sha256(("wh:" + token).encode()).hexdigest()[:48]
        await bot.set_webhook(f"{url}/tg/webhook", secret_token=secret, drop_pending_updates=False,
                              allowed_updates=["message", "callback_query"])
        await setup_bot(bot, url)
        _tg.update(bot=bot, dp=dp, secret=secret)
        log.info("Webhook бота установлен: %s/tg/webhook", url)
    except Exception as e:  # не роняем веб-сервис из-за бота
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


class SkinBody(BaseModel):
    skin_id: str


class TargetBody(BaseModel):
    player_id: int | None = None       # ID игрока
    player: str | None = None          # ID или @username

    def target(self):
        if self.player is not None and str(self.player).strip():
            return self.player
        if self.player_id is not None:
            return self.player_id
        raise G.GameError("Укажи ID или @username игрока")


class GrantBody(TargetBody):
    amount: int = Field(ge=-10_000_000_000_000, le=10_000_000_000_000)


class PlayerBody(TargetBody):
    pass


class LevelBody(TargetBody):
    level: int = Field(ge=1, le=50)


def parse_ref(*values: str | None) -> int | None:
    for v in values:
        if not v:
            continue
        v = str(v).strip()
        if v.startswith("ref_"):
            v = v[4:]
        if v.lstrip("-").isdigit():
            return int(v)
    return None


@app.get("/api/health")
def health():
    return {"ok": True, "service": "taracoin", "version": VERSION, "time": time.time()}


@app.get("/api/config")
def config():
    return {"bot_username": bot_username(), "version": VERSION, "levels": [{"level": i + 1, "name": n, "from": t} for i, (t, n) in enumerate(G.LEVELS)],
            "skins": G.SKINS, "max_level": G.MAX_LEVEL, "currency": G.CURRENCY, "daily_rewards": G.DAILY_REWARDS, "dev_login": allow_dev_login()}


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
def api_admin_players(q: str = "", limit: int = 50, _: Auth = Depends(require_admin)):
    return get_game().admin_players(q, limit)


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
