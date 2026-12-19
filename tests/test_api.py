"""Автотесты API TaraCoin:  python -m pytest -q"""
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
    assert r.status_code == 200 and "TaraCoin" in r.text and "TARAKAN" not in r.text
    for lvl in [1, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50]:
        a = client.get(f"/assets/roach-lvl{lvl}.png")
        assert a.status_code == 200 and a.headers["content-type"] == "image/png", lvl
        assert a.content[:8] == b"\x89PNG\r\n\x1a\n"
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
    assert tap["earned"] == int(5 * 2 * tap["player"]["mult"]) and tap["player"]["mult"] > 1  # ур. 11 -> эволюция x1.4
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


def test_collection_evolution_unlock_and_equip(client):
    init(client, 7)
    sk = client.get("/api/skins", headers=H(7)).json()
    assert len(sk["skins"]) == 11 and sk["active"] == "lvl1"
    assert [s["min_level"] for s in sk["skins"]] == [1, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50]
    assert [s["owned"] for s in sk["skins"]] == [True] + [False] * 10
    assert all(s["image"].startswith(f"/assets/roach-{s['id']}.png") for s in sk["skins"])
    assert client.post("/api/skins/equip", json={"skin_id": "lvl5"}, headers=H(7)).status_code == 400
    assert client.post("/api/skins/unlock", json={"skin_id": "lvl5"}, headers=H(7)).status_code == 400
    # набираем до 5 уровня -> автоматическая эволюция + надевается сама
    client.post("/api/admin/grant", json={"player_id": -7, "amount": G.LEVELS[4][0]}, headers=H(999))
    st = client.get("/api/state", headers=H(7)).json()["player"]
    assert st["level"] == 5 and st["active_skin"] == "lvl5" and st["mult"] == 1.2
    assert [e["id"] for e in st["evolved"]] == ["lvl5"] and st["next_stage_level"] == 10
    assert client.get("/api/state", headers=H(7)).json()["player"]["evolved"] == []  # празднуем один раз
    # можно вернуть старый облик, множитель остаётся от эволюции
    st = client.post("/api/skins/equip", json={"skin_id": "lvl1"}, headers=H(7)).json()["player"]
    assert st["active_skin"] == "lvl1" and st["mult"] == 1.2
    tasks = client.get("/api/tasks", headers=H(7)).json()["tasks"]
    assert next(t for t in tasks if t["id"] == "skin_2")["claimable"] is True
    assert client.post("/api/skins/equip", json={"skin_id": "lvl50"}, headers=H(7)).status_code == 400
    assert client.post("/api/skins/equip", json={"skin_id": "nope"}, headers=H(7)).status_code == 404


def test_50_levels_steep_curve():
    assert len(G.LEVELS) == 50 and G.MAX_LEVEL == 50
    thr = [t for t, _ in G.LEVELS]
    assert thr[0] == 0 and thr[4] <= 10_000  # ур. 1–5 доступны быстро
    assert all(b > a * 1.1 for a, b in zip(thr[1:], thr[2:]))  # каждый уровень заметно дороже
    assert thr[19] / thr[4] >= 100  # 5 -> 20: минимум в 100 раз дороже
    assert thr[24] >= 5_000_000 and thr[49] >= 500_000_000  # эндгейм
    assert len({n for _, n in G.LEVELS}) == 50
    assert G.level_info(thr[49])["level"] == 50 and G.level_info(thr[49])["next_at"] is None
    assert G.level_info(thr[9] - 1)["level"] == 9 and G.level_info(thr[9])["level"] == 10


