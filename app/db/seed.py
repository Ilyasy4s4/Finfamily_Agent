"""Seed data demo FinFamily (angka sama dengan fixture aplikasi Flutter).

Fixture utama (ruang `ilyas`, bulan berjalan):
- Gaji 8.000.000; kebutuhan 4.000.000; cicilan 1.500.000 -> sisa awal 2.500.000.
- Plan: Kuliah Anak 350.000 + Dana Darurat 400.000 + Liburan Keluarga 250.000
  = alokasi 1.000.000 -> batas belanja 1.500.000.
- Pengeluaran keluarga: Primer 2.400.000; Sekunder 650.000; Tersier 400.000
  -> terpakai batas 1.050.000, sisa uang bebas belanja 450.000.
- Anak (Andi, gusti@gmail.com): jatah 1.000.000; pengeluaran pribadi
  Primer 422.000 + Sekunder 28.000 = 450.000 -> sisa jatah 550.000.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from app.config import get_settings
from app.db.database import connect, init_db, transaction

USERS = [
    ("ilyas@example.com", "Ilyas", "kepala", "ilyas", 0),
    ("siti.santoso@example.com", "Siti Santoso", "pasangan", "ilyas", 0),
    ("gusti@gmail.com", "Andi Santoso", "anak", "ilyas", 1_000_000),
]

# (id, name, amount, kategori, days_ago, author_email, is_personal)
SEED_TRANSACTIONS = [
    ("a4", "Transport kampus", 312_000, "primer", 3, "gusti@gmail.com", 1),
    ("a3", "Buku kuliah", 85_000, "primer", 2, "gusti@gmail.com", 1),
    ("a2", "Boba", 28_000, "sekunder", 1, "gusti@gmail.com", 1),
    ("a1", "Makan siang", 25_000, "primer", 0, "gusti@gmail.com", 1),
    ("t10", "Bensin", 400_000, "primer", 9, "ilyas@example.com", 0),
    ("t9", "Jajan anak", 198_000, "sekunder", 8, "siti.santoso@example.com", 0),
    ("t8", "Parfum", 400_000, "tersier", 7, "siti.santoso@example.com", 0),
    ("t7", "Transportasi", 515_000, "primer", 6, "ilyas@example.com", 0),
    ("t6", "Langganan streaming", 54_000, "sekunder", 5, "siti.santoso@example.com", 0),
    ("t5", "Makan di luar", 350_000, "sekunder", 4, "ilyas@example.com", 0),
    ("t4", "Belanja bulanan", 1_100_000, "primer", 3, "siti.santoso@example.com", 0),
    ("t3", "Token listrik", 200_000, "primer", 2, "siti.santoso@example.com", 0),
    ("t2", "Kopi kafe", 48_000, "sekunder", 1, "ilyas@example.com", 0),
    ("t1", "Beras dan minyak", 185_000, "primer", 0, "siti.santoso@example.com", 0),
]

# (id, goal, name, target_amount, years, months_ago_start, deposit_count, deposit_amount)
SEED_PLANS = [
    ("p1", "pendidikan", "Kuliah Anak", 38_000_000, 10, 40, 40, 250_000),
    ("p2", "darurat", "Dana Darurat", 18_000_000, 2, 6, 6, 1_800_000),
    ("p3", "liburan", "Liburan Keluarga", 9_000_000, 1, 6, 6, 1_250_000),
]

FAULT_SERVICES = ["finance_db"]


def months_ago(base: date, months: int) -> date:
    """Tanggal 1 pada N bulan sebelum bulan `base`."""
    total = base.year * 12 + (base.month - 1) - months
    return date(total // 12, total % 12 + 1, 1)


def _seed_day(today: date, days_ago: int) -> date:
    return date(today.year, today.month, max(1, today.day - days_ago))


def seed_db(db_path: str | Path | None = None, today: date | None = None, force: bool = False) -> None:
    path = Path(db_path) if db_path is not None else get_settings().db_full_path
    init_db(path)
    today = today or date.today()

    conn = connect(path)
    try:
        existing = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        if existing and not force:
            return
        with transaction(conn):
            if force:
                for table in (
                    "messages", "threads", "approvals", "usage_daily", "audit_logs",
                    "plan_deposits", "plans", "transactions", "incomes",
                    "finance_setups", "users", "faults",
                ):
                    conn.execute(f"DELETE FROM {table}")

            conn.executemany(
                "INSERT INTO users (email, name, role, space_id, allowance) VALUES (?, ?, ?, ?, ?)",
                USERS,
            )
            conn.execute(
                "INSERT INTO finance_setups (space_id, gaji, kebutuhan, cicilan, tabungan, tagihan_lain, sekunder_percent) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("ilyas", 8_000_000, 4_000_000, 1_500_000, 0, 0, 70),
            )

            for pid, goal, name, target, years, start_ago, dep_count, dep_amount in SEED_PLANS:
                start = months_ago(today, start_ago)
                conn.execute(
                    "INSERT INTO plans (id, space_id, goal, name, target_amount, years, start_date) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (pid, "ilyas", goal, name, target, years, start.isoformat()),
                )
                for i in range(dep_count):
                    dep_date = months_ago(today, dep_count - i)
                    conn.execute(
                        "INSERT INTO plan_deposits (id, plan_id, amount, date, note) VALUES (?, ?, ?, ?, ?)",
                        (f"{pid}-{i}", pid, dep_amount, dep_date.isoformat(), "Setoran bulanan"),
                    )

            for idx, (tid, name, amount, kategori, ago, author, is_personal) in enumerate(SEED_TRANSACTIONS):
                tx_date = _seed_day(today, ago).isoformat()
                conn.execute(
                    "INSERT INTO transactions (id, space_id, member_email, name, amount, kategori, is_personal, date, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (tid, "ilyas", author, name, amount, kategori, is_personal, tx_date, f"{tx_date}T08:{idx:02d}:00"),
                )

            for service_name in FAULT_SERVICES:
                conn.execute("INSERT INTO faults (service_name, enabled) VALUES (?, 0)", (service_name,))

            conn.execute(
                "INSERT INTO audit_logs (actor, event, detail, thread_id, created_at) VALUES (?, ?, ?, ?, ?)",
                ("system", "seed_demo", '{"space_id": "ilyas"}', None, f"{today.isoformat()}T00:00:00"),
            )
    finally:
        conn.close()
