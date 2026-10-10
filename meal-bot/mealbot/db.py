import json
import sqlite3
from datetime import date, datetime, timezone

from . import foods

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    user_id        INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    sex            TEXT NOT NULL,
    age            INTEGER NOT NULL,
    height_cm      REAL NOT NULL,
    weight_kg      REAL NOT NULL,
    activity       TEXT NOT NULL,
    goal           TEXT NOT NULL,
    deficit        INTEGER NOT NULL,
    bmr            INTEGER NOT NULL,
    tdee           INTEGER NOT NULL,
    kcal_target    INTEGER NOT NULL,
    protein_g      INTEGER NOT NULL,
    carbs_g        INTEGER NOT NULL,
    fat_g          INTEGER NOT NULL,
    custom_targets INTEGER NOT NULL DEFAULT 0,
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_members (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS meals (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,
    chat_id        INTEGER NOT NULL,
    day            TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    user_text      TEXT,
    photo_file_id  TEXT,
    meal_name      TEXT NOT NULL,
    items_json     TEXT NOT NULL,
    kcal           REAL NOT NULL,
    protein_g      REAL NOT NULL,
    carbs_g        REAL NOT NULL,
    fat_g          REAL NOT NULL,
    bot_message_id INTEGER
);
CREATE INDEX IF NOT EXISTS meals_user_day ON meals (user_id, day);
CREATE INDEX IF NOT EXISTS meals_msg ON meals (chat_id, bot_message_id);

CREATE TABLE IF NOT EXISTS exercise (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    day        TEXT NOT NULL,
    kcal       REAL NOT NULL,
    note       TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS custom_foods (
    key        TEXT PRIMARY KEY,
    serving_g  REAL NOT NULL,
    unit       TEXT NOT NULL,
    kcal       REAL NOT NULL,
    protein_g  REAL NOT NULL,
    carbs_g    REAL NOT NULL,
    fat_g      REAL NOT NULL,
    added_by   INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS weights (
    user_id   INTEGER NOT NULL,
    day       TEXT NOT NULL,
    weight_kg REAL NOT NULL,
    PRIMARY KEY (user_id, day)
);
"""

PROFILE_FIELDS = (
    "name", "sex", "age", "height_cm", "weight_kg", "activity", "goal", "deficit",
    "bmr", "tdee", "kcal_target", "protein_g", "carbs_g", "fat_g", "custom_targets",
)


class DB:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---- profiles -------------------------------------------------------
    def upsert_profile(self, user_id: int, **fields) -> None:
        fields = {k: fields[k] for k in PROFILE_FIELDS if k in fields}
        fields["updated_at"] = datetime.now(timezone.utc).isoformat()
        existing = self.get_profile(user_id)
        if existing:
            sets = ", ".join(f"{k} = ?" for k in fields)
            self.conn.execute(
                f"UPDATE profiles SET {sets} WHERE user_id = ?", (*fields.values(), user_id)
            )
        else:
            cols = ", ".join(["user_id", *fields])
            marks = ", ".join("?" * (len(fields) + 1))
            self.conn.execute(
                f"INSERT INTO profiles ({cols}) VALUES ({marks})", (user_id, *fields.values())
            )
        self.conn.commit()

    def get_profile(self, user_id: int):
        return self.conn.execute("SELECT * FROM profiles WHERE user_id = ?", (user_id,)).fetchone()

    # ---- chats ----------------------------------------------------------
    def add_chat_member(self, chat_id: int, user_id: int) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO chat_members (chat_id, user_id) VALUES (?, ?)", (chat_id, user_id)
        )
        self.conn.commit()

    def group_chats(self) -> list[int]:
        # Negative IDs are groups; private chats are not sent the nightly summary.
        rows = self.conn.execute("SELECT DISTINCT chat_id FROM chat_members WHERE chat_id < 0")
        return [r["chat_id"] for r in rows]

    def chat_profiles(self, chat_id: int) -> list:
        return self.conn.execute(
            """SELECT p.* FROM profiles p JOIN chat_members m ON m.user_id = p.user_id
               WHERE m.chat_id = ? ORDER BY p.name""",
            (chat_id,),
        ).fetchall()

    # ---- meals ----------------------------------------------------------
    def add_meal(self, *, user_id, chat_id, day: date, user_text, photo_file_id, items) -> int:
        cur = self.conn.execute(
            """INSERT INTO meals (user_id, chat_id, day, created_at, user_text, photo_file_id,
                   meal_name, items_json, kcal, protein_g, carbs_g, fat_g)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                user_id, chat_id, day.isoformat(), datetime.now(timezone.utc).isoformat(),
                user_text, photo_file_id, *self._item_cols(items),
            ),
        )
        self.conn.commit()
        return cur.lastrowid

    def update_meal_items(self, meal_id: int, items, user_text: str) -> None:
        self.conn.execute(
            """UPDATE meals SET meal_name = ?, items_json = ?, kcal = ?, protein_g = ?,
                   carbs_g = ?, fat_g = ?, user_text = ?
               WHERE id = ?""",
            (*self._item_cols(items), user_text, meal_id),
        )
        self.conn.commit()

    @staticmethod
    def _item_cols(items):
        t = foods.total(items)
        return (
            foods.meal_name(items), json.dumps([i.to_dict() for i in items]),
            t["kcal"], t["protein_g"], t["carbs_g"], t["fat_g"],
        )

    @staticmethod
    def meal_items(row) -> list:
        return [foods.Item(**d) for d in json.loads(row["items_json"])]

    def set_meal_message(self, meal_id: int, message_id: int) -> None:
        self.conn.execute("UPDATE meals SET bot_message_id = ? WHERE id = ?", (message_id, meal_id))
        self.conn.commit()

    def meal_by_message(self, chat_id: int, message_id: int):
        return self.conn.execute(
            "SELECT * FROM meals WHERE chat_id = ? AND bot_message_id = ?", (chat_id, message_id)
        ).fetchone()

    def delete_last_meal(self, user_id: int, day: date):
        row = self.conn.execute(
            "SELECT * FROM meals WHERE user_id = ? AND day = ? ORDER BY id DESC LIMIT 1",
            (user_id, day.isoformat()),
        ).fetchone()
        if row:
            self.conn.execute("DELETE FROM meals WHERE id = ?", (row["id"],))
            self.conn.commit()
        return row

    def meals_for_day(self, user_id: int, day: date) -> list:
        return self.conn.execute(
            "SELECT * FROM meals WHERE user_id = ? AND day = ? ORDER BY id",
            (user_id, day.isoformat()),
        ).fetchall()

    def day_totals(self, user_id: int, day: date) -> dict:
        row = self.conn.execute(
            """SELECT COALESCE(SUM(kcal),0) kcal, COALESCE(SUM(protein_g),0) protein_g,
                      COALESCE(SUM(carbs_g),0) carbs_g, COALESCE(SUM(fat_g),0) fat_g,
                      COUNT(*) n
               FROM meals WHERE user_id = ? AND day = ?""",
            (user_id, day.isoformat()),
        ).fetchone()
        return dict(row)

    # ---- exercise / weight ---------------------------------------------
    def add_exercise(self, user_id: int, day: date, kcal: float, note: str | None) -> None:
        self.conn.execute(
            "INSERT INTO exercise (user_id, day, kcal, note, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, day.isoformat(), kcal, note, datetime.now(timezone.utc).isoformat()),
        )
        self.conn.commit()

    def exercise_for_day(self, user_id: int, day: date) -> float:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(kcal),0) k FROM exercise WHERE user_id = ? AND day = ?",
            (user_id, day.isoformat()),
        ).fetchone()
        return row["k"]

    def log_weight(self, user_id: int, day: date, weight_kg: float) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO weights (user_id, day, weight_kg) VALUES (?, ?, ?)",
            (user_id, day.isoformat(), weight_kg),
        )
        self.conn.commit()

    def add_custom_food(self, food, added_by: int) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO custom_foods
                   (key, serving_g, unit, kcal, protein_g, carbs_g, fat_g, added_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                food.key, food.serving_g, food.unit, food.kcal, food.protein_g, food.carbs_g,
                food.fat_g, added_by, datetime.now(timezone.utc).isoformat(),
            ),
        )
        self.conn.commit()

    def custom_foods(self) -> list:
        return [
            foods.Food(r["key"], [r["key"]], r["serving_g"], r["unit"], r["kcal"],
                       r["protein_g"], r["carbs_g"], r["fat_g"])
            for r in self.conn.execute("SELECT * FROM custom_foods ORDER BY created_at")
        ]

    def first_weight(self, user_id: int):
        return self.conn.execute(
            "SELECT * FROM weights WHERE user_id = ? ORDER BY day LIMIT 1", (user_id,)
        ).fetchone()
