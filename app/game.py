"""TaraCoin — игровая логика и база данных (PostgreSQL + SQLite)."""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone

log = logging.getLogger("taracoin.db")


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

# Магазин за Telegram Stars (XTR)
STARS_SHOP = [
    {
        "id": "energy_full",
        "title": "⚡ Полная энергия",
        "desc": "Мгновенно восстанавливает энергию до 100%",
        "emoji": "⚡",
        "stars": 10,
        "kind": "energy_full",
    },
    {
        "id": "boost_x2_30m",
        "title": "🔥 Буст x2 к тапам (30 мин)",
        "desc": "Удваивает доход с каждого тапа на 30 минут",
        "emoji": "🔥",
        "stars": 25,
        "kind": "boost",
        "mult": 2.0,
        "duration": 1800,
    },
    {
        "id": "pack_250k",
        "title": "💰 +250 000 TARA",
        "desc": "Мгновенное пополнение баланса на 250 000 TARA",
        "emoji": "💰",
        "stars": 50,
        "kind": "coins",
        "coins": 250_000,
    },
    {
        "id": "mega_x3_2h",
        "title": "👑 Буст x3 (2 часа) + 1 000 000 TARA",
        "desc": "Тройной доход с тапов на 2 часа + 1 млн TARA сразу",
        "emoji": "👑",
        "stars": 150,
        "kind": "mega",
        "mult": 3.0,
        "duration": 7200,
        "coins": 1_000_000,
    },
]
STARS_SHOP_BY_ID = {item["id"]: item for item in STARS_SHOP}


def _nice(x: float) -> int:
    """Округление порога до 2 значащих цифр (1 234 567 -> 1 200 000)."""
    if x < 100:
        return int(round(x))
    mag = 10 ** (len(str(int(x))) - 2)
    return int(round(x / mag) * mag)


def _level_thresholds() -> list[int]:
    """50 уровней с крутой экспоненциальной кривой."""
    out = [0, 1_000, 2_500, 5_000, 10_000]
    for n in range(6, 51):
        factor = 1.45 if n <= 20 else 1.25 if n <= 35 else 1.18
        out.append(out[-1] * factor)
    return [_nice(x) for x in out]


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
    _s["image"] = f"/assets/roach-{_s['id']}.png?v=4"
    _s["cost"] = 0
    _s["stage"] = SKINS.index(_s)
SKIN_BY_ID = {s["id"]: s for s in SKINS}
DEFAULT_SKIN = "lvl1"


def stage_for_level(level: int) -> dict:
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
    return stage_for_level(level_info(p["total_earned"])["level"])["mult"]


def active_boost(p, t: float | None = None) -> tuple[float, int]:
    """Возвращает (множитель буста, оставшиеся секунды)."""
    ts = now() if t is None else t
    until = float(p.get("boost_until") or 0)
    mult = float(p.get("boost_mult") or 1.0)
    if until > ts and mult > 1.0:
        return mult, max(1, int(until - ts))
    return 1.0, 0


def earn_per_tap(p, t: float | None = None) -> int:
    b_mult, _ = active_boost(p, t)
    return max(1, int(tap_power(p) * skin_mult(p) * b_mult))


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


# ---------------------------------------------------------------- база данных (PostgreSQL + SQLite)
SQLITE_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS players (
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
        active_skin TEXT NOT NULL DEFAULT 'lvl1',
        daily_streak INTEGER NOT NULL DEFAULT 0,
        last_daily TEXT,
        boost_mult REAL NOT NULL DEFAULT 1.0,
        boost_until REAL NOT NULL DEFAULT 0,
        created_at REAL NOT NULL, last_seen REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_players_total ON players(total_earned DESC)",
    "CREATE INDEX IF NOT EXISTS idx_players_ref ON players(referrer_id)",
    """CREATE TABLE IF NOT EXISTS skins (
        player_id INTEGER NOT NULL, skin_id TEXT NOT NULL, unlocked_at REAL NOT NULL,
        PRIMARY KEY (player_id, skin_id)
    )""",
    """CREATE TABLE IF NOT EXISTS task_claims (
        player_id INTEGER NOT NULL, task_id TEXT NOT NULL, claimed_at REAL NOT NULL,
        PRIMARY KEY (player_id, task_id)
    )""",
    """CREATE TABLE IF NOT EXISTS sponsor_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        url TEXT NOT NULL,
        channel_username TEXT,
        reward INTEGER NOT NULL DEFAULT 10000,
        require_sub INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1,
        created_at REAL NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sponsor_claims (
        user_id INTEGER NOT NULL,
        task_id INTEGER NOT NULL,
        claimed_at REAL NOT NULL,
        PRIMARY KEY (user_id, task_id)
    )""",
    """CREATE TABLE IF NOT EXISTS star_purchases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        item_id TEXT NOT NULL,
        stars INTEGER NOT NULL,
        payload TEXT NOT NULL,
        charge_id TEXT UNIQUE,
        created_at REAL NOT NULL
    )""",
]