@pytest.mark.parametrize("level", [5, 10, 15, 20, 25, 30, 35, 40, 45, 50])
def test_evolution_unlocks_every_5_levels(client, level):
    uid = 100 + level
    init(client, uid)
    client.post("/api/admin/grant", json={"player_id": -uid, "amount": G.LEVELS[level - 1][0]}, headers=H(999))
    p = client.get("/api/state", headers=H(uid)).json()["player"]
    assert p["level"] == level and p["active_skin"] == f"lvl{level}"
    assert p["skin_image"].startswith(f"/assets/roach-lvl{level}.png")
    assert p["evolved"][-1]["id"] == f"lvl{level}"
    owned = [s["id"] for s in client.get("/api/skins", headers=H(uid)).json()["skins"] if s["owned"]]
    assert owned == [s["id"] for s in G.SKINS if s["min_level"] <= level]
    mults = [s["mult"] for s in G.SKINS]
    assert mults == sorted(mults) and len(set(mults)) == 11
    # уровнем ниже следующая стадия ещё закрыта
    if level < 50:
        assert p["next_stage_level"] == level + 5


def test_legacy_skin_migrates(client):
    init(client, 60)
    g = M.get_game()
    g.conn.execute("UPDATE players SET active_skin='king' WHERE id=-60")
    g.conn.execute("DELETE FROM skins WHERE player_id=-60")
    g.conn.commit()
    p = client.get("/api/state", headers=H(60)).json()["player"]
    assert p["active_skin"] == "lvl1" and p["skin_image"].startswith("/assets/roach-lvl1.png")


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
    for path, body in [("/api/admin/grant", {"player_id": -40, "amount": 5}), ("/api/admin/refill", {"player_id": -40}),
                       ("/api/admin/set_level", {"player_id": -40, "level": 5})]:
        assert client.post(path, json=body, headers=H(40)).status_code == 403
    assert client.get("/api/admin/players", headers=H(40)).status_code == 403
    assert init(client, 40)["player"]["is_admin"] is False
    assert init(client, 999)["player"]["is_admin"] is True


def test_admin_usernames(client, monkeypatch):
    fake = "123456:TEST-not-a-real-token"
    monkeypatch.setenv("BOT_TOKEN", fake)
    monkeypatch.setenv("ADMIN_IDS", "")
    monkeypatch.setenv("ADMIN_USERNAMES", " @GEV229 , other_admin")
    assert M.admin_usernames() == {"gev229", "other_admin"}
    assert M.is_admin_user(1, "gev229") and M.is_admin_user(1, "@Gev229") and not M.is_admin_user(1, None)
    adm = {"X-Telegram-Init-Data": _signed_init_data(fake, {"id": 5001, "first_name": "Gev", "username": "GEV229"})}
    usr = {"X-Telegram-Init-Data": _signed_init_data(fake, {"id": 5002, "first_name": "Vasya", "username": "vasya"})}
    noname = {"X-Telegram-Init-Data": _signed_init_data(fake, {"id": 5003, "first_name": "NoName"})}
    r = client.post("/api/init", json={}, headers=adm)
    assert r.status_code == 200 and r.json()["player"]["is_admin"] is True
    assert client.post("/api/init", json={}, headers=usr).json()["player"]["is_admin"] is False
    assert client.post("/api/init", json={}, headers=noname).json()["player"]["is_admin"] is False
    for h in (usr, noname):
        assert client.get("/api/admin/stats", headers=h).status_code == 403
        assert client.post("/api/admin/grant", json={"player": "vasya", "amount": 1}, headers=h).status_code == 403
    s = client.get("/api/admin/stats", headers=adm)
    assert s.status_code == 200 and s.json()["players"] == 3
    # начисление по @username и по ID
    r = client.post("/api/admin/grant", json={"player": "@Vasya", "amount": 777}, headers=adm)
    assert r.status_code == 200 and r.json()["id"] == 5002 and r.json()["balance"] == 777
    r = client.post("/api/admin/grant", json={"player": "5002", "amount": 23}, headers=adm)
    assert r.json()["balance"] == 800
    assert client.post("/api/admin/grant", json={"player": "@nobody", "amount": 1}, headers=adm).status_code == 404
    assert client.post("/api/admin/grant", json={"amount": 1}, headers=adm).status_code == 400
    # уровень и энергия
    r = client.post("/api/admin/set_level", json={"player": "vasya", "level": 25}, headers=adm)
    assert r.status_code == 200 and r.json()["level"] == 25 and r.json()["active_skin"] == "lvl25"
    p = client.get("/api/state", headers=usr).json()["player"]
    assert p["level"] == 25 and p["mult"] == 2.2 and p["evolved"] == []
    r = client.post("/api/admin/set_level", json={"player": "vasya", "level": 7}, headers=adm)
    assert r.json()["level"] == 7 and r.json()["active_skin"] == "lvl5"
    assert client.post("/api/admin/set_level", json={"player": "vasya", "level": 51}, headers=adm).status_code == 422
    client.post("/api/tap", json={"count": 50}, headers=usr)
    r = client.post("/api/admin/refill", json={"player": "@vasya"}, headers=adm)
    assert r.status_code == 200 and r.json()["energy"] == r.json()["max_energy"]
    # список игроков и поиск
    pl = client.get("/api/admin/players", headers=adm).json()
    assert pl["total"] == 3 and {p["id"] for p in pl["players"]} == {5001, 5002, 5003}
    assert [p["id"] for p in client.get("/api/admin/players?q=vas", headers=adm).json()["players"]] == [5002]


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
    assert "TaraCoin" in kb.inline_keyboard[0][0].text
    from bot.handlers import WELCOME
    assert "TaraCoin" in WELCOME and "TARAKAN" not in WELCOME
    assert build_router("https://x.example", admin_ids={1}, admin_usernames={"@GEV229"}) is not None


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
    assert "/static/app.js?v=5" in srcs and "/static/style.css?v=5" in srcs
    assert "<title>TaraCoin" in html and "roach-lvl1.png?v=4" in html
    for s in set(srcs):
        assert client.get(s).status_code == 200, s
    assert 'id="splash"' in html and 'id="app"' in html
    assert client.head("/").status_code == 200


