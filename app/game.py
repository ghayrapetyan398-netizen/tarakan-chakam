"""TaraCoin — игровая логика и база данных (SQLite)."""
from __future__ import annotations

import math
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone


def now() -> float:
    """Текущее время (в тестах подменяется)."""
    return time.time()


# ---------------------------------------------------------------- баланс игры
BASE_MAX_ENERGY = 500
ENERGY_PER_LEVEL = 250
MAX_TAPS_PER_SEC = 20      # анти-чит: не больше 20 тапов в секунду
TAP_BUCKET = 300           # запас тапов (≈15 сек) для пакетной отправки
OFFLINE_CAP_HOURS = 3      # пассивный доход копится максимум 3 часа
REF_BONUS_FRIEND = 2500
REF_BONUS_INVITER = 5000
DAILY_REWARDS = [500, 1000, 2000, 3500, 5000, 7500, 10000]

UPGRADES = {
    "tap": {"name": "Сила тапа", "desc": "+1 TARA за каждый тап", "emoji": "👊", "base": 200, "growth": 1.6, "max": 30},
    "energy": {"name": "Запас энергии", "desc": "+250 к максимальной энергии", "emoji": "🔋", "base": 300, "growth": 1.55, "max": 30},
    "regen": {"name": "Быстрое восстановление", "desc": "+1 энергии в секунду", "emoji": "⚡", "base": 500, "growth": 1.7, "max": 20},
    "auto": {"name": "Авто-тапер", "desc": "Пассивный доход, даже когда тебя нет", "emoji": "🤖", "base": 1000, "growth": 1.65, "max": 30},
}

CURRENCY = "TARA"


def _nice(x: float) -> int:
    """Округление порога до 2 значащих цифр (1 234 567 -> 1 200 000)."""
    if x < 100:
        return int(round(x))
    mag = 10 ** (len(str(int(x))) - 2)
    return int(round(x / mag) * mag)


def _level_thresholds() -> list[int]:
    """50 уровней с крутой экспоненциальной кривой.

    1–5   — быстрый старт (первая эволюция за пару сессий),
    5–20  — каждый уровень в ~1.45 раза дороже,
    20–35 — ×1.25 за уровень (серьёзная прокачка),
    35–50 — ×1.18 за уровень (эндгейм: 50-й уровень ≈ 1 млрд TARA).
    """
    out = [0, 1_000, 2_500, 5_000, 10_000]
    for n in range(6, 51):
        factor = 1.45 if n <= 20 else 1.25 if n <= 35 else 1.18
        out.append(out[-1] * factor)
    return [_nice(x) for x in out]


# Ранги: 10 эпох по 5 уровней, каждая эпоха = новый облик таракана
_TIERS = ["Личинка", "Уличный", "Спортсмен", "Хулиган", "Модник", "Босс", "Король", "Кибер-боец", "Мафиози", "Тёмный рыцарь"]
_ROMAN = ["I", "II", "III", "IV", "V"]


def _level_names() -> list[str]:
    names = []
    for lvl in range(1, 51):
        if lvl == 50:
            names.append("Золотой Император")
        elif lvl < 5:
            names.append(f"{_TIERS[0]} {_ROMAN[lvl - 1]}")
        else:
            names.append(f"{_TIERS[lvl // 5]} {_ROMAN[lvl % 5]}")
    return names


LEVELS = list(zip(_level_thresholds(), _level_names()))
MAX_LEVEL = len(LEVELS)

