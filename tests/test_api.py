"""Автотесты API TARAKAN CHAKAM:  python -m pytest -q"""
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from app import game as G
from app import main as M


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(G, "now", c)
    return c


@pytest.fixture
def client(tmp_path, monkeypatch, clock):
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    monkeypatch.delenv("ALLOW_DEV_LOGIN", raising=False)
    monkeypatch.setenv("ADMIN_IDS", "-999")
    monkeypatch.setenv("BOT_USERNAME", "Tarakan1231_bot")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    M.reset_game(str(tmp_path / "test.db"))
    with TestClient(M.app) as c:
        yield c


def H(uid, name="Тест"):
    return {"X-Dev-User-Id": str(uid), "X-Dev-User-Name": "Tester"}


def init(client, uid, **body):
    r = client.post("/api/init", json=body, headers=H(uid))
    assert r.status_code == 200, r.text
    return r.json()


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_frontend_and_assets(client):
    r = client.get("/")
    assert r.status_code == 200 and "TARAKAN" in r.text
    for name in ["main", "baby", "gangster", "cyber", "king"]:
        a = client.get(f"/assets/{name}-roach.jpg")
        assert a.status_code == 200 and a.headers["content-type"] == "image/jpeg"
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200


def test_init_new_player(client):
    st = init(client, 1)
    p = st["player"]
    assert st["is_new"] is True
    assert p["id"] == -1 and p["balance"] == 0 and p["energy"] == 500 and p["max_energy"] == 500
    assert p["level"] == 1 and p["tap_power"] == 1
    assert init(client, 1)["is_new"] is False


def test_first_tap_counts_and_subsequent(client):
    init(client, 2)
    r = client.post("/api/tap", json={"count": 1}, headers=H(2)).json()
    assert r["accepted"] == 1 and r["player"]["balance"] == 1 and r["player"]["taps"] == 1
    r = client.post("/api/tap", json={"count": 10}, headers=H(2)).json()
    assert r["accepted"] == 10 and r["player"]["balance"] == 11 and r["player"]["energy"] == 489


def test_energy_depletion_and_regen(client, clock):
    init(client, 3)
    total = 0
    for _ in range(10):  # 10 пачек по 50 = 500 тапов, с паузами, чтобы не упереться в лимит скорости
        clock.t += 3
        total += client.post("/api/tap", json={"count": 50}, headers=H(3)).json()["accepted"]
    st = client.get("/api/state", headers=H(3)).json()["player"]
    assert total >= 500 - 1
    clock.t += 0  # энергия почти на нуле (с учётом регенерации во время пауз)
    r = client.post("/api/tap", json={"count": 200}, headers=H(3)).json()
    assert r["accepted"] <= 30  # больше энергии нет
    e0 = r["player"]["energy"]
    clock.t += 10
    st = client.get("/api/state", headers=H(3)).json()["player"]
    assert st["energy"] == pytest.approx(min(500, e0 + 10), abs=0.01)
    clock.t += 10_000
    assert client.get("/api/state", headers=H(3)).json()["player"]["energy"] == 500


def test_tap_rate_limit(client):
    init(client, 4)
    r = client.post("/api/tap", json={"count": 1000}, headers=H(4)).json()
    assert r["accepted"] <= G.TAP_BUCKET
    r2 = client.post("/api/tap", json={"count": 100}, headers=H(4)).json()
    assert r2["accepted"] == 0  # без паузы лимит исчерпан


def test_upgrades(client, clock):
    init(client, 5)
    r = client.post("/api/upgrade", json={"key": "tap"}, headers=H(5))
    assert r.status_code == 400 and "Недостаточно" in r.json()["detail"]
    client.post("/api/admin/grant", json={"player_id": -5, "amount": 100000}, headers=H(999))
    st = client.post("/api/upgrade", json={"key": "tap"}, headers=H(5)).json()
    assert st["player"]["tap_power"] == 2 and st["player"]["balance"] == 100000 - 200
    tap = client.post("/api/tap", json={"count": 5}, headers=H(5)).json()
    assert tap["earned"] == 10
    st = client.post("/api/upgrade", json={"key": "energy"}, headers=H(5)).json()
    assert st["player"]["max_energy"] == 750
    st = client.post("/api/upgrade", json={"key": "regen"}, headers=H(5)).json()
    assert st["player"]["regen"] == 2
    st = client.post("/api/upgrade", json={"key": "auto"}, headers=H(5)).json()
    assert st["player"]["passive_per_hour"] == 150
    bal = st["player"]["balance"]
    clock.t += 3600
    st = client.post("/api/init", json={}, headers=H(5)).json()
    assert st["offline_earned"] == 150 and st["player"]["balance"] == bal + 150
    clock.t += 10 * 3600  # офлайн-доход ограничен 3 часами
    st = client.post("/api/init", json={}, headers=H(5)).json()
    assert st["offline_earned"] == 450
    assert client.post("/api/upgrade", json={"key": "nope"}, headers=H(5)).status_code == 400