def test_postgres_url_and_sql_helpers(monkeypatch):
    assert G.is_postgres_url("postgres://u:p@host/db") is True
    assert G.is_postgres_url("postgresql://u:p@host/db") is True
    assert G.is_postgres_url("sqlite:///./data/tarakan.db") is False
    assert G.normalize_postgres_url("postgres://u:p@host/db") == "postgresql://u:p@host/db"
    assert G.translate_sql("SELECT * FROM players WHERE id=? AND username=?", True) == "SELECT * FROM players WHERE id=%s AND username=%s"
    assert G.translate_sql("SELECT * FROM players WHERE id=?", False) == "SELECT * FROM players WHERE id=?"
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@dpg-x/taracoin_db")
    assert G.db_path_from_env() == "postgresql://user:pass@dpg-x/taracoin_db"


def test_admin_import_players_idempotent(client):
    sample = [
        {
            "id": 6623395566,
            "name": "Gev",
            "username": "GEV229",
            "balance": 9994106450948,
            "total_earned": 10000905867102,
            "level": 50,
            "energy": 7500.0,
            "max_energy": 8000,
            "taps": 454,
            "active_skin": "lvl50",
            "last_seen": 1797539532.77,
            "created_at": 1797537347.90,
        },
        {
            "id": 1365601507,
            "name": "Grish",
            "username": "Grish20088",
            "balance": 179,
            "total_earned": 2011,
            "level": 2,
            "energy": 2.19,
            "max_energy": 750,
            "taps": 345,
            "active_skin": "lvl1",
            "last_seen": 1797539485.78,
            "created_at": 1797539321.80,
        },
    ]
    # Non-admin blocked
    assert client.post("/api/admin/import_players", json={"players": sample}, headers=H(1)).status_code == 403

    r1 = client.post("/api/admin/import_players", json={"players": sample}, headers=H(999))
    assert r1.status_code == 200
    assert r1.json()["imported"] == 2 and r1.json()["total"] == 2

    # Re-importing identical backup is idempotent (skipped, no duplicates)
    r2 = client.post("/api/admin/import_players", json={"players": sample}, headers=H(999))
    assert r2.status_code == 200
    assert r2.json()["imported"] == 0 and r2.json()["skipped"] == 2 and r2.json()["total"] == 2

    # Verify fields intact
    pls = client.get("/api/admin/players?limit=100", headers=H(999)).json()["players"]
    by_id = {p["id"]: p for p in pls}
    assert by_id[6623395566]["balance"] == 9994106450948
    assert by_id[6623395566]["level"] == 50
    assert by_id[6623395566]["max_energy"] == 8000
    assert by_id[1365601507]["taps"] == 345
    assert by_id[1365601507]["max_energy"] == 750


