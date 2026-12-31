"""Koneksi & skema SQLite untuk layanan FinFamily Agent."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    email TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('kepala', 'pasangan', 'anak')),
    space_id TEXT NOT NULL,
    allowance INTEGER NOT NULL DEFAULT 0 CHECK (allowance >= 0)
);

CREATE TABLE IF NOT EXISTS finance_setups (
    space_id TEXT PRIMARY KEY,
    gaji INTEGER NOT NULL DEFAULT 0,
    kebutuhan INTEGER NOT NULL DEFAULT 0,
    cicilan INTEGER NOT NULL DEFAULT 0,
    tabungan INTEGER NOT NULL DEFAULT 0,
    tagihan_lain INTEGER NOT NULL DEFAULT 0,
    sekunder_percent INTEGER NOT NULL DEFAULT 70
);

CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    space_id TEXT NOT NULL,
    goal TEXT NOT NULL,
    name TEXT NOT NULL,
    target_amount INTEGER NOT NULL CHECK (target_amount > 0),
    years INTEGER NOT NULL CHECK (years > 0),
    start_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plan_deposits (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
    amount INTEGER NOT NULL CHECK (amount > 0),
    date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    space_id TEXT NOT NULL,
    member_email TEXT NOT NULL,
    name TEXT NOT NULL,
    amount INTEGER NOT NULL CHECK (amount > 0),
    kategori TEXT NOT NULL CHECK (kategori IN ('primer', 'sekunder', 'tersier')),
    is_personal INTEGER NOT NULL DEFAULT 0 CHECK (is_personal IN (0, 1)),
    date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tx_space_date ON transactions(space_id, date);

CREATE TABLE IF NOT EXISTS incomes (
    id TEXT PRIMARY KEY,
    space_id TEXT NOT NULL,
    member_email TEXT NOT NULL,
    name TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('gaji', 'freelance', 'bonus', 'beasiswa', 'lainnya')),
    amount INTEGER NOT NULL CHECK (amount > 0),
    spending_allocation INTEGER NOT NULL CHECK (spending_allocation >= 0),
    date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_income_space_date ON incomes(space_id, date);

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    user_email TEXT NOT NULL,
    space_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
    payload TEXT NOT NULL,
    summary TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    decision_note TEXT,
    result_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_approval_thread ON approvals(thread_id, status);

CREATE TABLE IF NOT EXISTS threads (
    thread_id TEXT PRIMARY KEY,
    user_email TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL REFERENCES threads(thread_id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(thread_id, id);

CREATE TABLE IF NOT EXISTS usage_daily (
    user_email TEXT NOT NULL,
    day TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_email, day)
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    event TEXT NOT NULL,
    detail TEXT NOT NULL,
    thread_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS faults (
    service_name TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Buka koneksi baru (autocommit; transaksi diatur manual lewat helper)."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str | Path) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Transaksi tulis aman (BEGIN IMMEDIATE ... COMMIT/ROLLBACK)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