# Эволюция таракана: новый облик каждые 5 уровней. Открывается автоматически при достижении уровня.
# Множитель дохода берётся от самой высокой открытой стадии (облик можно менять как скин).
SKINS = [
    {"id": "lvl1", "name": "Малыш Чак", "rarity": "Обычный", "desc": "С этого всё начинается. Маленький, но голодный до монет.", "min_level": 1, "mult": 1.0},
    {"id": "lvl5", "name": "Уличный Чак", "rarity": "Обычный", "desc": "Первый спортивный костюм и уверенность на районе.", "min_level": 5, "mult": 1.2},
    {"id": "lvl10", "name": "Спортсмен", "rarity": "Обычный", "desc": "Руки скрещены, взгляд из-под очков. Уважение растёт.", "min_level": 10, "mult": 1.4},
    {"id": "lvl15", "name": "Хулиган", "rarity": "Редкий", "desc": "Худи, цепь и фирменный жест. Улица знает его имя.", "min_level": 15, "mult": 1.6},
    {"id": "lvl20", "name": "Модник", "rarity": "Редкий", "desc": "Брендовая куртка и золото — деньги пошли.", "min_level": 20, "mult": 1.9},
    {"id": "lvl25", "name": "Босс", "rarity": "Эпический", "desc": "Строгий костюм и галстук. Теперь он решает вопросы.", "min_level": 25, "mult": 2.2},
    {"id": "lvl30", "name": "Король", "rarity": "Эпический", "desc": "Корона, мантия и скипетр. Правит тараканьим королевством.", "min_level": 30, "mult": 2.6},
    {"id": "lvl35", "name": "Кибер-Чак", "rarity": "Легендарный", "desc": "Неоновые импланты и наушники из будущего.", "min_level": 35, "mult": 3.0},
    {"id": "lvl40", "name": "Мафиози", "rarity": "Легендарный", "desc": "Шуба, сигара и доллар на шее. Дон тараканьего мира.", "min_level": 40, "mult": 3.5},
    {"id": "lvl45", "name": "Тёмный рыцарь", "rarity": "Мифический", "desc": "Броня с золотым светом и плащ. Почти легенда.", "min_level": 45, "mult": 4.2},
    {"id": "lvl50", "name": "Золотой Император", "rarity": "Мифический", "desc": "Сияющая золотая броня и корона. Вершина эволюции.", "min_level": 50, "mult": 5.0},
]
for _s in SKINS:
    _s["image"] = f"/assets/roach-{_s['id']}.png?v=3"
    _s["cost"] = 0
    _s["stage"] = SKINS.index(_s)
SKIN_BY_ID = {s["id"]: s for s in SKINS}
DEFAULT_SKIN = "lvl1"


def stage_for_level(level: int) -> dict:
    """Самая высокая стадия эволюции, доступная на этом уровне."""
    best = SKINS[0]
    for s in SKINS:
        if level >= s["min_level"]:
            best = s
    return best


def skin_of(skin_id: str | None) -> dict:
    return SKIN_BY_ID.get(skin_id or "", SKINS[0])

TASKS = [
    {"id": "tap_100", "title": "Сделай 100 тапов", "icon": "👆", "type": "taps", "goal": 100, "reward": 500},
    {"id": "tap_1000", "title": "Сделай 1 000 тапов", "icon": "🔥", "type": "taps", "goal": 1000, "reward": 3000},
    {"id": "tap_10000", "title": "Сделай 10 000 тапов", "icon": "💪", "type": "taps", "goal": 10000, "reward": 25000},
    {"id": "earn_10k", "title": "Заработай 10 000 TARA", "icon": "💰", "type": "earned", "goal": 10000, "reward": 2000},
    {"id": "earn_100k", "title": "Заработай 100 000 TARA", "icon": "💎", "type": "earned", "goal": 100000, "reward": 15000},
    {"id": "upgrade_1", "title": "Купи первое улучшение", "icon": "⬆️", "type": "upgrades", "goal": 1, "reward": 1000},
    {"id": "upgrade_10", "title": "Купи 10 улучшений", "icon": "🚀", "type": "upgrades", "goal": 10, "reward": 10000},
    {"id": "skin_2", "title": "Первая эволюция таракана (ур. 5)", "icon": "🪳", "type": "skins", "goal": 2, "reward": 3000},
    {"id": "level_3", "title": "Достигни 3 уровня", "icon": "🏅", "type": "level", "goal": 3, "reward": 5000},
    {"id": "level_10", "title": "Достигни 10 уровня", "icon": "🥈", "type": "level", "goal": 10, "reward": 50000},
    {"id": "level_20", "title": "Достигни 20 уровня", "icon": "🥇", "type": "level", "goal": 20, "reward": 750000},
    {"id": "level_30", "title": "Достигни 30 уровня", "icon": "👑", "type": "level", "goal": 30, "reward": 5000000},
    {"id": "invite_1", "title": "Пригласи 1 друга", "icon": "👥", "type": "refs", "goal": 1, "reward": 5000},
    {"id": "invite_5", "title": "Пригласи 5 друзей", "icon": "🎉", "type": "refs", "goal": 5, "reward": 30000},
]