POSTGRES_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS players (
        id BIGINT PRIMARY KEY,
        username TEXT, first_name TEXT, is_premium INTEGER DEFAULT 0,
        balance BIGINT NOT NULL DEFAULT 0,
        total_earned BIGINT NOT NULL DEFAULT 0,
        taps BIGINT NOT NULL DEFAULT 0,
        energy DOUBLE PRECISION NOT NULL, energy_ts DOUBLE PRECISION NOT NULL,
        tap_level INTEGER NOT NULL DEFAULT 0,
        energy_level INTEGER NOT NULL DEFAULT 0,
        regen_level INTEGER NOT NULL DEFAULT 0,
        auto_level INTEGER NOT NULL DEFAULT 0,
        passive_ts DOUBLE PRECISION NOT NULL,
        last_tap_ts DOUBLE PRECISION NOT NULL,
        upgrades_bought INTEGER NOT NULL DEFAULT 0,
        referrer_id BIGINT,
        active_skin TEXT NOT NULL DEFAULT 'lvl1',
        daily_streak INTEGER NOT NULL DEFAULT 0,
        last_daily TEXT,
        boost_mult DOUBLE PRECISION NOT NULL DEFAULT 1.0,
        boost_until DOUBLE PRECISION NOT NULL DEFAULT 0,
        created_at DOUBLE PRECISION NOT NULL, last_seen DOUBLE PRECISION NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_players_total ON players(total_earned DESC)",
    "CREATE INDEX IF NOT EXISTS idx_players_ref ON players(referrer_id)",
    """CREATE TABLE IF NOT EXISTS skins (
        player_id BIGINT NOT NULL, skin_id TEXT NOT NULL, unlocked_at DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (player_id, skin_id)
    )""",
    """CREATE TABLE IF NOT EXISTS task_claims (
        player_id BIGINT NOT NULL, task_id TEXT NOT NULL, claimed_at DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (player_id, task_id)
    )""",
    """CREATE TABLE IF NOT EXISTS sponsor_tasks (
        id BIGSERIAL PRIMARY KEY,
        title TEXT NOT NULL,
        url TEXT NOT NULL,
        channel_username TEXT,
        reward BIGINT NOT NULL DEFAULT 10000,
        require_sub INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1,
        created_at DOUBLE PRECISION NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sponsor_claims (
        user_id BIGINT NOT NULL,
        task_id BIGINT NOT NULL,
        claimed_at DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (user_id, task_id)
    )""",
    """CREATE TABLE IF NOT EXISTS star_purchases (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT NOT NULL,
        item_id TEXT NOT NULL,
        stars INTEGER NOT NULL,
        payload TEXT NOT NULL,
        charge_id TEXT UNIQUE,
        created_at DOUBLE PRECISION NOT NULL
    )""",
]


def is_postgres_url(url: str) -> bool:
    return url.startswith(("postgres://", "postgresql://"))