def test_sponsor_tasks_crud_and_sub_check(client, monkeypatch):
    init(client, 42)
    # Create sponsor task without sub check
    r = client.post(
        "/api/admin/sponsor_tasks",
        json={"title": "Зайди к партнёру", "url": "https://t.me/partner_chan", "reward": 15000, "require_sub": False},
        headers=H(999),
    )
    assert r.status_code == 200
    tid1 = r.json()["id"]

    # Create sponsor task WITH sub check
    r2 = client.post(
        "/api/admin/sponsor_tasks",
        json={"title": "Подпишись на канал", "url": "https://t.me/taracoin_news", "channel_username": "taracoin_news", "reward": 50000, "require_sub": True},
        headers=H(999),
    )
    assert r2.status_code == 200
    tid2 = r2.json()["id"]
    assert r2.json()["channel_username"] == "@taracoin_news"

    # Visible in player tasks
    tasks_resp = client.get("/api/tasks", headers=H(42)).json()
    assert len(tasks_resp["sponsor_tasks"]) == 2

    # Claim non-sub task
    c1 = client.post("/api/sponsor_tasks/claim", json={"task_id": tid1}, headers=H(42))
    assert c1.status_code == 200 and c1.json()["reward"] == 15000
    # Double claim rejected
    assert client.post("/api/sponsor_tasks/claim", json={"task_id": tid1}, headers=H(42)).status_code == 400

    # Mock getChatMember: not subscribed
    monkeypatch.setattr(M, "tg_api_call", lambda method, payload: {"ok": True, "result": {"status": "left"}})
    c2_fail = client.post("/api/sponsor_tasks/claim", json={"task_id": tid2}, headers=H(42))
    assert c2_fail.status_code == 400 and "Подписка" in c2_fail.json()["detail"]

    # Mock getChatMember: bot not admin error
    monkeypatch.setattr(M, "tg_api_call", lambda method, payload: {"ok": False, "description": "Bad Request: chat not found"})
    c2_err = client.post("/api/sponsor_tasks/claim", json={"task_id": tid2}, headers=H(42))
    assert c2_err.status_code == 400 and "администраторы" in c2_err.json()["detail"]

    # Mock getChatMember: member -> succeeds!
    monkeypatch.setattr(M, "tg_api_call", lambda method, payload: {"ok": True, "result": {"status": "member"}})
    c2_ok = client.post("/api/sponsor_tasks/claim", json={"task_id": tid2}, headers=H(42))
    assert c2_ok.status_code == 200 and c2_ok.json()["reward"] == 50000

    # Toggle & Delete
    tog = client.post(f"/api/admin/sponsor_tasks/{tid1}/toggle", headers=H(999))
    assert tog.status_code == 200 and tog.json()["active"] is False
    dele = client.delete(f"/api/admin/sponsor_tasks/{tid1}", headers=H(999))
    assert dele.status_code == 200


