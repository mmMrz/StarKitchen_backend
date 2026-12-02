"""SQLite 连接、建表、迁移与首次种子数据。

数据文件与上传图片都放在 backend/data/ 下，运行时生成，不进 Git。
账户固定两条：厨师（张燕枭）与客户（张晶），余额存在 accounts.stars。
"""
from __future__ import annotations

import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("ORDERMENU_DATA_DIR", str(BASE_DIR / "data")))
UPLOAD_DIR = DATA_DIR / "uploads"
SEED_DIR = BASE_DIR / "seed-images"
DB_PATH = DATA_DIR / "dishes.db"

ORDER_STATUSES = ("pending", "accepted", "done", "cancelled")
REQUEST_STATUSES = ("pending", "approved", "rejected")

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    role        TEXT NOT NULL UNIQUE CHECK (role IN ('chef', 'customer')),
    name        TEXT NOT NULL,
    stars       INTEGER NOT NULL DEFAULT 0 CHECK (stars >= 0),
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dishes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    image_url    TEXT NOT NULL,
    price_stars  INTEGER NOT NULL CHECK (price_stars BETWEEN 1 AND 5),
    available    INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id  INTEGER NOT NULL REFERENCES accounts(id),
    created_at   TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'accepted', 'done', 'cancelled')),
    total_stars  INTEGER NOT NULL,
    items        TEXT NOT NULL,
    accepted_at  TEXT,
    done_at      TEXT
);

CREATE TABLE IF NOT EXISTS star_requests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL REFERENCES accounts(id),
    amount      INTEGER NOT NULL DEFAULT 1 CHECK (amount > 0),
    status      TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at  TEXT NOT NULL,
    decided_at  TEXT
);
"""

# 固定账户：role、姓名、初始星星。客户 20 颗起步，厨师从 0 开始靠完成订单进账。
SEED_ACCOUNTS = [
    ("chef", "张燕枭", 0),
    ("customer", "张晶", 20),
]

# 首次启动内置菜品：名字、种子图片、默认定价（星星数，1-5）。
SEED_DISHES = [
    ("红烧牛肉", "seed-braised-beef.jpg", 3),
    ("番茄炖牛腩", "seed-tomato-beef.jpg", 4),
    ("炒白菜", "seed-fried-cabbage.jpg", 1),
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def change_stars(conn: sqlite3.Connection, account_id: int, delta: int) -> bool:
    """原子改余额；扣到负数时返回 False，余额不动。"""
    if delta >= 0:
        cur = conn.execute(
            "UPDATE accounts SET stars = stars + ? WHERE id = ?",
            (delta, account_id),
        )
        return cur.rowcount > 0
    cur = conn.execute(
        "UPDATE accounts SET stars = stars + ? WHERE id = ? AND stars >= ?",
        (delta, account_id, -delta),
    )
    return cur.rowcount > 0


def _backup_db() -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = DATA_DIR / f"dishes.db.bak-{stamp}"
    shutil.copy2(DB_PATH, target)
    return target


def _migrate_orders(conn: sqlite3.Connection, customer_id: int) -> None:
    """把旧版两态订单表升级成四态并补 customer_id。

    旧库有数据时先整库备份，再重建表；任何一步失败都回滚，旧表原样保留。
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'orders'"
    ).fetchone()
    if row is None:
        return

    sql = row["sql"] or ""
    columns = {
        r["name"] for r in conn.execute("PRAGMA table_info(orders)").fetchall()
    }
    needs_rebuild = "accepted" not in sql or "customer_id" not in columns
    if not needs_rebuild:
        return

    _backup_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ALTER TABLE orders RENAME TO orders_legacy")
        conn.execute(
            """
            CREATE TABLE orders (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id  INTEGER NOT NULL REFERENCES accounts(id),
                created_at   TEXT NOT NULL,
                status       TEXT NOT NULL DEFAULT 'pending'
                             CHECK (status IN ('pending', 'accepted', 'done', 'cancelled')),
                total_stars  INTEGER NOT NULL,
                items        TEXT NOT NULL,
                accepted_at  TEXT,
                done_at      TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO orders (id, customer_id, created_at, status, total_stars, items)
            SELECT id, ?, created_at,
                   CASE status
                       WHEN 'done' THEN 'done'
                       WHEN 'cancelled' THEN 'cancelled'
                       ELSE 'pending'
                   END,
                   total_stars, items
            FROM orders_legacy
            """,
            (customer_id,),
        )
        conn.execute("DROP TABLE orders_legacy")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _ensure_order_time_columns(conn: sqlite3.Connection) -> None:
    """给老订单表补 accepted_at / done_at 两列。

    SQLite 支持直接 ADD COLUMN，不用重建整表，也就不动已有数据。
    改表前先整库备份，失败不提交、旧表原样保留。
    """
    columns = {
        r["name"] for r in conn.execute("PRAGMA table_info(orders)").fetchall()
    }
    missing = [c for c in ("accepted_at", "done_at") if c not in columns]
    if not missing:
        return

    _backup_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        for column in missing:
            conn.execute(f"ALTER TABLE orders ADD COLUMN {column} TEXT")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(SCHEMA)

        for role, name, stars in SEED_ACCOUNTS:
            conn.execute(
                "INSERT OR IGNORE INTO accounts (role, name, stars, created_at)"
                " VALUES (?, ?, ?, ?)",
                (role, name, stars, now_iso()),
            )
        conn.commit()

        customer = conn.execute(
            "SELECT id FROM accounts WHERE role = 'customer'"
        ).fetchone()
        assert customer is not None, "客户账户播种失败"
        _migrate_orders(conn, customer["id"])
        _ensure_order_time_columns(conn)

        row = conn.execute("SELECT COUNT(*) AS n FROM dishes").fetchone()
        if row["n"] == 0:
            for name, filename, price in SEED_DISHES:
                source = SEED_DIR / filename.replace("seed-", "")
                target = UPLOAD_DIR / filename
                if source.exists() and not target.exists():
                    shutil.copy2(source, target)
                conn.execute(
                    "INSERT INTO dishes (name, image_url, price_stars, available, created_at)"
                    " VALUES (?, ?, ?, 1, ?)",
                    (name, f"/uploads/{filename}", price, now_iso()),
                )
            conn.commit()
    finally:
        conn.close()