def normalize_postgres_url(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://"):]
    return url


def translate_sql(sql: str, is_pg: bool) -> str:
    """Конвертирует плейсхолдеры ? -> %s для PostgreSQL."""
    if not is_pg:
        return sql
    return sql.replace("?", "%s")


def db_path_from_env() -> str:
    url = os.environ.get("DATABASE_URL", "sqlite:///./data/tarakan.db").strip()
    if is_postgres_url(url):
        return normalize_postgres_url(url)
    if url.startswith("sqlite:///"):
        return url[len("sqlite:///"):]
    if url.startswith("sqlite://"):
        return url[len("sqlite://"):]
    return url


class _DB:
    """Тонкая обёртка для единой работы с SQLite и PostgreSQL."""

    def __init__(self, target: str):
        self.target = target
        self.is_pg = is_postgres_url(target)
        self.conn = None
        self._connect()
        self._init_schema()

    def _connect(self):
        if self.is_pg:
            import psycopg2
            from psycopg2.extras import RealDictCursor
            self._pg_cursor_factory = RealDictCursor
            self.conn = psycopg2.connect(normalize_postgres_url(self.target), connect_timeout=15)
            self.conn.autocommit = False
            log.info("Подключено к PostgreSQL")
        else:
            path = self.target
            if path.startswith("sqlite:///"):
                path = path[len("sqlite:///"):]
            elif path.startswith("sqlite://"):
                path = path[len("sqlite://"):]
            if path != ":memory:":
                d = os.path.dirname(os.path.abspath(path))
                os.makedirs(d, exist_ok=True)
            self.conn = sqlite3.connect(path, check_same_thread=False)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL")
            log.info("Подключено к SQLite: %s", path)

    def _ensure_conn(self):
        if self.is_pg:
            if self.conn is None or self.conn.closed:
                self._connect()

    def _init_schema(self):
        stmts = POSTGRES_SCHEMA if self.is_pg else SQLITE_SCHEMA
        for stmt in stmts:
            self.execute(stmt)
        # Миграция старых таблиц players (добавляем boost_mult / boost_until)
        if self.is_pg:
            self.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS boost_mult DOUBLE PRECISION NOT NULL DEFAULT 1.0")
            self.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS boost_until DOUBLE PRECISION NOT NULL DEFAULT 0")
        else:
            for col_sql in (
                "ALTER TABLE players ADD COLUMN boost_mult REAL NOT NULL DEFAULT 1.0",
                "ALTER TABLE players ADD COLUMN boost_until REAL NOT NULL DEFAULT 0",
            ):
                try:
                    self.execute(col_sql)
                except sqlite3.OperationalError:
                    pass
        self.commit()

    def _run(self, sql: str, params=(), fetch: str = "none"):
        self._ensure_conn()
        q = translate_sql(sql, self.is_pg)
        if self.is_pg:
            import psycopg2
            for attempt in range(2):
                try:
                    with self.conn.cursor(cursor_factory=self._pg_cursor_factory) as cur:
                        cur.execute(q, params)
                        if fetch == "one":
                            row = cur.fetchone()
                            return dict(row) if row is not None else None
                        if fetch == "all":
                            return [dict(r) for r in cur.fetchall()]
                        return None
                except (psycopg2.OperationalError, psycopg2.InterfaceError):
                    if attempt == 0:
                        log.warning("Переподключение к PostgreSQL...")
                        try:
                            self.conn.close()
                        except Exception:
                            pass
                        self._connect()
                        continue
                    raise
                except Exception:
                    try:
                        self.conn.rollback()
                    except Exception:
                        pass
                    raise
        else:
            cur = self.conn.execute(q, params)
            if fetch == "one":
                row = cur.fetchone()
                return dict(row) if row is not None else None
            if fetch == "all":
                return [dict(r) for r in cur.fetchall()]
            return None

    def execute(self, sql: str, params=()):
        self._run(sql, params, fetch="none")

    def fetchone(self, sql: str, params=()) -> dict | None:
        return self._run(sql, params, fetch="one")

    def fetchall(self, sql: str, params=()) -> list[dict]:
        return self._run(sql, params, fetch="all")

    def scalar(self, sql: str, params=(), default=0):
        row = self.fetchone(sql, params)
        if not row:
            return default
        val = next(iter(row.values()))
        return default if val is None else val

    def commit(self):
        if self.conn is not None:
            self.conn.commit()


class Game:
    def __init__(self, path: str):
        self.path = path
        self.db = _DB(path)
        self.conn = self.db.conn
        self.is_pg = self.db.is_pg
        self.lock = threading.RLock()

    # -------------------------------------------------- helpers
    def _get(self, pid: int) -> dict | None:
        return self.db.fetchone("SELECT * FROM players WHERE id=?", (pid,))

    def _save(self, p: dict) -> None:
        cols = [k for k in p.keys() if k != "id"]
        self.db.execute(
            "UPDATE players SET " + ", ".join(f"{c}=?" for c in cols) + " WHERE id=?",
            [p[c] for c in cols] + [p["id"]],
        )

    def _settle(self, p: dict, t: float) -> int:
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
        # Сброс истёкшего буста
        if float(p.get("boost_until") or 0) <= t and float(p.get("boost_mult") or 1.0) > 1.0:
            p["boost_mult"] = 1.0
            p["boost_until"] = 0.0
        p["last_seen"] = t
        return gained

    def _create(self, user: dict, t: float, referrer_id: int | None) -> dict:
        pid = int(user["id"])
        ref = None
        if referrer_id and int(referrer_id) != pid and self._get(int(referrer_id)):
            ref = int(referrer_id)
        self.db.execute(
            "INSERT INTO players (id, username, first_name, is_premium, balance, total_earned, energy, energy_ts, passive_ts, last_tap_ts, referrer_id, created_at, last_seen, active_skin, boost_mult, boost_until)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, user.get("username"), user.get("first_name") or "Игрок", 1 if user.get("is_premium") else 0,
             REF_BONUS_FRIEND if ref else 0, REF_BONUS_FRIEND if ref else 0,
             float(BASE_MAX_ENERGY), t, t, t - TAP_BUCKET / MAX_TAPS_PER_SEC, ref, t, t, DEFAULT_SKIN, 1.0, 0.0),
        )
        self.db.execute("INSERT INTO skins (player_id, skin_id, unlocked_at) VALUES (?,?,?) ON CONFLICT DO NOTHING", (pid, DEFAULT_SKIN, t))
        if ref:
            self.db.execute(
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
            self._refresh_profile(p, user)
        return p, is_new

    def _refresh_profile(self, p: dict, user: dict) -> None:
        """Обновляет @username / имя, если они изменились или появились."""
        changed = False
        if user.get("first_name") and user.get("first_name") != p["first_name"]:
            p["first_name"] = user["first_name"]
            changed = True
        uname = user.get("username")
        if uname is not None and uname != p["username"]:
            p["username"] = uname or None
            changed = True
        elif "username" in user and uname is None and p["username"]:
            # Telegram прислал профиль без username — пользователь убрал @username
            p["username"] = None
            changed = True
        if changed:
            self.db.execute("UPDATE players SET username=?, first_name=? WHERE id=?", (p["username"], p["first_name"], p["id"]))

    def _refs(self, pid: int) -> int:
        return int(self.db.scalar("SELECT COUNT(*) FROM players WHERE referrer_id=?", (pid,), 0))

    def _owned_skins(self, pid: int) -> set[str]:
        return {r["skin_id"] for r in self.db.fetchall("SELECT skin_id FROM skins WHERE player_id=?", (pid,))}

    def _sync_evolution(self, p: dict) -> list[dict]:
        lvl = level_info(p["total_earned"])["level"]
        owned = self._owned_skins(p["id"])
        new = [s for s in SKINS if s["min_level"] <= lvl and s["id"] not in owned]
        t = now()
        for s in new:
            self.db.execute("INSERT INTO skins (player_id, skin_id, unlocked_at) VALUES (?,?,?) ON CONFLICT DO NOTHING", (p["id"], s["id"], t))
        if new:
            p["active_skin"] = new[-1]["id"]
        elif p["active_skin"] not in SKIN_BY_ID or p["active_skin"] not in owned:
            p["active_skin"] = stage_for_level(lvl)["id"]
        return new

    def _state(self, p: dict, is_admin: bool = False) -> dict:
        t = now()
        before = p["active_skin"]
        evolved = self._sync_evolution(p)
        if evolved or before != p["active_skin"]:
            self._save(p)
            self.db.commit()
        lvl = level_info(p["total_earned"])
        stage = stage_for_level(lvl["level"])
        nxt_stage = next((s for s in SKINS if s["min_level"] > lvl["level"]), None)
        name = p["first_name"] or p["username"] or "Игрок"
        b_mult, b_rem = active_boost(p, t)
        return {
            "player": {
                "id": p["id"], "name": name, "username": p["username"],
                "balance": p["balance"], "total_earned": p["total_earned"], "taps": p["taps"],
                "energy": round(p["energy"], 2), "max_energy": max_energy(p), "regen": regen_rate(p),
                "tap_power": tap_power(p), "mult": skin_mult(p),
                "boost_mult": b_mult, "boost_remaining": b_rem,
                "earn_per_tap": earn_per_tap(p, t),
                "passive_per_hour": passive_per_hour(p), "active_skin": p["active_skin"],
                "skin_image": skin_of(p["active_skin"])["image"],
                "stage": stage["stage"], "stage_id": stage["id"], "stage_name": stage["name"], "stage_image": stage["image"],
                "next_stage_level": nxt_stage["min_level"] if nxt_stage else None,
                "evolved": [{"id": s["id"], "name": s["name"], "image": s["image"], "min_level": s["min_level"],
                             "mult": s["mult"], "rarity": s["rarity"], "desc": s["desc"]} for s in evolved],
                "level": lvl["level"], "max_level": MAX_LEVEL, "level_name": lvl["name"], "next_level_at": lvl["next_at"],
                "level_progress": lvl["progress"], "daily_streak": p["daily_streak"],
                "daily_available": p["last_daily"] != today_str(t),
                "refs": self._refs(p["id"]), "is_admin": is_admin,
            },
            "upgrades": [
                {"key": k, "name": u["name"], "desc": u["desc"], "emoji": u["emoji"],
                 "level": p[f"{k}_level"], "max": u["max"],
                 "cost": None if p[f"{k}_level"] >= u["max"] else upgrade_cost(k, p[f"{k}_level"])}
                for k, u in UPGRADES.items()
            ],
            "server_time": t,
        }

    # -------------------------------------------------- public API
    def init(self, user: dict, referrer_id: int | None = None, is_admin: bool = False) -> dict:
        with self.lock:
            t = now()
            p, is_new = self._load(user, t, referrer_id)
            offline = self._settle(p, t)
            self._save(p)
            self.db.commit()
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
            self.db.commit()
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
            b_mult, _ = active_boost(p, t)
            earned = int(accepted * power * skin_mult(p) * b_mult)
            if accepted:
                p["energy"] -= accepted * power
                p["balance"] += earned
                p["total_earned"] += earned
                p["taps"] += accepted
                p["last_tap_ts"] = t - (tokens - accepted) / MAX_TAPS_PER_SEC
            self._save(p)
            self.db.commit()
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
            self.db.commit()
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
            self.db.commit()
            claimed = {r["task_id"] for r in self.db.fetchall("SELECT task_id FROM task_claims WHERE player_id=?", (p["id"],))}
            owned = self._owned_skins(p["id"])
            refs = self._refs(p["id"])
            items = []
            for task in tasks_list():
                prog = self._task_progress(p, task, owned, refs)
                items.append({**task, "progress": min(prog, task["goal"]), "claimed": task["id"] in claimed,
                              "claimable": task["id"] not in claimed and prog >= task["goal"]})
            sp_claimed = {r["task_id"] for r in self.db.fetchall("SELECT task_id FROM sponsor_claims WHERE user_id=?", (p["id"],))}
            sp_rows = self.db.fetchall("SELECT * FROM sponsor_tasks WHERE active = 1 ORDER BY id DESC")
            sponsor_items = [
                {
                    "id": r["id"],
                    "title": r["title"],
                    "url": r["url"],
                    "channel_username": r["channel_username"],
                    "reward": r["reward"],
                    "require_sub": bool(r["require_sub"]),
                    "claimed": r["id"] in sp_claimed,
                }
                for r in sp_rows
            ]
            return {"tasks": items, "sponsor_tasks": sponsor_items, "daily": self._daily_info(p, t)}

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
            if self.db.fetchone("SELECT 1 AS ok FROM task_claims WHERE player_id=? AND task_id=?", (p["id"], task_id)):
                raise GameError("Награда уже получена")
            prog = self._task_progress(p, task, self._owned_skins(p["id"]), self._refs(p["id"]))
            if prog < task["goal"]:
                raise GameError("Задание ещё не выполнено")
            self.db.execute("INSERT INTO task_claims (player_id, task_id, claimed_at) VALUES (?,?,?)", (p["id"], task_id, t))
            p["balance"] += task["reward"]
            p["total_earned"] += task["reward"]
            self._save(p)
            self.db.commit()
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
            self.db.commit()
            st = self._state(p, is_admin)
            st["reward"] = info["reward"]
            return st

    # -------------------------------------------------- рекламные (спонсорские) задания
    def get_sponsor_task(self, task_id: int) -> dict | None:
        with self.lock:
            return self.db.fetchone("SELECT * FROM sponsor_tasks WHERE id=?", (int(task_id),))

    def has_claimed_sponsor_task(self, user_id: int, task_id: int) -> bool:
        with self.lock:
            return bool(self.db.fetchone("SELECT 1 AS ok FROM sponsor_claims WHERE user_id=? AND task_id=?", (int(user_id), int(task_id))))

    def claim_sponsor_task(self, user: dict, task_id: int, is_admin: bool = False) -> dict:
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            task = self.db.fetchone("SELECT * FROM sponsor_tasks WHERE id=? AND active=1", (int(task_id),))
            if not task:
                raise GameError("Рекламное задание не найдено или отключено", 404)
            if self.db.fetchone("SELECT 1 AS ok FROM sponsor_claims WHERE user_id=? AND task_id=?", (p["id"], task["id"])):
                raise GameError("Награда за это задание уже получена")
            self.db.execute(
                "INSERT INTO sponsor_claims (user_id, task_id, claimed_at) VALUES (?,?,?)",
                (p["id"], task["id"], t),
            )
            p["balance"] += int(task["reward"])
            p["total_earned"] += int(task["reward"])
            self._save(p)
            self.db.commit()
            st = self._state(p, is_admin)
            st["reward"] = int(task["reward"])
            return st

    def admin_list_sponsor_tasks(self) -> list[dict]:
        with self.lock:
            rows = self.db.fetchall("SELECT * FROM sponsor_tasks ORDER BY id DESC")
            counts = {
                r["task_id"]: int(r["cnt"])
                for r in self.db.fetchall("SELECT task_id, COUNT(*) AS cnt FROM sponsor_claims GROUP BY task_id")
            }
            return [
                {
                    "id": r["id"],
                    "title": r["title"],
                    "url": r["url"],
                    "channel_username": r["channel_username"],
                    "reward": int(r["reward"]),
                    "require_sub": bool(r["require_sub"]),
                    "active": bool(r["active"]),
                    "claims": counts.get(r["id"], 0),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def admin_create_sponsor_task(
        self,
        title: str,
        url: str,
        reward: int,
        channel_username: str | None = None,
        require_sub: bool = False,
    ) -> dict:
        title = (title or "").strip()
        url = (url or "").strip()
        if not title:
            raise GameError("Укажи название задания")
        if not url.startswith(("https://", "http://")):
            raise GameError("Ссылка должна начинаться с https://")
        reward = int(reward)
        if reward < 1:
            raise GameError("Награда должна быть больше 0")
        ch = (channel_username or "").strip()
        if ch and not ch.startswith("@") and not ch.lstrip("-").isdigit():
            ch = "@" + ch
        if require_sub and not ch:
            raise GameError("Для проверки подписки укажи @username канала")
        with self.lock:
            t = now()
            row = self.db.fetchone(
                "INSERT INTO sponsor_tasks (title, url, channel_username, reward, require_sub, active, created_at)"
                " VALUES (?,?,?,?,?,?,?) RETURNING id",
                (title, url, ch or None, reward, 1 if require_sub else 0, 1, t),
            )
            self.db.commit()
            tid = int(row["id"])
            return {
                "id": tid,
                "title": title,
                "url": url,
                "channel_username": ch or None,
                "reward": reward,
                "require_sub": bool(require_sub),
                "active": True,
                "claims": 0,
                "created_at": t,
            }

    def admin_toggle_sponsor_task(self, task_id: int) -> dict:
        with self.lock:
            row = self.db.fetchone("SELECT * FROM sponsor_tasks WHERE id=?", (int(task_id),))
            if not row:
                raise GameError("Задание не найдено", 404)
            new_active = 0 if row["active"] else 1
            self.db.execute("UPDATE sponsor_tasks SET active=? WHERE id=?", (new_active, int(task_id)))
            self.db.commit()
            return {"id": int(task_id), "active": bool(new_active)}

    def admin_delete_sponsor_task(self, task_id: int) -> dict:
        with self.lock:
            row = self.db.fetchone("SELECT id FROM sponsor_tasks WHERE id=?", (int(task_id),))
            if not row:
                raise GameError("Задание не найдено", 404)
            self.db.execute("DELETE FROM sponsor_claims WHERE task_id=?", (int(task_id),))
            self.db.execute("DELETE FROM sponsor_tasks WHERE id=?", (int(task_id),))
            self.db.commit()
            return {"deleted": int(task_id)}

    # -------------------------------------------------- Telegram Stars (XTR)
    def fulfill_star_purchase(
        self,
        user: dict,
        item_id: str,
        stars: int,
        payload: str,
        charge_id: str,
    ) -> dict:
        item = STARS_SHOP_BY_ID.get(item_id)
        if not item:
            raise GameError("Товар не найден", 404)
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            if charge_id and self.db.fetchone("SELECT id FROM star_purchases WHERE charge_id=?", (charge_id,)):
                return {"already_fulfilled": True, "item": item, "state": self._state(p)}
            kind = item["kind"]
            if kind == "energy_full":
                p["energy"] = float(max_energy(p))
                p["energy_ts"] = t
            elif kind == "boost":
                cur_mult, cur_rem = active_boost(p, t)
                new_mult = max(cur_mult, float(item["mult"]))
                base_until = max(t, float(p.get("boost_until") or 0)) if cur_rem > 0 else t
                p["boost_mult"] = new_mult
                p["boost_until"] = base_until + float(item["duration"])
            elif kind == "coins":
                coins = int(item["coins"])
                p["balance"] += coins
                p["total_earned"] += coins
            elif kind == "mega":
                coins = int(item["coins"])
                p["balance"] += coins
                p["total_earned"] += coins
                cur_mult, cur_rem = active_boost(p, t)
                new_mult = max(cur_mult, float(item["mult"]))
                base_until = max(t, float(p.get("boost_until") or 0)) if cur_rem > 0 else t
                p["boost_mult"] = new_mult
                p["boost_until"] = base_until + float(item["duration"])
            self._save(p)
            self.db.execute(
                "INSERT INTO star_purchases (user_id, item_id, stars, payload, charge_id, created_at) VALUES (?,?,?,?,?,?)",
                (p["id"], item_id, int(stars), payload, charge_id or None, t),
            )
            self.db.commit()
            return {"already_fulfilled": False, "item": item, "state": self._state(p)}

    # -------------------------------------------------- скины, лидерборд, рефералы
    def skins(self, user: dict) -> dict:
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            before = p["active_skin"]
            if self._sync_evolution(p) or before != p["active_skin"]:
                self._save(p)
                self.db.commit()
            owned = self._owned_skins(p["id"])
            lvl = level_info(p["total_earned"])["level"]
            stage = stage_for_level(lvl)
            return {"active": p["active_skin"], "level": lvl, "stage": stage["id"], "skins": [
                {**s, "owned": s["id"] in owned, "active": s["id"] == p["active_skin"],
                 "current_stage": s["id"] == stage["id"], "can_unlock": False}
                for s in SKINS]}

    def unlock_skin(self, user: dict, skin_id: str, is_admin: bool = False) -> dict:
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
            self.db.commit()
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
            self.db.commit()
            return self._state(p, is_admin)

    def leaderboard(self, user: dict, limit: int = 50) -> dict:
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            self._settle(p, t)
            self._save(p)
            self.db.commit()
            rows = self.db.fetchall(
                "SELECT id, first_name, username, total_earned, active_skin FROM players ORDER BY total_earned DESC, id ASC LIMIT ?",
                (limit,))
            top = [{"rank": i + 1, "id": r["id"], "name": r["first_name"] or r["username"] or "Игрок",
                    "total_earned": r["total_earned"], "level": level_info(r["total_earned"])["level"],
                    "skin_image": skin_of(r["active_skin"])["image"]} for i, r in enumerate(rows)]
            rank = int(self.db.scalar(
                "SELECT COUNT(*) FROM players WHERE total_earned > ? OR (total_earned = ? AND id < ?)",
                (p["total_earned"], p["total_earned"], p["id"]), 0)) + 1
            total = int(self.db.scalar("SELECT COUNT(*) FROM players", (), 0))
            return {"top": top, "me": {"rank": rank, "total_earned": p["total_earned"], "id": p["id"]}, "players": total}

    def referrals(self, user: dict, bot_username: str) -> dict:
        with self.lock:
            t = now()
            p, _ = self._load(user, t)
            rows = self.db.fetchall(
                "SELECT first_name, username, total_earned, created_at FROM players WHERE referrer_id=? ORDER BY created_at DESC LIMIT 100",
                (p["id"],))
            link = f"https://t.me/{bot_username}?start=ref_{p['id']}" if bot_username else ""
            return {"link": link, "count": self._refs(p["id"]), "bonus_inviter": REF_BONUS_INVITER,
                    "bonus_friend": REF_BONUS_FRIEND,
                    "friends": [{"name": r["first_name"] or r["username"] or "Игрок", "total_earned": r["total_earned"]} for r in rows]}

    def register_referral(self, user: dict, referrer_id: int) -> bool:
        with self.lock:
            existing = self._get(int(user["id"]))
            if existing:
                self._refresh_profile(existing, user)
                self.db.commit()
                return False
            p = self._create(user, now(), referrer_id)
            self.db.commit()
            return p["referrer_id"] is not None

    # -------------------------------------------------- админка и миграция
    def admin_stats(self) -> dict:
        with self.lock:
            t = now()
            one = lambda q, *a: int(self.db.scalar(q, a, 0))
            return {
                "players": one("SELECT COUNT(*) FROM players"),
                "active_24h": one("SELECT COUNT(*) FROM players WHERE last_seen > ?", t - 86400),
                "new_24h": one("SELECT COUNT(*) FROM players WHERE created_at > ?", t - 86400),
                "total_taps": one("SELECT SUM(taps) FROM players"),
                "total_earned": one("SELECT SUM(total_earned) FROM players"),
                "total_balance": one("SELECT SUM(balance) FROM players"),
                "referrals": one("SELECT COUNT(*) FROM players WHERE referrer_id IS NOT NULL"),
                "skins_unlocked": one("SELECT COUNT(*) FROM skins WHERE skin_id != 'main' AND skin_id != 'lvl1'"),
                "stars_earned": one("SELECT SUM(stars) FROM star_purchases"),
                "star_purchases": one("SELECT COUNT(*) FROM star_purchases"),
                "sponsor_tasks": one("SELECT COUNT(*) FROM sponsor_tasks WHERE active = 1"),
            }

    def _find(self, target) -> dict:
        raw = str(target if target is not None else "").strip()
        if not raw:
            raise GameError("Укажи ID или @username игрока")
        p = None
        if raw.lstrip("-").isdigit():
            p = self._get(int(raw))
        if p is None:
            name = raw.lstrip("@").lower()
            row = self.db.fetchone(
                "SELECT id FROM players WHERE lower(username)=? ORDER BY last_seen DESC LIMIT 1",
                (name,),
            )
            p = self._get(row["id"]) if row else None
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
            self._save(p)
            self.db.commit()
            return self._admin_row(p)

    def admin_reset_energy(self, target) -> dict:
        with self.lock:
            p = self._find(target)
            self._settle(p, now())
            p["energy"] = float(max_energy(p))
            p["energy_ts"] = now()
            self._save(p)
            self.db.commit()
            return self._admin_row(p)

    def admin_set_level(self, target, level: int) -> dict:
        level = int(level)
        if not 1 <= level <= MAX_LEVEL:
            raise GameError(f"Уровень должен быть от 1 до {MAX_LEVEL}")
        with self.lock:
            p = self._find(target)
            p["total_earned"] = LEVELS[level - 1][0]
            higher = [s["id"] for s in SKINS if s["min_level"] > level]
            if higher:
                self.db.execute(
                    "DELETE FROM skins WHERE player_id=? AND skin_id IN (%s)" % ",".join("?" * len(higher)),
                    [p["id"]] + higher,
                )
            self._sync_evolution(p)
            if skin_of(p["active_skin"])["min_level"] > level:
                p["active_skin"] = stage_for_level(level)["id"]
            self._save(p)
            self.db.commit()
            return self._admin_row(p)

    ADMIN_SORTS = {
        "newest": "created_at DESC, id DESC",
        "active": "last_seen DESC, id DESC",
        "top": "total_earned DESC, balance DESC, id ASC",
    }

    def admin_players(self, query: str = "", limit: int = 100, offset: int = 0, sort: str = "newest") -> dict:
        """Список игроков для админки: сортировка, пагинация и поиск по @username/имени/ID."""
        with self.lock:
            try:
                limit = int(limit)
            except (TypeError, ValueError):
                limit = 100
            try:
                offset = int(offset)
            except (TypeError, ValueError):
                offset = 0
            limit = max(1, min(limit, 1000))
            offset = max(0, offset)
            sort = (sort or "newest").strip().lower()
            if sort not in self.ADMIN_SORTS:
                sort = "newest"
            order = self.ADMIN_SORTS[sort]
            raw = (query or "").strip().lstrip("@").strip()
            q = raw.lower()
            where, params = "", []
            if q:
                like, raw_like = f"%{q}%", f"%{raw}%"
                # lower() в SQLite не трогает кириллицу, поэтому дополнительно сравниваем исходный регистр
                where = (" WHERE CAST(id AS TEXT)=? OR lower(COALESCE(username,'')) LIKE ?"
                         " OR lower(COALESCE(first_name,'')) LIKE ? OR COALESCE(username,'') LIKE ?"
                         " OR COALESCE(first_name,'') LIKE ?")
                params = [q, like, like, raw_like, raw_like]
            matched = int(self.db.scalar("SELECT COUNT(*) FROM players" + where, tuple(params), 0))
            rows = self.db.fetchall(
                "SELECT * FROM players" + where + f" ORDER BY {order} LIMIT ? OFFSET ?",
                tuple(params) + (limit, offset),
            )
            refs = {int(r["referrer_id"]): int(r["c"]) for r in self.db.fetchall(
                "SELECT referrer_id, COUNT(*) AS c FROM players WHERE referrer_id IS NOT NULL GROUP BY referrer_id")}
            total = int(self.db.scalar("SELECT COUNT(*) FROM players", (), 0))
            with_username = int(self.db.scalar(
                "SELECT COUNT(*) FROM players WHERE username IS NOT NULL AND username != ''", (), 0))
            players = []
            for r in rows:
                row = self._admin_row(r)
                row["first_name"] = r.get("first_name")
                row["last_name"] = r.get("last_name")
                row["referrals"] = refs.get(int(r["id"]), 0)
                row["referrer_id"] = r.get("referrer_id")
                players.append(row)
            return {
                "players": players,
                "total": matched,
                "total_players": total,
                "with_username": with_username,
                "has_more": offset + len(players) < matched,
                "offset": offset,
                "limit": limit,
                "sort": sort,
            }

    def admin_import_players(self, players: list[dict]) -> dict:
        """Идемпотентный импорт игроков из бэкапа без потери прогресса."""
        with self.lock:
            t = now()
            imported = 0
            updated = 0
            skipped = 0
            for raw in players:
                if not isinstance(raw, dict) or "id" not in raw:
                    skipped += 1
                    continue
                pid = int(raw["id"])
                first_name = raw.get("first_name") or raw.get("name") or "Игрок"
                username = raw.get("username")
                balance = int(raw.get("balance") or 0)
                total_earned = int(raw.get("total_earned") or 0)
                # Если передан level выше, чем соответствует total_earned — подтягиваем минимум
                req_lvl = raw.get("level")
                if req_lvl is not None:
                    lvl_idx = max(1, min(int(req_lvl), MAX_LEVEL)) - 1
                    total_earned = max(total_earned, LEVELS[lvl_idx][0])
                taps = int(raw.get("total_taps") if raw.get("total_taps") is not None else (raw.get("taps") or 0))
                if raw.get("energy_level") is not None:
                    energy_level = max(0, int(raw["energy_level"]))
                elif raw.get("max_energy") is not None:
                    energy_level = max(0, (int(raw["max_energy"]) - BASE_MAX_ENERGY) // ENERGY_PER_LEVEL)
                else:
                    energy_level = 0
                tap_level = max(0, int(raw.get("tap_level") or 0))
                regen_level = max(0, int(raw.get("regen_level") or 0))
                auto_level = max(0, int(raw.get("auto_level") or 0))
                upgrades_bought = max(
                    int(raw.get("upgrades_bought") or 0),
                    tap_level + energy_level + regen_level + auto_level,
                )
                mx_e = BASE_MAX_ENERGY + ENERGY_PER_LEVEL * energy_level
                energy = min(float(mx_e), float(raw.get("energy") if raw.get("energy") is not None else mx_e))
                created_at = float(raw.get("created_at") or t)
                last_seen = float(raw.get("last_seen") or t)
                energy_ts = float(raw.get("energy_ts") or last_seen)
                passive_ts = float(raw.get("passive_ts") or last_seen)
                last_tap_ts = float(raw.get("last_tap_ts") or (t - TAP_BUCKET / MAX_TAPS_PER_SEC))
                active_skin = raw.get("active_skin") if raw.get("active_skin") in SKIN_BY_ID else stage_for_level(level_info(total_earned)["level"])["id"]
                daily_streak = int(raw.get("daily_streak") or 0)
                last_daily = raw.get("last_daily")
                is_premium = 1 if raw.get("is_premium") else 0
                boost_mult = float(raw.get("boost_mult") or 1.0)
                boost_until = float(raw.get("boost_until") or 0.0)

                existing = self._get(pid)
                if existing is None:
                    self.db.execute(
                        "INSERT INTO players (id, username, first_name, is_premium, balance, total_earned, taps,"
                        " energy, energy_ts, tap_level, energy_level, regen_level, auto_level, passive_ts, last_tap_ts,"
                        " upgrades_bought, referrer_id, active_skin, daily_streak, last_daily, boost_mult, boost_until, created_at, last_seen)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (pid, username, first_name, is_premium, balance, total_earned, taps,
                         energy, energy_ts, tap_level, energy_level, regen_level, auto_level, passive_ts, last_tap_ts,
                         upgrades_bought, None, active_skin, daily_streak, last_daily, boost_mult, boost_until, created_at, last_seen),
                    )
                    p = self._get(pid)
                    self._sync_evolution(p)
                    if active_skin in self._owned_skins(pid):
                        p["active_skin"] = active_skin
                    self._save(p)
                    imported += 1
                else:
                    # Не затираем более свежий прогресс; обновляем только если импорт богаче
                    changed = False
                    if total_earned > existing["total_earned"]:
                        existing["total_earned"] = total_earned
                        changed = True
                    if balance > existing["balance"]:
                        existing["balance"] = balance
                        changed = True
                    if taps > existing["taps"]:
                        existing["taps"] = taps
                        changed = True
                    if energy_level > existing["energy_level"]:
                        existing["energy_level"] = energy_level
                        changed = True
                    if tap_level > existing["tap_level"]:
                        existing["tap_level"] = tap_level
                        changed = True
                    if regen_level > existing["regen_level"]:
                        existing["regen_level"] = regen_level
                        changed = True
                    if auto_level > existing["auto_level"]:
                        existing["auto_level"] = auto_level
                        changed = True
                    if changed:
                        self._sync_evolution(existing)
                        self._save(existing)
                        updated += 1
                    else:
                        skipped += 1
            self.db.commit()
            total = int(self.db.scalar("SELECT COUNT(*) FROM players", (), 0))
            return {"imported": imported, "updated": updated, "skipped": skipped, "total": total}