def test_stars_shop_invoice_fulfillment_and_tap_boost(client, clock, monkeypatch):
    init(client, 77)
    shop = client.get("/api/stars/shop", headers=H(77)).json()
    assert len(shop["items"]) == 4

    # Mock createInvoiceLink
    monkeypatch.setattr(M, "tg_api_call", lambda method, payload: {"ok": True, "result": "https://t.me/$invoice_test"})
    inv = client.post("/api/stars/invoice", json={"item_id": "boost_x2_30m"}, headers=H(77))
    assert inv.status_code == 200 and inv.json()["invoice_url"] == "https://t.me/$invoice_test"

    # Drain energy first, then fulfill energy_full
    client.post("/api/tap", json={"count": 100}, headers=H(77))
    g = M.get_game()
    user_dict = {"id": -77, "first_name": "Tester", "username": None}
    res_e = g.fulfill_star_purchase(user_dict, "energy_full", 10, "star:energy_full:-77:1", "chg_1")
    assert res_e["already_fulfilled"] is False
    assert res_e["state"]["player"]["energy"] == 500

    # Duplicate charge_id is idempotent
    res_dup = g.fulfill_star_purchase(user_dict, "energy_full", 10, "star:energy_full:-77:1", "chg_1")
    assert res_dup["already_fulfilled"] is True

    # Fulfill boost_x2_30m -> taps earn 2x
    res_b = g.fulfill_star_purchase(user_dict, "boost_x2_30m", 25, "star:boost_x2_30m:-77:2", "chg_2")
    assert res_b["state"]["player"]["boost_mult"] == 2.0
    assert res_b["state"]["player"]["boost_remaining"] == 1800
    clock.t += 10
    t_boosted = client.post("/api/tap", json={"count": 10}, headers=H(77)).json()
    assert t_boosted["accepted"] == 10 and t_boosted["earned"] == 20  # 10 * 1 * 1.0 * 2.0

    # After 31 minutes, boost expires
    clock.t += 1900
    t_after = client.post("/api/tap", json={"count": 10}, headers=H(77)).json()
    assert t_after["player"]["boost_mult"] == 1.0 and t_after["earned"] == 10

    # Fulfill pack_250k and mega_x3_2h
    res_p = g.fulfill_star_purchase(user_dict, "pack_250k", 50, "star:pack_250k:-77:3", "chg_3")
    bal_after_p = res_p["state"]["player"]["balance"]
    assert bal_after_p >= 250_000
    res_m = g.fulfill_star_purchase(user_dict, "mega_x3_2h", 150, "star:mega_x3_2h:-77:4", "chg_4")
    assert res_m["state"]["player"]["balance"] == bal_after_p + 1_000_000
    assert res_m["state"]["player"]["boost_mult"] == 3.0

    # Admin stats reflect Stars earned
    st = client.get("/api/admin/stats", headers=H(999)).json()
    assert st["stars_earned"] == 10 + 25 + 50 + 150
    assert st["star_purchases"] == 4