def tasks_list() -> list[dict]:
    items = list(TASKS)
    channel = os.environ.get("CHANNEL_URL", "").strip()
    if channel:
        items.append({"id": "join_channel", "title": "Подпишись на канал", "icon": "📢", "type": "link", "goal": 1, "reward": 1000, "url": channel})
    return items


def upgrade_cost(key: str, level: int) -> int:
    u = UPGRADES[key]
    return int(round(u["base"] * u["growth"] ** level))


def tap_power(p) -> int:
    return 1 + p["tap_level"]


def max_energy(p) -> int:
    return BASE_MAX_ENERGY + ENERGY_PER_LEVEL * p["energy_level"]


def regen_rate(p) -> int:
    return 1 + p["regen_level"]


def passive_per_hour(p) -> int:
    lvl = p["auto_level"]
    return 150 * lvl * (lvl + 1) // 2


def skin_mult(p) -> float:
    """Множитель от самой высокой стадии эволюции (зависит от уровня, а не от выбранного облика)."""
    return stage_for_level(level_info(p["total_earned"])["level"])["mult"]


def earn_per_tap(p) -> int:
    return max(1, int(tap_power(p) * skin_mult(p)))


def level_info(total: int) -> dict:
    idx = 0
    for i, (thr, _) in enumerate(LEVELS):
        if total >= thr:
            idx = i
    cur = LEVELS[idx][0]
    nxt = LEVELS[idx + 1][0] if idx + 1 < len(LEVELS) else None
    progress = 1.0 if nxt is None else (total - cur) / (nxt - cur)
    return {"level": idx + 1, "name": LEVELS[idx][1], "next_at": nxt, "progress": round(progress, 4)}