def test_tasks_and_daily(client, clock):
    init(client, 6)
    d = client.get("/api/tasks", headers=H(6)).json()
    t100 = next(t for t in d["tasks"] if t["id"] == "tap_100")
    assert t100["claimable"] is False and d["daily"]["available"] is True
    assert client.post("/api/tasks/claim", json={"task_id": "tap_100"}, headers=H(6)).status_code == 400
    client.post("/api/tap", json={"count": 100}, headers=H(6))
    r = client.post("/api/tasks/claim", json={"task_id": "tap_100"}, headers=H(6))
    assert r.status_code == 200 and r.json()["reward"] == 500 and r.json()["player"]["balance"] == 600
    assert client.post("/api/tasks/claim", json={"task_id": "tap_100"}, headers=H(6)).status_code == 400
    assert client.post("/api/tasks/claim", json={"task_id": "xxx"}, headers=H(6)).status_code == 404
    r = client.post("/api/daily/claim", json={}, headers=H(6)).json()
    assert r["reward"] == 500 and r["player"]["daily_streak"] == 1
    assert client.post("/api/daily/claim", json={}, headers=H(6)).status_code == 400
    clock.t += 86400
    r = client.post("/api/daily/claim", json={}, headers=H(6)).json()
    assert r["reward"] == 1000 and r["player"]["daily_streak"] == 2
    clock.t += 3 * 86400  # пропуск — серия сбрасывается
    r = client.post("/api/daily/claim", json={}, headers=H(6)).json()
    assert r["reward"] == 500 and r["player"]["daily_streak"] == 1


def test_collection_unlock_and_equip(client):
    init(client, 7)
    sk = client.get("/api/skins", headers=H(7)).json()
    assert len(sk["skins"]) == 5 and sk["active"] == "main"
    assert client.post("/api/skins/equip", json={"skin_id": "baby"}, headers=H(7)).status_code == 400
    r = client.post("/api/skins/unlock", json={"skin_id": "baby"}, headers=H(7))
    assert r.status_code == 400  # нужен уровень 2
    client.post("/api/admin/grant", json={"player_id": -7, "amount": 10000}, headers=H(999))
    st = client.post("/api/skins/unlock", json={"skin_id": "baby"}, headers=H(7)).json()
    assert st["player"]["active_skin"] == "baby" and st["player"]["mult"] == 1.1 and st["player"]["balance"] == 5000
    assert client.post("/api/skins/unlock", json={"skin_id": "baby"}, headers=H(7)).status_code == 400
    st = client.post("/api/skins/equip", json={"skin_id": "main"}, headers=H(7)).json()
    assert st["player"]["active_skin"] == "main"
    tasks = client.get("/api/tasks", headers=H(7)).json()["tasks"]
    assert next(t for t in tasks if t["id"] == "skin_2")["claimable"] is True
    assert client.post("/api/skins/unlock", json={"skin_id": "king"}, headers=H(7)).status_code == 400


def test_leaderboard(client):
    for uid, taps in [(11, 5), (12, 50), (13, 20)]:
        init(client, uid)
        client.post("/api/tap", json={"count": taps}, headers=H(uid))
    lb = client.get("/api/leaderboard", headers=H(13)).json()
    assert [p["id"] for p in lb["top"][:3]] == [-12, -13, -11]
    assert lb["me"]["rank"] == 2 and lb["players"] == 3


