# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def data_dir() -> Path:
    """数据目录每次调用都按当前环境变量解析（测试可逐用例切换 SILKREEL_DATA）。"""
    return Path(os.environ.get("SILKREEL_DATA") or "/data")


def db_path() -> Path:
    return data_dir() / "silkreel.sqlite3"


# 向后兼容的模块级常量（导入期快照；新代码请使用 db_path()/connect()）。
DATA = data_dir()
DB_PATH = db_path()

SCHEMA = """
CREATE TABLE IF NOT EXISTS cocoon_intake(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  intake_no TEXT NOT NULL,
  yard TEXT NOT NULL,
  kg REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cook_batch(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cook_no TEXT NOT NULL,
  intake_no TEXT NOT NULL,
  pot_c REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS brushing_desk(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  brush_no TEXT NOT NULL,
  cook_no TEXT NOT NULL,
  ends_n REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS denier_test(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  denier_no TEXT NOT NULL,
  brush_no TEXT NOT NULL,
  cook_no TEXT,
  denier REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS drop_end(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  drop_no TEXT NOT NULL,
  brush_no TEXT NOT NULL,
  breaks_n REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS splice_desk(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  splice_no TEXT NOT NULL,
  brush_no TEXT NOT NULL,
  joints REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS small_reel(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  reel_no TEXT NOT NULL,
  brush_no TEXT NOT NULL,
  hank_m REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS qc_tag(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tag_no TEXT NOT NULL,
  reel_no TEXT NOT NULL,
  tag_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    # 并发抢登记时让写锁等待而不是立刻 SQLITE_BUSY（配合 BEGIN IMMEDIATE 串行化）。
    conn.execute("PRAGMA busy_timeout=8000")
    return conn


def _migrate_and_gates(conn: sqlite3.Connection) -> None:
    """历史库补列 + 钉死主边门闩。

    - denier_test 增列 cook_no：目标边可直接按煮茧批次联查；
    - brushing_desk.cook_no 唯一索引：同批并发登记只许一路成功的 DB 硬门闩；
      若旧缺陷库已存在同 cook_no 双主行，保留最早一行、清掉其重复主行与
      关联边后再建索引（这些重复行正是本次缺陷要消灭的脏态）。
    """
    denier_cols = {r["name"] for r in conn.execute("PRAGMA table_info(denier_test)").fetchall()}
    if "cook_no" not in denier_cols:
        conn.execute("ALTER TABLE denier_test ADD COLUMN cook_no TEXT")

    dup_cooks = conn.execute(
        "SELECT cook_no, MIN(id) AS keep_id FROM brushing_desk "
        "WHERE cook_no IS NOT NULL AND cook_no <> '' "
        "GROUP BY cook_no HAVING COUNT(*) > 1"
    ).fetchall()
    for dup in dup_cooks:
        conn.execute(
            "DELETE FROM denier_test WHERE brush_no IN ("
            "SELECT brush_no FROM brushing_desk WHERE cook_no=? AND id<>?)",
            (dup["cook_no"], dup["keep_id"]),
        )
        conn.execute(
            "DELETE FROM brushing_desk WHERE cook_no=? AND id<>?",
            (dup["cook_no"], dup["keep_id"]),
        )

    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_brushing_desk_cook_no "
        "ON brushing_desk(cook_no)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_brushing_desk_brush_no "
        "ON brushing_desk(brush_no)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_denier_test_brush_no "
        "ON denier_test(brush_no)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_denier_test_cook_no "
        "ON denier_test(cook_no)"
    )


def ensure_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        _migrate_and_gates(conn)
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()