def today_str(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")


class GameError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


# ---------------------------------------------------------------- база данных
SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    id INTEGER PRIMARY KEY,
    username TEXT, first_name TEXT, is_premium INTEGER DEFAULT 0,
    balance INTEGER NOT NULL DEFAULT 0,
    total_earned INTEGER NOT NULL DEFAULT 0,
    taps INTEGER NOT NULL DEFAULT 0,
    energy REAL NOT NULL, energy_ts REAL NOT NULL,
    tap_level INTEGER NOT NULL DEFAULT 0,
    energy_level INTEGER NOT NULL DEFAULT 0,
    regen_level INTEGER NOT NULL DEFAULT 0,
    auto_level INTEGER NOT NULL DEFAULT 0,
    passive_ts REAL NOT NULL,
    last_tap_ts REAL NOT NULL,
    upgrades_bought INTEGER NOT NULL DEFAULT 0,
    referrer_id INTEGER,
    active_skin TEXT NOT NULL DEFAULT 'main',
    daily_streak INTEGER NOT NULL DEFAULT 0,
    last_daily TEXT,
    created_at REAL NOT NULL, last_seen REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_players_total ON players(total_earned DESC);
CREATE INDEX IF NOT EXISTS idx_players_ref ON players(referrer_id);
CREATE TABLE IF NOT EXISTS skins (
    player_id INTEGER NOT NULL, skin_id TEXT NOT NULL, unlocked_at REAL NOT NULL,
    PRIMARY KEY (player_id, skin_id)
);
CREATE TABLE IF NOT EXISTS task_claims (
    player_id INTEGER NOT NULL, task_id TEXT NOT NULL, claimed_at REAL NOT NULL,
    PRIMARY KEY (player_id, task_id)
);
"""


def db_path_from_env() -> str:
    url = os.environ.get("DATABASE_URL", "sqlite:///./data/tarakan.db")
    if url.startswith("sqlite:///"):
        return url[len("sqlite:///"):]
    if url.startswith("sqlite://"):
        return url[len("sqlite://"):]
    if "://" in url:
        raise RuntimeError("Поддерживается только SQLite: DATABASE_URL=sqlite:///path/to/db")
    return url


class Game:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            d = os.path.dirname(os.path.abspath(path))
            os.makedirs(d, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self.lock = threading.RLock()

    # -------------------------------------------------- helpers
    def _get(self, pid: int):
        row = self.conn.execute("SELECT * FROM players WHERE id=?", (pid,)).fetchone()
        return dict(row) if row else None

    def _save(self, p: dict) -> None:
        cols = [k for k in p.keys() if k != "id"]
        self.conn.execute(
            "UPDATE players SET " + ", ".join(f"{c}=?" for c in cols) + " WHERE id=?",
            [p[c] for c in cols] + [p["id"]],
        )

    def _settle(self, p: dict, t: float) -> int:
        """Восстановить энергию и начислить пассивный доход. Возвращает офлайн-доход."""
        mx = max_energy(p)
        if p["energy"] < mx:
            p["energy"] = min(mx, p["energy"] + max(0.0, t - p["energy_ts"]) * regen_rate(p))
        p["energy_ts"] = t
        pph = passive_per_hour(p)
        gained = 0
        if pph <= 0:
            p["passive_ts"] = t
        else:
            elapsed = max(0.0, t - p["passive_ts"])
            cap = OFFLINE_CAP_HOURS * 3600
            gained = int(min(elapsed, cap) / 3600 * pph)
            if elapsed >= cap:
                p["passive_ts"] = t
            elif gained > 0:
                p["passive_ts"] += gained * 3600 / pph
            if gained:
                p["balance"] += gained
                p["total_earned"] += gained
        p["last_seen"] = t
        return gained

    def _create(self, user: dict, t: float, referrer_id: int | None) -> dict:
        pid = int(user["id"])
        ref = None
        if referrer_id and int(referrer_id) != pid and self._get(int(referrer_id)):
            ref = int(referrer_id)
        self.conn.execute(
            "INSERT INTO players (id, username, first_name, is_premium, balance, total_earned, energy, energy_ts, passive_ts, last_tap_ts, referrer_id, created_at, last_seen, active_skin)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, user.get("username"), user.get("first_name") or "Игрок", 1 if user.get("is_premium") else 0,
             REF_BONUS_FRIEND if ref else 0, REF_BONUS_FRIEND if ref else 0,
             float(BASE_MAX_ENERGY), t, t, t - TAP_BUCKET / MAX_TAPS_PER_SEC, ref, t, t, DEFAULT_SKIN),
        )
        self.conn.execute("INSERT OR IGNORE INTO skins VALUES (?,?,?)", (pid, DEFAULT_SKIN, t))
        if ref:
            self.conn.execute(
                "UPDATE players SET balance=balance+?, total_earned=total_earned+? WHERE id=?",
                (REF_BONUS_INVITER, REF_BONUS_INVITER, ref),
            )
        return self._get(pid)

    def _load(self, user: dict, t: float, referrer_id: int | None = None):
        p = self._get(int(user["id"]))
        is_new = p is None
        if is_new:
            p = self._create(user, t, referrer_id)
        else:
            # обновляем имя, если поменялось
            if user.get("first_name") and user.get("first_name") != p["first_name"]:
                p["first_name"] = user["first_name"]
            if user.get("username") is not None and user.get("username") != p["username"]:
                p["username"] = user.get("username")
        return p, is_new

    def _refs(self, pid: int) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM players WHERE referrer_id=?", (pid,)).fetchone()[0]

    def _owned_skins(self, pid: int) -> set[str]:
        return {r[0] for r in self.conn.execute("SELECT skin_id FROM skins WHERE player_id=?", (pid,))}

    def _sync_evolution(self, p: dict) -> list[dict]:
        """Открыть все стадии эволюции до текущего уровня. Новая стадия надевается автоматически."""
        lvl = level_info(p["total_earned"])["level"]
        owned = self._owned_skins(p["id"])
        new = [s for s in SKINS if s["min_level"] <= lvl and s["id"] not in owned]
        t = now()
        for s in new:
            self.conn.execute("INSERT OR IGNORE INTO skins VALUES (?,?,?)", (p["id"], s["id"], t))
        if new:
            p["active_skin"] = new[-1]["id"]
        elif p["active_skin"] not in SKIN_BY_ID or p["active_skin"] not in owned:
            p["active_skin"] = stage_for_level(lvl)["id"]  # старые скины из прошлой версии
        return new

    def _state(self, p: dict, is_admin: bool = False) -> dict:
        before = p["active_skin"]
        evolved = self._sync_evolution(p)
        if evolved or before != p["active_skin"]:
            self._save(p)
            self.conn.commit()
        lvl = level_info(p["total_earned"])
        stage = stage_for_level(lvl["level"])
        nxt_stage = next((s for s in SKINS if s["min_level"] > lvl["level"]), None)
        name = p["first_name"] or p["username"] or "Игрок"
        return {
            "player": {
                "id": p["id"], "name": name, "username": p["username"],
                "balance": p["balance"], "total_earned": p["total_earned"], "taps": p["taps"],
                "energy": round(p["energy"], 2), "max_energy": max_energy(p), "regen": regen_rate(p),
                "tap_power": tap_power(p), "mult": skin_mult(p), "earn_per_tap": earn_per_tap(p),
                "passive_per_hour": passive_per_hour(p), "active_skin": p["active_skin"],
                "skin_image": skin_of(p["active_skin"])["image"],
                "stage": stage["stage"], "stage_id": stage["id"], "stage_name": stage["name"], "stage_image": stage["image"],
                "next_stage_level": nxt_stage["min_level"] if nxt_stage else None,
                "evolved": [{"id": s["id"], "name": s["name"], "image": s["image"], "min_level": s["min_level"],
                             "mult": s["mult"], "rarity": s["rarity"], "desc": s["desc"]} for s in evolved],
                "level": lvl["level"], "max_level": MAX_LEVEL, "level_name": lvl["name"], "next_level_at": lvl["next_at"],
                "level_progress": lvl["progress"], "daily_streak": p["daily_streak"],
                "daily_available": p["last_daily"] != today_str(now()),
                "refs": self._refs(p["id"]), "is_admin": is_admin,
            },
            "upgrades": [
                {"key": k, "name": u["name"], "desc": u["desc"], "emoji": u["emoji"],
                 "level": p[f"{k}_level"], "max": u["max"],
                 "cost": None if p[f"{k}_level"] >= u["max"] else upgrade_cost(k, p[f"{k}_level"])}
                for k, u in UPGRADES.items()
            ],
            "server_time": now(),
        }

    # -------------------------------------------------- public API
    def init(self, user: dict, referrer_id: int | None = None, is_admin: bool = False) -> dict:
        with self.lock:
            t = now()
            p, is_new = self._load(user, t, referrer_id)
            offline = self._settle(p, t)
            self._save(p)
            self.conn.commit()
            st = self._state(p, is_admin)
            st["is_new"] = is_new
            st["offline_earned"] = offline
            st["referred_by"] = p["referrer_id"] if is_new else None
            return st

    def state(self, user: dict, is_admin: bool = False) -> dict:
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            self._save(p)
            self.conn.commit()
            return self._state(p, is_admin)

    def tap(self, user: dict, count: int, is_admin: bool = False) -> dict:
        if count < 1:
            raise GameError("Неверное количество тапов")
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            power = tap_power(p)
            tokens = min(float(TAP_BUCKET), max(0.0, t - p["last_tap_ts"]) * MAX_TAPS_PER_SEC)
            by_rate = int(tokens)
            by_energy = int(p["energy"] // power)
            accepted = max(0, min(int(count), by_rate, by_energy))
            earned = int(accepted * power * skin_mult(p))
            if accepted:
                p["energy"] -= accepted * power
                p["balance"] += earned
                p["total_earned"] += earned
                p["taps"] += accepted
                # token bucket: тратим лимит скорости
                p["last_tap_ts"] = t - (tokens - accepted) / MAX_TAPS_PER_SEC
            self._save(p)
            self.conn.commit()
            st = self._state(p, is_admin)
            st["accepted"] = accepted
            st["earned"] = earned
            return st

    def upgrade(self, user: dict, key: str, is_admin: bool = False) -> dict:
        if key not in UPGRADES:
            raise GameError("Неизвестное улучшение")
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            lvl = p[f"{key}_level"]
            if lvl >= UPGRADES[key]["max"]:
                raise GameError("Максимальный уровень")
            cost = upgrade_cost(key, lvl)
            if p["balance"] < cost:
                raise GameError("Недостаточно TARA")
            p["balance"] -= cost
            p[f"{key}_level"] = lvl + 1
            p["upgrades_bought"] += 1
            if key == "energy":
                p["energy"] += ENERGY_PER_LEVEL
            self._save(p)
            self.conn.commit()
            return self._state(p, is_admin)

    def _task_progress(self, p: dict, task: dict, owned: set[str], refs: int) -> int:
        typ = task["type"]
        if typ == "taps":
            return p["taps"]
        if typ == "earned":
            return p["total_earned"]
        if typ == "upgrades":
            return p["upgrades_bought"]
        if typ == "skins":
            return len(owned)
        if typ == "level":
            return level_info(p["total_earned"])["level"]
        if typ == "refs":
            return refs
        if typ == "link":
            return 1
        return 0

    def tasks(self, user: dict) -> dict:
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            self._save(p)
            self.conn.commit()
            claimed = {r[0] for r in self.conn.execute("SELECT task_id FROM task_claims WHERE player_id=?", (p["id"],))}
            owned = self._owned_skins(p["id"])
            refs = self._refs(p["id"])
            items = []
            for task in tasks_list():
                prog = self._task_progress(p, task, owned, refs)
                items.append({**task, "progress": min(prog, task["goal"]), "claimed": task["id"] in claimed,
                              "claimable": task["id"] not in claimed and prog >= task["goal"]})
            return {"tasks": items, "daily": self._daily_info(p, t)}

    def _daily_info(self, p: dict, t: float) -> dict:
        today = today_str(t)
        yesterday = today_str(t - 86400)
        available = p["last_daily"] != today
        streak = p["daily_streak"]
        next_streak = (streak + 1 if p["last_daily"] == yesterday else 1) if available else streak
        return {"available": available, "streak": streak, "next_day": next_streak,
                "reward": DAILY_REWARDS[min(next_streak, len(DAILY_REWARDS)) - 1] if next_streak else DAILY_REWARDS[0],
                "rewards": DAILY_REWARDS}

    def claim_task(self, user: dict, task_id: str, is_admin: bool = False) -> dict:
        task = next((x for x in tasks_list() if x["id"] == task_id), None)
        if not task:
            raise GameError("Задание не найдено", 404)
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            if self.conn.execute("SELECT 1 FROM task_claims WHERE player_id=? AND task_id=?", (p["id"], task_id)).fetchone():
                raise GameError("Награда уже получена")
            prog = self._task_progress(p, task, self._owned_skins(p["id"]), self._refs(p["id"]))
            if prog < task["goal"]:
                raise GameError("Задание ещё не выполнено")
            self.conn.execute("INSERT INTO task_claims VALUES (?,?,?)", (p["id"], task_id, t))
            p["balance"] += task["reward"]
            p["total_earned"] += task["reward"]
            self._save(p)
            self.conn.commit()
            st = self._state(p, is_admin)
            st["reward"] = task["reward"]
            return st

    def claim_daily(self, user: dict, is_admin: bool = False) -> dict:
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            info = self._daily_info(p, t)
            if not info["available"]:
                raise GameError("Ежедневный бонус уже получен. Возвращайся завтра!")
            p["daily_streak"] = info["next_day"]
            p["last_daily"] = today_str(t)
            p["balance"] += info["reward"]
            p["total_earned"] += info["reward"]
            self._save(p)
            self.conn.commit()
            st = self._state(p, is_admin)
            st["reward"] = info["reward"]
            return st

    def skins(self, user: dict) -> dict:
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            before = p["active_skin"]
            if self._sync_evolution(p) or before != p["active_skin"]:
                self._save(p)
                self.conn.commit()
            owned = self._owned_skins(p["id"])
            lvl = level_info(p["total_earned"])["level"]
            stage = stage_for_level(lvl)
            return {"active": p["active_skin"], "level": lvl, "stage": stage["id"], "skins": [
                {**s, "owned": s["id"] in owned, "active": s["id"] == p["active_skin"],
                 "current_stage": s["id"] == stage["id"], "can_unlock": False}
                for s in SKINS]}

    def unlock_skin(self, user: dict, skin_id: str, is_admin: bool = False) -> dict:
        """Эволюция открывается автоматически; этот вызов просто проверяет уровень и надевает облик."""
        s = SKIN_BY_ID.get(skin_id)
        if not s:
            raise GameError("Таракан не найден", 404)
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            if level_info(p["total_earned"])["level"] < s["min_level"]:
                raise GameError(f"Нужен уровень {s['min_level']}")
            self._sync_evolution(p)
            p["active_skin"] = skin_id
            self._save(p)
            self.conn.commit()
            return self._state(p, is_admin)

    def equip_skin(self, user: dict, skin_id: str, is_admin: bool = False) -> dict:
        if skin_id not in SKIN_BY_ID:
            raise GameError("Таракан не найден", 404)
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            self._sync_evolution(p)
            if skin_id not in self._owned_skins(p["id"]):
                raise GameError(f"Откроется на уровне {SKIN_BY_ID[skin_id]['min_level']}")
            p["active_skin"] = skin_id
            self._save(p)
            self.conn.commit()
            return self._state(p, is_admin)

    def leaderboard(self, user: dict, limit: int = 50) -> dict:
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            self._save(p)
            self.conn.commit()
            rows = self.conn.execute(
                "SELECT id, first_name, username, total_earned, active_skin FROM players ORDER BY total_earned DESC, id ASC LIMIT ?",
                (limit,)).fetchall()
            top = [{"rank": i + 1, "id": r["id"], "name": r["first_name"] or r["username"] or "Игрок",
                    "total_earned": r["total_earned"], "level": level_info(r["total_earned"])["level"],
                    "skin_image": skin_of(r["active_skin"])["image"]} for i, r in enumerate(rows)]
            rank = self.conn.execute(
                "SELECT COUNT(*) FROM players WHERE total_earned > ? OR (total_earned = ? AND id < ?)",
                (p["total_earned"], p["total_earned"], p["id"])).fetchone()[0] + 1
            total = self.conn.execute("SELECT COUNT(*) FROM players").fetchone()[0]
            return {"top": top, "me": {"rank": rank, "total_earned": p["total_earned"], "id": p["id"]}, "players": total}

    def referrals(self, user: dict, bot_username: str) -> dict:
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            rows = self.conn.execute(
                "SELECT first_name, username, total_earned, created_at FROM players WHERE referrer_id=? ORDER BY created_at DESC LIMIT 100",
                (p["id"],)).fetchall()
            link = f"https://t.me/{bot_username}?start=ref_{p['id']}" if bot_username else ""
            return {"link": link, "count": self._refs(p["id"]), "bonus_inviter": REF_BONUS_INVITER,
                    "bonus_friend": REF_BONUS_FRIEND,
                    "friends": [{"name": r["first_name"] or r["username"] or "Игрок", "total_earned": r["total_earned"]} for r in rows]}

    def register_referral(self, user: dict, referrer_id: int) -> bool:
        """Вызывается ботом при /start ref_X: создаёт игрока сразу с пригласившим."""
        with self.lock:
            if self._get(int(user["id"])):
                return False
            p = self._create(user, now(), referrer_id)
            self.conn.commit()
            return p["referrer_id"] is not None

    # -------------------------------------------------- админка
    def admin_stats(self) -> dict:
        with self.lock:
            t = now()
            c = self.conn
            one = lambda q, *a: c.execute(q, a).fetchone()[0] or 0
            return {
                "players": one("SELECT COUNT(*) FROM players"),
                "active_24h": one("SELECT COUNT(*) FROM players WHERE last_seen > ?", t - 86400),
                "new_24h": one("SELECT COUNT(*) FROM players WHERE created_at > ?", t - 86400),
                "total_taps": one("SELECT SUM(taps) FROM players"),
                "total_earned": one("SELECT SUM(total_earned) FROM players"),
                "total_balance": one("SELECT SUM(balance) FROM players"),
                "referrals": one("SELECT COUNT(*) FROM players WHERE referrer_id IS NOT NULL"),
                "skins_unlocked": one("SELECT COUNT(*) FROM skins WHERE skin_id != 'main'"),
            }

    def _find(self, target) -> dict:
        """Найти игрока по ID (число) или по username (с @ или без, без учёта регистра)."""
        raw = str(target if target is not None else "").strip()
        if not raw:
            raise GameError("Укажи ID или @username игрока")
        p = None
        if raw.lstrip("-").isdigit():
            p = self._get(int(raw))
        if p is None:
            name = raw.lstrip("@").lower()
            row = self.conn.execute("SELECT id FROM players WHERE lower(username)=? ORDER BY last_seen DESC LIMIT 1",
                                    (name,)).fetchone()
            p = self._get(row[0]) if row else None
        if not p:
            raise GameError("Игрок не найден", 404)
        return p

    def _admin_row(self, p: dict) -> dict:
        lvl = level_info(p["total_earned"])
        return {"id": p["id"], "name": p["first_name"] or p["username"] or "Игрок", "username": p["username"],
                "balance": p["balance"], "total_earned": p["total_earned"], "level": lvl["level"],
                "energy": round(p["energy"], 2), "max_energy": max_energy(p), "taps": p["taps"],
                "active_skin": p["active_skin"], "last_seen": p["last_seen"], "created_at": p["created_at"]}

    def admin_grant(self, target, amount: int) -> dict:
        with self.lock:
            p = self._find(target)
            p["balance"] = max(0, p["balance"] + int(amount))
            if amount > 0:
                p["total_earned"] += int(amount)
            # эволюция откроется (с праздничным окном) при следующем заходе игрока
            self._save(p)
            self.conn.commit()
            return self._admin_row(p)

    def admin_reset_energy(self, target) -> dict:
        with self.lock:
            p = self._find(target)
            self._settle(p, now())
            p["energy"] = float(max_energy(p))
            p["energy_ts"] = now()
            self._save(p)
            self.conn.commit()
            return self._admin_row(p)

    def admin_set_level(self, target, level: int) -> dict:
        """Выставить уровень: total_earned = порог уровня (баланс не меняется), эволюция синхронизируется."""
        level = int(level)
        if not 1 <= level <= MAX_LEVEL:
            raise GameError(f"Уровень должен быть от 1 до {MAX_LEVEL}")
        with self.lock:
            p = self._find(target)
            p["total_earned"] = LEVELS[level - 1][0]
            # при понижении уровня убираем стадии выше нового уровня
            higher = [s["id"] for s in SKINS if s["min_level"] > level]
            if higher:
                self.conn.execute("DELETE FROM skins WHERE player_id=? AND skin_id IN (%s)" % ",".join("?" * len(higher)),
                                  [p["id"]] + higher)
            self._sync_evolution(p)
            if skin_of(p["active_skin"])["min_level"] > level:
                p["active_skin"] = stage_for_level(level)["id"]
            self._save(p)
            self.conn.commit()
            return self._admin_row(p)

    def admin_players(self, query: str = "", limit: int = 50) -> dict:
        with self.lock:
            limit = max(1, min(int(limit), 200))
            q = (query or "").strip().lstrip("@").lower()
            if q:
                like = f"%{q}%"
                rows = self.conn.execute(
                    "SELECT * FROM players WHERE CAST(id AS TEXT)=? OR lower(COALESCE(username,'')) LIKE ? OR lower(COALESCE(first_name,'')) LIKE ?"
                    " ORDER BY last_seen DESC LIMIT ?", (q, like, like, limit)).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM players ORDER BY last_seen DESC LIMIT ?", (limit,)).fetchall()
            total = self.conn.execute("SELECT COUNT(*) FROM players").fetchone()[0]
            return {"players": [self._admin_row(dict(r)) for r in rows], "total": total}