def test_referrals(client):
    init(client, 20)
    st = init(client, 21, start_param="ref_-20")
    assert st["referred_by"] == -20 and st["player"]["balance"] == G.REF_BONUS_FRIEND
    st = init(client, 22, ref="-20")
    assert st["referred_by"] == -20
    st = init(client, 23, start_param="ref_-23")  # сам себя пригласить нельзя
    assert st["referred_by"] is None and st["player"]["balance"] == 0
    st = init(client, 21, start_param="ref_-22")  # уже существующий игрок — без бонуса
    assert st["is_new"] is False
    ref = client.get("/api/referrals", headers=H(20)).json()
    assert ref["count"] == 2 and ref["link"] == "https://t.me/Tarakan1231_bot?start=ref_-20"
    p = client.get("/api/state", headers=H(20)).json()["player"]
    assert p["balance"] == 2 * G.REF_BONUS_INVITER and p["refs"] == 2
    assert next(t for t in client.get("/api/tasks", headers=H(20)).json()["tasks"] if t["id"] == "invite_1")["claimable"]


def test_bot_referral_hook(client):
    g = M.get_game()
    init(client, 30)
    assert g.register_referral({"id": 555, "first_name": "Bot"}, -30) is True
    assert g.register_referral({"id": 555, "first_name": "Bot"}, -30) is False


def test_admin(client):
    init(client, 40)
    assert client.get("/api/admin/stats", headers=H(40)).status_code == 403
    s = client.get("/api/admin/stats", headers=H(999)).json()
    assert s["players"] >= 1
    assert client.post("/api/admin/grant", json={"player_id": 12345, "amount": 5}, headers=H(999)).status_code == 404


def _signed_init_data(token, user, start_param=None, auth_date=None):
    data = {"auth_date": str(auth_date or int(time.time())), "query_id": "AAA", "user": json.dumps(user, separators=(",", ":"))}
    if start_param:
        data["start_param"] = start_param
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


def test_telegram_init_data_auth(client, monkeypatch):
    fake = "123456:TEST-not-a-real-token"
    monkeypatch.setenv("BOT_TOKEN", fake)
    # dev-вход выключается, когда задан BOT_TOKEN
    assert client.get("/api/state", headers=H(1)).status_code == 401
    init_data = _signed_init_data(fake, {"id": 777, "first_name": "Гев", "username": "gev"})
    r = client.post("/api/init", json={}, headers={"X-Telegram-Init-Data": init_data})
    assert r.status_code == 200 and r.json()["player"]["id"] == 777 and r.json()["player"]["name"] == "Гев"
    bad = init_data.replace("first_name%22%3A%22", "first_name%22%3A%22X")
    assert client.post("/api/init", json={}, headers={"X-Telegram-Init-Data": bad}).status_code == 401
    old = _signed_init_data(fake, {"id": 778}, auth_date=int(time.time()) - 200000)
    assert client.get("/api/state", headers={"X-Telegram-Init-Data": old}).status_code == 401
    ref = _signed_init_data(fake, {"id": 779, "first_name": "Друг"}, start_param="ref_777")
    assert client.post("/api/init", json={}, headers={"X-Telegram-Init-Data": ref}).json()["referred_by"] == 777


def test_bot_handlers_build():
    from bot.handlers import build_router, game_keyboard, parse_ref
    assert parse_ref("ref_123") == 123 and parse_ref("xx") is None
    kb = game_keyboard("https://x.example", 5)
    assert kb.inline_keyboard[0][0].web_app.url == "https://x.example/?ref=5"
    assert build_router("https://x.example") is not None


def test_index_html_is_well_formed(client):
    """Регрессия: в index.html было экранирование <\\/script> (как внутри JS-строки),
    из-за чего тег <script> не закрывался, весь <body> становился текстом скрипта
    и Mini App показывал пустой экран."""
    import re
    r = client.get("/")
    assert r.status_code == 200
    html = r.text
    assert "<\\/" not in html
    assert html.count("<script") == html.count("<" + "/script>")
    srcs = re.findall(r'(?:src|href)="(/[^"]+)"', html)
    assert "/static/app.js?v=2" in srcs and any(s.startswith("/static/style.css") for s in srcs)
    for s in set(srcs):
        assert client.get(s).status_code == 200, s
    assert 'id="splash"' in html and 'id="app"' in html
    assert client.head("/").status_code == 200
