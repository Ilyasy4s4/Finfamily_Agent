"""Lapisan bisnis FinFamily Agent (SQLite).

Semua angka keuangan dihitung di sini; LLM tidak pernah mengarang angka.
Aturan utama disamakan dengan aplikasi Flutter:
- Keluarga (Kepala/Pasangan): sisa uang bebas belanja = batas belanja - (Sekunder + Tersier).
- Anak: sisa jatah = jatah bulanan - pengeluaran pribadi (semua kategori).
- Semua penulisan data lewat approval HITL (`propose_transaction` -> `resolve_approval`).
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator

from app.agent.guardrails import evaluate_transaction_guardrail
from app.config import Settings, get_settings
from app.db.database import connect, init_db, transaction
from app.db.seed import seed_db
from app.domain.money import format_date_short, format_rupiah, month_name
from app.domain.rules import (
    KATEGORI,
    KATEGORI_LABELS,
    SUMBER_LABELS,
    SUMBER_PEMASUKAN,
    classify_income_source,
    classify_item_name,
)
from app.domain.tips import search_tips

ROLE_LABELS = {"kepala": "Kepala Keluarga", "pasangan": "Pasangan", "anak": "Anak"}


class BusinessRuleError(Exception):
    """Pelanggaran aturan bisnis yang aman ditampilkan ke pengguna."""

    def __init__(self, message: str, code: str = "BUSINESS_RULE"):
        super().__init__(message)
        self.message = message
        self.code = code


class NotFoundError(BusinessRuleError):
    def __init__(self, message: str):
        super().__init__(message, code="NOT_FOUND")


class ServiceUnavailableError(Exception):
    """Gangguan layanan sementara (dipakai untuk skenario fault/retry)."""


def _now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _card(
    title: str,
    value: str,
    rows: list[tuple[str, str]] | None = None,
    footnote: str | None = None,
) -> dict[str, Any]:
    """Kartu data terstruktur; bentuknya sama dengan ChatDataCard Flutter."""
    return {
        "title": title,
        "value": value,
        "rows": [{"label": label, "value": value_} for label, value_ in (rows or [])],
        "footnote": footnote,
    }


def _parse_month(bulan: str | None, today: date) -> date:
    if not bulan:
        return date(today.year, today.month, 1)
    try:
        y, m = bulan.split("-")
        return date(int(y), int(m), 1)
    except (ValueError, AttributeError):
        raise BusinessRuleError("Format bulan harus YYYY-MM, contoh 2026-12.", code="VALIDATION")


class FinanceService:
    def __init__(self, db_path: str | Path | None = None, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.db_path = Path(db_path) if db_path is not None else self.settings.db_full_path
        init_db(self.db_path)

    # ------------------------------------------------------------------ koneksi
    def _connect(self) -> sqlite3.Connection:
        return connect(self.db_path)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")
        finally:
            conn.close()

    @staticmethod
    def _audit(
        conn: sqlite3.Connection,
        actor: str,
        event: str,
        detail: Any,
        thread_id: str | None = None,
    ) -> None:
        conn.execute(
            "INSERT INTO audit_logs (actor, event, detail, thread_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (actor, event, json.dumps(detail, ensure_ascii=False, default=str), thread_id, _now_iso()),
        )

    def log_audit(self, actor: str, event: str, detail: Any, thread_id: str | None = None) -> None:
        conn = self._connect()
        try:
            with transaction(conn):
                self._audit(conn, actor, event, detail, thread_id)
        finally:
            conn.close()

    # ------------------------------------------------------------------ fault
    def _check_fault(self) -> None:
        if self.is_fault_on("finance_db"):
            raise ServiceUnavailableError("Layanan data keuangan sedang mengalami gangguan sementara.")

    def is_fault_on(self, service_name: str) -> bool:
        conn = self._connect()
        try:
            row = conn.execute("SELECT enabled FROM faults WHERE service_name = ?", (service_name,)).fetchone()
            return bool(row and row["enabled"])
        finally:
            conn.close()

    def list_faults(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            return [
                {"service_name": r["service_name"], "enabled": bool(r["enabled"])}
                for r in conn.execute("SELECT * FROM faults ORDER BY service_name").fetchall()
            ]
        finally:
            conn.close()

    def set_fault(self, service_name: str, enabled: bool) -> dict[str, Any]:
        conn = self._connect()
        try:
            with transaction(conn):
                row = conn.execute("SELECT 1 FROM faults WHERE service_name = ?", (service_name,)).fetchone()
                if row is None:
                    raise NotFoundError(f"Layanan fault '{service_name}' tidak dikenal.")
                conn.execute("UPDATE faults SET enabled = ? WHERE service_name = ?", (1 if enabled else 0, service_name))
                self._audit(conn, "control-tower", "fault_toggle", {"service_name": service_name, "enabled": enabled})
            return {"service_name": service_name, "enabled": enabled}
        finally:
            conn.close()

    # ------------------------------------------------------------------ users
    def get_user(self, email: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM users WHERE email = ?", ((email or "").strip().lower(),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def require_user(self, email: str) -> dict[str, Any]:
        user = self.get_user(email)
        if user is None:
            raise NotFoundError(f"Pengguna '{email}' tidak ditemukan.")
        return user

    def list_users(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM users ORDER BY email").fetchall()]
        finally:
            conn.close()

    # ------------------------------------------------------------------ plan
    def _plan_view(self, conn: sqlite3.Connection, plan: sqlite3.Row | dict, as_of: date) -> dict[str, Any]:
        saved = int(
            conn.execute("SELECT COALESCE(SUM(amount), 0) AS s FROM plan_deposits WHERE plan_id = ?", (plan["id"],)).fetchone()["s"]
        )
        target = int(plan["target_amount"])
        years = int(plan["years"])
        remaining = max(0, target - saved)
        start = date.fromisoformat(plan["start_date"])
        deadline_idx = start.year * 12 + (start.month - 1) + years * 12
        deadline_year, deadline_month = deadline_idx // 12, deadline_idx % 12 + 1
        deadline = date(deadline_year, deadline_month, 1)
        months_left = max(0, (deadline.year - as_of.year) * 12 + (deadline.month - as_of.month))
        months = max(1, months_left)
        monthly_need = 0 if remaining <= 0 else (remaining * 2 + months) // (months * 2)
        progress = 0.0 if target <= 0 else min(1.0, saved / target)
        if saved >= target:
            status = "Tercapai"
        elif progress >= 0.9:
            status = "Hampir Tercapai"
        else:
            total_months = years * 12
            elapsed = min(max(total_months - months_left, 0), total_months)
            ideal = elapsed / total_months if total_months else 0.0
            status = "On Track" if progress >= ideal * 0.9 else "Butuh Akselerasi"
        return {
            "id": plan["id"],
            "space_id": plan["space_id"],
            "goal": plan["goal"],
            "name": plan["name"],
            "target_amount": target,
            "years": years,
            "start_date": plan["start_date"],
            "deadline": deadline.isoformat(),
            "saved": saved,
            "remaining": remaining,
            "monthly_need": monthly_need,
            "months_left": months_left,
            "progress": round(progress, 4),
            "status": status,
        }

    # ------------------------------------------------------------------ inti anggaran
    def balance_state(self, user: dict[str, Any], month_first: date, today: date) -> dict[str, Any]:
        """Hitung kondisi anggaran satu pengguna pada bulan `month_first`."""
        as_of = today if (month_first.year, month_first.month) == (today.year, today.month) else month_first
        month_key = month_first.strftime("%Y-%m")
        conn = self._connect()
        try:
            if user["role"] == "anak":
                used = int(
                    conn.execute(
                        "SELECT COALESCE(SUM(amount), 0) AS used FROM transactions "
                        "WHERE is_personal = 1 AND member_email = ? AND space_id = ? AND substr(date, 1, 7) = ?",
                        (user["email"], user["space_id"], month_key),
                    ).fetchone()["used"]
                )
                jatah = int(user["allowance"] or 0)
                return {
                    "role": "anak",
                    "scope": "pribadi",
                    "month": month_key,
                    "jatah": jatah,
                    "terpakai": used,
                    "sisa": jatah - used,
                }

            setup = conn.execute("SELECT * FROM finance_setups WHERE space_id = ?", (user["space_id"],)).fetchone()
            if setup is not None:
                base_sisa = int(setup["gaji"]) - (
                    int(setup["kebutuhan"]) + int(setup["cicilan"]) + int(setup["tabungan"]) + int(setup["tagihan_lain"])
                )
            else:
                base_sisa = 0
            extra = int(
                conn.execute(
                    "SELECT COALESCE(SUM(spending_allocation), 0) AS s FROM incomes "
                    "WHERE space_id = ? AND substr(date, 1, 7) = ?",
                    (user["space_id"], month_key),
                ).fetchone()["s"]
            )
            plan_rows = conn.execute("SELECT * FROM plans WHERE space_id = ?", (user["space_id"],)).fetchall()
            plan_allocation = sum(self._plan_view(conn, p, as_of)["monthly_need"] for p in plan_rows)
            used_limit = int(
                conn.execute(
                    "SELECT COALESCE(SUM(amount), 0) AS s FROM transactions WHERE space_id = ? "
                    "AND is_personal = 0 AND kategori IN ('sekunder', 'tersier') AND substr(date, 1, 7) = ?",
                    (user["space_id"], month_key),
                ).fetchone()["s"]
            )
            before_plan = base_sisa + extra
            unallocated = before_plan - plan_allocation
            limit = max(0, unallocated)
            return {
                "role": user["role"],
                "scope": "keluarga",
                "month": month_key,
                "base_sisa": base_sisa,
                "extra": extra,
                "plan_allocation": plan_allocation,
                "before_plan": before_plan,
                "unallocated": unallocated,
                "over_allocated": unallocated < 0,
                "limit": limit,
                "terpakai": used_limit,
                "sisa": limit - used_limit,
            }
        finally:
            conn.close()

    # ------------------------------------------------------------------ tool baca
    def cek_sisa_anggaran(
        self, user: dict[str, Any], bulan: str | None = None, today: date | None = None
    ) -> dict[str, Any]:
        self._check_fault()
        today = today or date.today()
        month_first = _parse_month(bulan, today)
        state = self.balance_state(user, month_first, today)
        bulan_key = month_first.strftime("%Y-%m")
        footnote = month_name(month_first.year, month_first.month)

        if user["role"] == "anak":
            jatah, used, remaining = state["jatah"], state["terpakai"], state["sisa"]
            card = _card(
                "Sisa Jatah Bulan Ini",
                format_rupiah(remaining),
                [("Jatah bulanan", format_rupiah(jatah)), ("Terpakai", format_rupiah(used))],
                footnote,
            )
            if jatah <= 0:
                message = "Jatah bulananmu belum ditetapkan oleh Kepala Keluarga. Sampaikan ke mereka ya."
            elif remaining >= 0:
                message = f"Sisa jatahmu bulan ini {format_rupiah(remaining)}."
            else:
                message = (
                    f"Pengeluaranmu bulan ini sudah melebihi jatah sebesar {format_rupiah(-remaining)}. "
                    "Yuk tahan belanja dulu ya."
                )
            return {
                "role": "anak",
                "scope": "pribadi",
                "bulan": bulan_key,
                "jatah": jatah,
                "terpakai": used,
                "sisa": remaining,
                "card": card,
                "message": message,
            }

        limit, used, remaining = state["limit"], state["terpakai"], state["sisa"]
        card = _card(
            "Sisa Uang Bebas Belanja",
            format_rupiah(remaining),
            [
                ("Batas belanja", format_rupiah(limit)),
                ("Terpakai", format_rupiah(used)),
                ("Pemasukan tambahan", format_rupiah(state["extra"])),
            ],
            footnote,
        )
        if limit <= 0:
            if user["role"] == "kepala":
                message = "Batas belanja belum diatur. Yuk lengkapi Pengaturan Keuangan dulu."
            else:
                message = "Batas belanja belum diatur. Minta Kepala Keluarga melengkapi Pengaturan Keuangan ya."
        elif remaining >= 0:
            message = f"Sisa uang bebas belanja bulan ini {format_rupiah(remaining)}."
        else:
            message = (
                f"Pengeluaran bulan ini sudah melebihi batas sebesar {format_rupiah(-remaining)}. "
                "Yuk tahan belanja dulu ya."
            )
        return {**state, "bulan": bulan_key, "card": card, "message": message}

    def _category_sums(self, user: dict[str, Any], month_key: str) -> dict[str, int]:
        is_child = user["role"] == "anak"
        conn = self._connect()
        try:
            if is_child:
                rows = conn.execute(
                    "SELECT kategori, COALESCE(SUM(amount), 0) AS total FROM transactions "
                    "WHERE is_personal = 1 AND member_email = ? AND space_id = ? AND substr(date, 1, 7) = ? "
                    "GROUP BY kategori",
                    (user["email"], user["space_id"], month_key),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT kategori, COALESCE(SUM(amount), 0) AS total FROM transactions "
                    "WHERE is_personal = 0 AND space_id = ? AND substr(date, 1, 7) = ? GROUP BY kategori",
                    (user["space_id"], month_key),
                ).fetchall()
        finally:
            conn.close()
        sums = {"primer": 0, "sekunder": 0, "tersier": 0}
        for r in rows:
            if r["kategori"] in sums:
                sums[r["kategori"]] = int(r["total"])
        return sums

    def ringkas_pengeluaran(
        self, user: dict[str, Any], bulan: str | None = None, today: date | None = None
    ) -> dict[str, Any]:
        self._check_fault()
        today = today or date.today()
        month_first = _parse_month(bulan, today)
        month_key = month_first.strftime("%Y-%m")
        is_child = user["role"] == "anak"
        sums = self._category_sums(user, month_key)
        primer, sekunder, tersier = sums["primer"], sums["sekunder"], sums["tersier"]
        total = primer + sekunder + tersier
        keinginan = sekunder + tersier
        card = _card(
            "Total Pengeluaran Bulan Ini",
            format_rupiah(total),
            [("Kebutuhan (Primer)", format_rupiah(primer)), ("Keinginan (Sekunder + Tersier)", format_rupiah(keinginan))],
            month_name(month_first.year, month_first.month),
        )
        if total <= 0:
            message = "Belum ada pengeluaran yang tercatat bulan ini."
        elif is_child:
            message = f"Total pengeluaranmu bulan ini {format_rupiah(total)}."
        else:
            message = f"Total pengeluaran keluarga bulan ini {format_rupiah(total)}."
        return {
            "scope": "pribadi" if is_child else "keluarga",
            "bulan": month_key,
            "total": total,
            "primer": primer,
            "sekunder": sekunder,
            "tersier": tersier,
            "kebutuhan": primer,
            "keinginan": keinginan,
            "card": card,
            "message": message,
        }

    def _transaction_items(
        self, user: dict[str, Any], month_key: str, kategori: str | None, limit: int
    ) -> list[dict[str, Any]]:
        is_child = user["role"] == "anak"
        sql = [
            "SELECT t.id, t.name, t.amount, t.kategori, t.is_personal, t.date, t.member_email, "
            "u.name AS author_name FROM transactions t LEFT JOIN users u ON u.email = t.member_email "
            "WHERE substr(t.date, 1, 7) = ?"
        ]
        params: list[Any] = [month_key]
        if is_child:
            sql.append("AND t.is_personal = 1 AND t.member_email = ? AND t.space_id = ?")
            params += [user["email"], user["space_id"]]
        else:
            sql.append("AND t.is_personal = 0 AND t.space_id = ?")
            params.append(user["space_id"])
        if kategori:
            sql.append("AND t.kategori = ?")
            params.append(kategori)
        sql.append("ORDER BY t.date DESC, t.rowid DESC LIMIT ?")
        params.append(limit)
        conn = self._connect()
        try:
            rows = conn.execute(" ".join(sql), params).fetchall()
        finally:
            conn.close()
        items = [
            {
                "id": r["id"],
                "name": r["name"],
                "amount": int(r["amount"]),
                "kategori": r["kategori"],
                "kategori_label": KATEGORI_LABELS[r["kategori"]],
                "is_personal": bool(r["is_personal"]),
                "date": r["date"],
                "member_email": r["member_email"],
                "author_name": r["author_name"],
            }
            for r in rows
        ]
        return items

    def daftar_transaksi(
        self,
        user: dict[str, Any],
        limit: int = 5,
        kategori: str | None = None,
        bulan: str | None = None,
        today: date | None = None,
    ) -> dict[str, Any]:
        self._check_fault()
        today = today or date.today()
        month_first = _parse_month(bulan, today)
        month_key = month_first.strftime("%Y-%m")
        limit = max(1, min(int(limit or 5), 20))
        if kategori is not None and kategori not in KATEGORI:
            raise BusinessRuleError("Kategori harus primer, sekunder, atau tersier.", code="VALIDATION")
        is_child = user["role"] == "anak"
        items = self._transaction_items(user, month_key, kategori, limit)
        total = sum(i["amount"] for i in items)
        scope = "pribadimu" if is_child else "keluarga"
        if not items:
            message = (
                "Belum ada transaksi pribadimu yang tercatat bulan ini."
                if is_child
                else "Belum ada transaksi keluarga yang tercatat bulan ini."
            )
            card = None
        else:
            title = "Transaksi Pribadimu" if is_child else "Transaksi Terakhir"
            card = _card(
                title,
                format_rupiah(total),
                [
                    (f"{i['name']} · {i['kategori_label']} · {format_date_short(i['date'])}", format_rupiah(i["amount"]))
                    for i in items
                ],
                f"{month_name(month_first.year, month_first.month)} · {len(items)} transaksi terakhir",
            )
            message = f"Berikut {len(items)} transaksi terakhir {scope}: total {format_rupiah(total)}."
        return {
            "scope": "pribadi" if is_child else "keluarga",
            "bulan": month_key,
            "filter_kategori": kategori,
            "items": items,
            "total": total,
            "card": card,
            "message": message,
        }

    def _plan_items(self, user: dict[str, Any], today: date) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM plans WHERE space_id = ?", (user["space_id"],)).fetchall()
            plans = [self._plan_view(conn, p, today) for p in rows]
        finally:
            conn.close()
        return plans

    def daftar_plan(
        self, user: dict[str, Any], kata_kunci: str | None = None, today: date | None = None
    ) -> dict[str, Any]:
        self._check_fault()
        today = today or date.today()
        if user["role"] == "anak":
            raise BusinessRuleError(
                "Data Plan keluarga hanya dapat diakses oleh Kepala Keluarga atau Pasangan. "
                "Anak hanya dapat melihat jatah pribadinya.",
                code="ROLE_FORBIDDEN",
            )
        plans = self._plan_items(user, today)
        plans.sort(key=lambda p: (p["deadline"], p["id"]))
        if kata_kunci:
            kw = kata_kunci.strip().lower()
            plans = [p for p in plans if kw in p["name"].lower()]
        total = sum(p["monthly_need"] for p in plans)
        bulan_key = f"{today.year:04d}-{today.month:02d}"
        if not plans:
            message = (
                f"Tidak ada Plan keluarga yang cocok dengan '{kata_kunci}'."
                if kata_kunci
                else "Belum ada Plan keluarga yang dibuat."
            )
            return {"plans": [], "total_monthly_need": 0, "bulan": bulan_key, "card": None, "message": message}
        card = _card(
            "Daftar Plan Keluarga",
            f"{format_rupiah(total)}/bulan",
            [(f"{p['name']} · {p['status']}", f"{format_rupiah(p['monthly_need'])}/bln") for p in plans],
            f"Total alokasi Plan per bulan · {month_name(today.year, today.month)}",
        )
        detail = ", ".join(f"{p['name']} {format_rupiah(p['monthly_need'])}/bulan ({p['status']})" for p in plans[:5])
        if len(plans) > 5:
            detail += f", dan {len(plans) - 5} Plan lainnya"
        message = f"Plan keluarga: {detail}. Total alokasi {format_rupiah(total)} per bulan."
        return {"plans": plans, "total_monthly_need": total, "bulan": bulan_key, "card": card, "message": message}

    def cari_tips(self, topik: str) -> dict[str, Any]:
        found = search_tips(topik, top_k=3)
        if not found:
            return {
                "query": topik,
                "tips": [],
                "message": (
                    "Belum ada tips yang cocok untuk topik itu. Coba tanyakan soal dana darurat, "
                    "hemat pengeluaran, atau mengatur anggaran keluarga."
                ),
            }
        best = found[0]
        message = f"{best['title']}: {best['content']}"
        if len(found) > 1:
            message += f" Tips terkait lain: {found[1]['title']}."
        return {
            "query": topik,
            "tips": [{"id": t["id"], "title": t["title"], "category": t["category"], "content": t["content"]} for t in found],
            "message": message,
        }

    # ------------------------------------------------------------------ tulis (HITL)
    def _draft_from_approval(self, approval: dict[str, Any], status: str) -> dict[str, Any]:
        payload = json.loads(approval["payload"]) if isinstance(approval["payload"], str) else approval["payload"]
        kategori = payload.get("kategori")
        source = payload.get("source")
        return {
            "approval_id": approval["id"],
            "is_income": payload["kind"] == "pemasukan",
            "name": payload["name"],
            "amount": payload["amount"],
            "kategori": kategori,
            "kategori_label": KATEGORI_LABELS.get(kategori) if kategori else None,
            "source": source,
            "source_label": SUMBER_LABELS.get(source) if source else None,
            "status": status,
            "summary": approval["summary"],
            "reason": approval["reason"],
            "scope": "pribadi" if payload.get("is_personal") else "keluarga",
            "date": payload.get("date"),
        }

    def propose_transaction(
        self,
        user: dict[str, Any],
        *,
        jenis: str,
        nama: str,
        nominal: int,
        kategori: str | None = None,
        sumber: str | None = None,
        alokasi_belanja: int | None = None,
        thread_id: str = "",
        today: date | None = None,
    ) -> dict[str, Any]:
        """Buat draf transaksi (approval pending). Tidak menulis ke buku besar."""
        self._check_fault()
        today = today or date.today()
        name = " ".join((nama or "").split())[:80]
        if not name:
            raise BusinessRuleError("Nama transaksi tidak boleh kosong.", code="VALIDATION")
        try:
            nominal = int(nominal)
        except (TypeError, ValueError):
            raise BusinessRuleError("Nominal harus berupa angka rupiah.", code="VALIDATION")
        if nominal <= 0:
            raise BusinessRuleError("Nominal harus lebih besar dari 0.", code="VALIDATION")
        if nominal > 1_000_000_000:
            raise BusinessRuleError("Nominal terlalu besar (maksimal Rp1.000.000.000).", code="VALIDATION")

        month_first = date(today.year, today.month, 1)
        state = self.balance_state(user, month_first, today)
        footnote = month_name(month_first.year, month_first.month)
        threshold = self.settings.large_expense_threshold
        approval_id = f"APR-{uuid.uuid4().hex[:8].upper()}"
        now = _now_iso()

        if jenis == "pengeluaran":
            if kategori is None:
                kategori = classify_item_name(name)
            if kategori not in KATEGORI:
                raise BusinessRuleError("Kategori pengeluaran harus primer, sekunder, atau tersier.", code="VALIDATION")
            is_child = user["role"] == "anak"
            if is_child:
                effect = nominal
                scope = "pribadi"
                rows = [("Sisa jatah saat ini", format_rupiah(state["sisa"])), ("Draf ini", f"-{format_rupiah(nominal)}")]
                title = "Sisa Jatah Setelah Draf Disimpan"
                summary = f"Catat pengeluaran '{name}' {format_rupiah(nominal)} ({KATEGORI_LABELS[kategori]}) — pribadi Anak"
            else:
                effect = nominal if kategori in ("sekunder", "tersier") else 0
                scope = "keluarga"
                draft_row = f"-{format_rupiah(effect)}" if effect else "Tidak mengurangi batas (Primer)"
                rows = [("Sisa saat ini", format_rupiah(state["sisa"])), ("Draf ini", draft_row)]
                title = "Sisa Setelah Draf Disimpan"
                summary = f"Catat pengeluaran '{name}' {format_rupiah(nominal)} ({KATEGORI_LABELS[kategori]})"
            projected = state["sisa"] - effect
            _, reason = evaluate_transaction_guardrail(
                user=user, kind="pengeluaran", amount=nominal, kategori=kategori,
                spending_allocation=0, state=state, large_threshold=threshold,
            )
            preview_card = _card(title, format_rupiah(projected), rows, footnote)
            payload = {
                "kind": "pengeluaran",
                "name": name,
                "amount": nominal,
                "kategori": kategori,
                "is_personal": 1 if is_child else 0,
                "date": today.isoformat(),
            }
            message = (
                f"Aku siap mencatat pengeluaran '{name}' {format_rupiah(nominal)} ({KATEGORI_LABELS[kategori]}). "
                "Periksa drafnya, lalu tekan Simpan atau Batal ya."
            )
            human_summary = "Pengeluaran"
        elif jenis == "pemasukan":
            if user["role"] == "anak":
                raise BusinessRuleError(
                    "Anak hanya dapat mencatat pengeluaran pribadi dari jatah bulanan, bukan pemasukan.",
                    code="ROLE_FORBIDDEN",
                )
            if sumber is None:
                sumber = classify_income_source(name)
            if sumber not in SUMBER_PEMASUKAN:
                raise BusinessRuleError("Sumber pemasukan tidak dikenal.", code="VALIDATION")
            allocation = nominal if alokasi_belanja is None else int(alokasi_belanja)
            if allocation < 0 or allocation > nominal:
                raise BusinessRuleError(
                    "Alokasi belanja harus antara 0 dan nominal pemasukan.", code="VALIDATION"
                )
            new_limit = max(0, state["base_sisa"] + state["extra"] + allocation - state["plan_allocation"])
            projected = new_limit - state["terpakai"]
            guard_state = {**state, "projected_after_income": projected}
            _, reason = evaluate_transaction_guardrail(
                user=user, kind="pemasukan", amount=nominal, kategori=None,
                spending_allocation=allocation, state=guard_state, large_threshold=threshold,
            )
            income_row = f"+{format_rupiah(allocation)}" if allocation > 0 else "Rp0 (tidak menambah batas)"
            preview_card = _card(
                "Sisa Setelah Draf Disimpan",
                format_rupiah(projected),
                [("Sisa saat ini", format_rupiah(state["sisa"])), ("Pemasukan ini", income_row)],
                footnote,
            )
            payload = {
                "kind": "pemasukan",
                "name": name,
                "amount": nominal,
                "source": sumber,
                "spending_allocation": allocation,
                "date": today.isoformat(),
            }
            summary = f"Catat pemasukan '{name}' {format_rupiah(nominal)} ({SUMBER_LABELS[sumber]})"
            message = (
                f"Aku siap mencatat pemasukan '{name}' {format_rupiah(nominal)} ({SUMBER_LABELS[sumber]}). "
                "Setelah disimpan, nominalnya langsung menambah saldo. Periksa drafnya, lalu tekan Simpan atau Batal ya."
            )
        else:
            raise BusinessRuleError("Jenis transaksi harus 'pengeluaran' atau 'pemasukan'.", code="VALIDATION")

        with self._tx() as conn:
            conn.execute(
                "INSERT INTO approvals (id, thread_id, user_email, space_id, action_type, status, payload, summary, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)",
                (approval_id, thread_id, user["email"], user["space_id"], f"propose_{payload['kind']}",
                 json.dumps(payload, ensure_ascii=False), summary, reason, now),
            )
            self._audit(conn, "finfamily-agent", "approval:created", {
                "approval_id": approval_id, "summary": summary, "reason": reason, "thread_id": thread_id,
            }, thread_id or None)

        approval_like = {"id": approval_id, "payload": payload, "summary": summary, "reason": reason}
        draft = self._draft_from_approval(approval_like, "pending")
        return {
            "status": "WAITING_APPROVAL",
            "approval_id": approval_id,
            "draft": draft,
            "reason": reason,
            "summary": summary,
            "scope": draft["scope"],
            "projected_remaining": projected,
            "preview_card": preview_card,
            "message": message,
        }

    def _insert_approval_record(
        self, conn: sqlite3.Connection, approval: dict[str, Any], payload: dict[str, Any], now: str
    ) -> str:
        if payload["kind"] == "pengeluaran":
            result_id = f"trx-{uuid.uuid4().hex[:10]}"
            conn.execute(
                "INSERT INTO transactions (id, space_id, member_email, name, amount, kategori, is_personal, date, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (result_id, approval["space_id"], approval["user_email"], payload["name"], payload["amount"],
                 payload["kategori"], int(payload.get("is_personal", 0)), payload["date"], now),
            )
            return result_id
        result_id = f"inc-{uuid.uuid4().hex[:10]}"
        conn.execute(
            "INSERT INTO incomes (id, space_id, member_email, name, source, amount, spending_allocation, date, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (result_id, approval["space_id"], approval["user_email"], payload["name"], payload["source"],
             payload["amount"], payload["spending_allocation"], payload["date"], now),
        )
        return result_id

    def _record_view(self, result_id: str | None, kind: str) -> dict[str, Any] | None:
        if not result_id:
            return None
        conn = self._connect()
        try:
            if kind == "pengeluaran":
                row = conn.execute("SELECT * FROM transactions WHERE id = ?", (result_id,)).fetchone()
                if row is None:
                    return None
                d = dict(row)
                d["kind"] = "pengeluaran"
                d["is_personal"] = bool(d["is_personal"])
                return d
            row = conn.execute("SELECT * FROM incomes WHERE id = ?", (result_id,)).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["kind"] = "pemasukan"
            return d
        finally:
            conn.close()

    @staticmethod
    def _confirmation_answer(user: dict[str, Any], kind: str, name: str, card_value: str) -> str:
        if user["role"] == "anak":
            return f'Siap, pengeluaran "{name}" sudah kucatat. Sisa jatahmu sekarang {card_value}.'
        if kind == "pemasukan":
            return f'Siap, pemasukan "{name}" sudah dicatat dan langsung menambah saldo.'
        return f'Siap, pengeluaran "{name}" sudah kucatat. Sisa uang bebas belanja sekarang {card_value}.'

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_pending_approval(self, thread_id: str, user_email: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM approvals WHERE thread_id = ? AND user_email = ? AND status = 'pending' AND decided_at IS NULL "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (thread_id, user_email),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def resolve_approval(
        self,
        approval_id: str,
        user_email: str,
        approved: bool,
        note: str = "",
        today: date | None = None,
    ) -> dict[str, Any]:
        """Simpan/batalkan draf (HITL). Idempoten untuk keputusan yang sama."""
        self._check_fault()
        today = today or date.today()
        now = _now_iso()
        with self._tx() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"Draf transaksi {approval_id} tidak ditemukan.")
            approval = dict(row)
            if approval["user_email"] != user_email:
                raise BusinessRuleError("Draf ini bukan milik pengguna tersebut.", code="ROLE_FORBIDDEN")
            payload = json.loads(approval["payload"])
            idempotent = False
            if approval["status"] == "approved":
                if not approved:
                    raise BusinessRuleError(
                        "Draf sudah disimpan sebelumnya sehingga tidak dapat dibatalkan.", code="ALREADY_DECIDED"
                    )
                idempotent = True
                final_status = "approved"
            elif approval["status"] == "rejected":
                if approved:
                    raise BusinessRuleError(
                        "Draf sudah dibatalkan sebelumnya sehingga tidak dapat disimpan.", code="ALREADY_DECIDED"
                    )
                idempotent = True
                final_status = "rejected"
            elif approved:
                result_id = self._insert_approval_record(conn, approval, payload, now)
                conn.execute(
                    "UPDATE approvals SET status = 'approved', decided_at = ?, decision_note = ?, result_id = ? "
                    "WHERE id = ? AND status = 'pending'",
                    (now, note, result_id, approval_id),
                )
                approval["result_id"] = result_id
                self._audit(conn, "pengguna", "approval:approved", {
                    "approval_id": approval_id, "kind": payload["kind"], "result_id": result_id, "summary": approval["summary"],
                }, approval["thread_id"])
                final_status = "approved"
            else:
                conn.execute(
                    "UPDATE approvals SET status = 'rejected', decided_at = ?, decision_note = ? WHERE id = ? AND status = 'pending'",
                    (now, note, approval_id),
                )
                self._audit(conn, "pengguna", "approval:rejected", {
                    "approval_id": approval_id, "summary": approval["summary"],
                }, approval["thread_id"])
                final_status = "rejected"

        approval["status"] = final_status
        user = self.require_user(approval["user_email"])
        draft = self._draft_from_approval(approval, "saved" if final_status == "approved" else "cancelled")
        if final_status == "approved":
            ref_month = str(payload.get("date") or today.isoformat())[:7]
            card = self.cek_sisa_anggaran(user, bulan=ref_month, today=today)["card"]
            answer = self._confirmation_answer(user, payload["kind"], payload["name"], card["value"])
            record = self._record_view(approval.get("result_id"), payload["kind"])
            return {
                "approval_id": approval_id,
                "status": "approved",
                "idempotent": idempotent,
                "answer": answer,
                "card": card,
                "draft": draft,
                "record": record,
            }
        return {
            "approval_id": approval_id,
            "status": "rejected",
            "idempotent": idempotent,
            "answer": f'Baik, draf "{payload["name"]}" dibatalkan dan tidak dicatat.',
            "card": None,
            "draft": draft,
            "record": None,
        }

    # ------------------------------------------------------------------ memori thread
    def get_thread_owner(self, thread_id: str) -> str | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT user_email FROM threads WHERE thread_id = ?", (thread_id,)).fetchone()
            return row["user_email"] if row else None
        finally:
            conn.close()

    def get_thread_messages(self, thread_id: str, limit: int = 16) -> list[dict[str, Any]]:
        """Ambil `limit` pesan terakhir (urut lama -> baru)."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM (SELECT id, role, content, created_at FROM messages WHERE thread_id = ? ORDER BY id DESC LIMIT ?) "
                "ORDER BY id ASC",
                (thread_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def save_thread_message(self, thread_id: str, user_email: str, role: str, content: str) -> None:
        now = _now_iso()
        with self._tx() as conn:
            thread = conn.execute("SELECT user_email FROM threads WHERE thread_id = ?", (thread_id,)).fetchone()
            if thread is None:
                title = content[:80] if role == "user" else ""
                conn.execute(
                    "INSERT INTO threads (thread_id, user_email, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (thread_id, user_email, title, now, now),
                )
            else:
                if thread["user_email"] != user_email:
                    raise BusinessRuleError("Thread percakapan ini milik pengguna lain.", code="ROLE_FORBIDDEN")
                conn.execute("UPDATE threads SET updated_at = ? WHERE thread_id = ?", (now, thread_id))
            conn.execute(
                "INSERT INTO messages (thread_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (thread_id, role, content, now),
            )

    # ------------------------------------------------------------------ kuota
    def consume_quota(self, user_email: str, day: date, limit: int) -> dict[str, Any]:
        """Cek & kurangi kuota harian secara atomik (1 pertanyaan terkirim = 1 kuota)."""
        day_key = day.isoformat()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT count FROM usage_daily WHERE user_email = ? AND day = ?", (user_email, day_key)
            ).fetchone()
            used = int(row["count"]) if row else 0
            if used >= limit:
                return {"allowed": False, "limit": limit, "remaining": 0, "used": used}
            new_used = used + 1
            conn.execute(
                "INSERT INTO usage_daily (user_email, day, count) VALUES (?, ?, ?) "
                "ON CONFLICT(user_email, day) DO UPDATE SET count = excluded.count",
                (user_email, day_key, new_used),
            )
            return {"allowed": True, "limit": limit, "remaining": max(0, limit - new_used), "used": new_used}

    def get_quota(self, user_email: str, day: date, limit: int) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT count FROM usage_daily WHERE user_email = ? AND day = ?", (user_email, day.isoformat())
            ).fetchone()
            used = int(row["count"]) if row else 0
            return {"limit": limit, "remaining": max(0, limit - used), "used": used}
        finally:
            conn.close()

    # ------------------------------------------------------------------ demo / dashboard
    def reset_demo(self, today: date | None = None) -> None:
        seed_db(self.db_path, today=today, force=True)

    def get_demo_state(self) -> dict[str, Any]:
        today = date.today()
        conn = self._connect()
        try:
            users = [
                dict(r) for r in conn.execute(
                    "SELECT * FROM users ORDER BY CASE role WHEN 'kepala' THEN 1 WHEN 'pasangan' THEN 2 ELSE 3 END, email"
                ).fetchall()
            ]
            setups = [dict(r) for r in conn.execute("SELECT * FROM finance_setups ORDER BY space_id").fetchall()]
            plans = [self._plan_view(conn, p, today) for p in conn.execute("SELECT * FROM plans ORDER BY id").fetchall()]
            transactions = []
            for r in conn.execute(
                "SELECT t.*, u.name AS author_name FROM transactions t LEFT JOIN users u ON u.email = t.member_email "
                "ORDER BY t.date DESC, t.rowid DESC LIMIT 100"
            ).fetchall():
                d = dict(r)
                d["is_personal"] = bool(d["is_personal"])
                transactions.append(d)
            incomes = [dict(r) for r in conn.execute("SELECT * FROM incomes ORDER BY date DESC, rowid DESC LIMIT 100").fetchall()]
            approvals = []
            for r in conn.execute("SELECT * FROM approvals ORDER BY created_at DESC, rowid DESC LIMIT 100").fetchall():
                d = dict(r)
                d["payload"] = json.loads(d["payload"])
                approvals.append(d)
            faults = [
                {"service_name": r["service_name"], "enabled": bool(r["enabled"])}
                for r in conn.execute("SELECT * FROM faults ORDER BY service_name").fetchall()
            ]
            logs = []
            for r in conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 25").fetchall():
                d = dict(r)
                try:
                    d["detail"] = json.loads(d["detail"])
                except (TypeError, ValueError):
                    pass
                logs.append(d)
            usage = [
                dict(r) for r in conn.execute("SELECT * FROM usage_daily ORDER BY day DESC, user_email LIMIT 50").fetchall()
            ]
            threads = [
                dict(r) for r in conn.execute("SELECT * FROM threads ORDER BY updated_at DESC LIMIT 20").fetchall()
            ]
        finally:
            conn.close()
        return {
            "users": users,
            "finance_setups": setups,
            "plans": plans,
            "transactions": transactions,
            "incomes": incomes,
            "approvals": approvals,
            "faults": faults,
            "audit_logs": logs,
            "usage_daily": usage,
            "threads": threads,
        }