def test_admin_players_sort_pagination_and_search(client, clock, monkeypatch):
    fake = "123456:TEST-not-a-real-token"
    monkeypatch.setenv("BOT_TOKEN", fake)
    monkeypatch.setenv("ADMIN_USERNAMES", "GEV229")
    adm = {"X-Telegram-Init-Data": _signed_init_data(fake, {"id": 7000, "first_name": "Gev", "username": "GEV229"})}
    assert client.post("/api/init", json={}, headers=adm).status_code == 200
    users = [
        {"id": 7001, "first_name": "Арам", "username": "aram_tc"},
        {"id": 7002, "first_name": "Белла"},
        {"id": 7003, "first_name": "Ваге", "username": "Vage_Top"},
        {"id": 7004, "first_name": "Дина", "username": "dina"},
    ]
    hs = []
    for u in users:
        h = {"X-Telegram-Init-Data": _signed_init_data(fake, u)}
        hs.append(h)
        assert client.post("/api/init", json={}, headers=h).status_code == 200
        clock.t += 60
    # активность: 7002 тапает последним, 7003 зарабатывает больше всех
    client.post("/api/admin/grant", json={"player": "7003", "amount": 50_000}, headers=adm)
    client.post("/api/admin/grant", json={"player": "7001", "amount": 5_000}, headers=adm)
    clock.t += 60
    client.post("/api/tap", json={"count": 3}, headers=hs[1])

    assert client.get("/api/admin/players", headers=hs[0]).status_code == 403

    d = client.get("/api/admin/players?sort=newest", headers=adm).json()
    assert d["sort"] == "newest" and d["total"] == 5 and d["total_players"] == 5
    assert d["offset"] == 0 and d["limit"] == 100 and d["has_more"] is False
    assert [p["id"] for p in d["players"]] == [7004, 7003, 7002, 7001, 7000]
    assert d["with_username"] == 4
    p1 = next(p for p in d["players"] if p["id"] == 7001)
    assert p1["username"] == "aram_tc" and p1["first_name"] == "Арам"
    assert p1["created_at"] and p1["last_seen"] and "level" in p1 and "referrals" in p1
    assert next(p for p in d["players"] if p["id"] == 7002)["username"] is None

    # по умолчанию — новые сверху
    assert [p["id"] for p in client.get("/api/admin/players", headers=adm).json()["players"]][0] == 7004

    act = [p["id"] for p in client.get("/api/admin/players?sort=active", headers=adm).json()["players"]]
    assert act[0] == 7002
    top = [p["id"] for p in client.get("/api/admin/players?sort=top", headers=adm).json()["players"]]
    assert top[:2] == [7003, 7001]
    # неизвестная сортировка -> newest
    assert client.get("/api/admin/players?sort=zzz", headers=adm).json()["sort"] == "newest"

    # пагинация
    pg1 = client.get("/api/admin/players?sort=newest&limit=2&offset=0", headers=adm).json()
    assert [p["id"] for p in pg1["players"]] == [7004, 7003] and pg1["has_more"] is True and pg1["limit"] == 2
    pg2 = client.get("/api/admin/players?sort=newest&limit=2&offset=2", headers=adm).json()
    assert [p["id"] for p in pg2["players"]] == [7002, 7001] and pg2["has_more"] is True and pg2["offset"] == 2
    pg3 = client.get("/api/admin/players?sort=newest&limit=2&offset=4", headers=adm).json()
    assert [p["id"] for p in pg3["players"]] == [7000] and pg3["has_more"] is False
    big = client.get("/api/admin/players?limit=5000&offset=-3", headers=adm).json()
    assert big["limit"] == 1000 and big["offset"] == 0

    # поиск по @username (с @ и без, без учёта регистра), имени и ID
    for q in ("vage", "@vage", "@VAGE_TOP", "vage_top"):
        assert [p["id"] for p in client.get("/api/admin/players", params={"q": q}, headers=adm).json()["players"]] == [7003], q
    assert [p["id"] for p in client.get("/api/admin/players", params={"q": "Белла"}, headers=adm).json()["players"]] == [7002]
    assert [p["id"] for p in client.get("/api/admin/players", params={"q": "7004"}, headers=adm).json()["players"]] == [7004]
    sq = client.get("/api/admin/players", params={"q": "va"}, headers=adm).json()
    assert sq["total"] == 1 and {p["id"] for p in sq["players"]} == {7003}
    sqp = client.get("/api/admin/players", params={"q": "@VA", "limit": 1}, headers=adm).json()
    assert sqp["total"] == 1 and len(sqp["players"]) == 1 and sqp["has_more"] is False


def test_profile_username_refresh(client, monkeypatch):
    fake = "123456:TEST-not-a-real-token"
    monkeypatch.setenv("BOT_TOKEN", fake)
    monkeypatch.setenv("ADMIN_USERNAMES", "GEV229")
    adm = {"X-Telegram-Init-Data": _signed_init_data(fake, {"id": 8000, "first_name": "Gev", "username": "GEV229"})}
    h1 = {"X-Telegram-Init-Data": _signed_init_data(fake, {"id": 8001, "first_name": "Без"})}
    client.post("/api/init", json={}, headers=adm)
    client.post("/api/init", json={}, headers=h1)
    assert client.get("/api/admin/players?q=8001", headers=adm).json()["players"][0]["username"] is None
    # позже у игрока появился @username и новое имя
    h2 = {"X-Telegram-Init-Data": _signed_init_data(fake, {"id": 8001, "first_name": "Новое", "username": "fresh_name"})}
    assert client.get("/api/state", headers=h2).status_code == 200
    row = client.get("/api/admin/players?q=@fresh_name", headers=adm).json()["players"][0]
    assert row["id"] == 8001 and row["username"] == "fresh_name" and row["first_name"] == "Новое"
