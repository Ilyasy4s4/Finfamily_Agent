"""MCP (Model Context Protocol) Tool Server FinFamily.

Menjalankan server MCP via stdio:
    python -m app.mcp_server.server

Semua tool berbagi lapisan bisnis yang sama dengan agen LangGraph
(`FinanceService`) sehingga klien MCP lain (Claude Desktop, Cursor, dll) dapat
mengecek keuangan dan mengusulkan transaksi dengan aturan peran & HITL yang sama.
Identitas pengguna dikirim eksplisit lewat parameter `user_email` (di produksi
identitas diambil dari token/JWT di lapisan API).
"""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer

from app.db.seed import seed_db
from app.services.finance_service import BusinessRuleError, FinanceService

mcp = MCPServer("FinFamily-Agent-MCP")
_service = FinanceService()


def _safe(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except BusinessRuleError as exc:
        return {"error": exc.code, "message": exc.message}


def _user(user_email: str) -> dict[str, Any]:
    return _service.require_user(user_email)


@mcp.tool()
def cek_sisa_anggaran(user_email: str, bulan: str | None = None) -> dict:
    """Cek sisa uang bebas belanja keluarga atau sisa jatah bulanan pribadi Anak (format bulan YYYY-MM opsional)."""
    return _safe(lambda: _service.cek_sisa_anggaran(_user(user_email), bulan=bulan))


@mcp.tool()
def ringkas_pengeluaran(user_email: str, bulan: str | None = None) -> dict:
    """Ringkasan total pengeluaran bulan tertentu: kebutuhan (Primer) vs keinginan (Sekunder + Tersier)."""
    return _safe(lambda: _service.ringkas_pengeluaran(_user(user_email), bulan=bulan))


@mcp.tool()
def daftar_transaksi(
    user_email: str,
    limit: int = 5,
    kategori: str | None = None,
    bulan: str | None = None,
) -> dict:
    """Daftar transaksi terbaru (Kepala/Pasangan melihat transaksi keluarga; Anak hanya transaksi pribadinya)."""
    return _safe(
        lambda: _service.daftar_transaksi(_user(user_email), limit=limit, kategori=kategori, bulan=bulan)
    )


@mcp.tool()
def daftar_plan(user_email: str, kata_kunci: str | None = None) -> dict:
    """Daftar Plan/rencana keuangan keluarga beserta setoran bulanan dan statusnya (khusus Kepala/Pasangan)."""
    return _safe(lambda: _service.daftar_plan(_user(user_email), kata_kunci=kata_kunci))


@mcp.tool()
def usulkan_transaksi(
    user_email: str,
    jenis: str,
    nama: str,
    nominal: int,
    kategori: str | None = None,
    sumber: str | None = None,
    alokasi_belanja: int | None = None,
    thread_id: str = "MCP",
) -> dict:
    """Usulkan draf transaksi (pengeluaran/pemasukan). Tidak langsung menyimpan; perlu keputusan pengguna."""
    return _safe(
        lambda: _service.propose_transaction(
            _user(user_email),
            jenis=jenis,
            nama=nama,
            nominal=nominal,
            kategori=kategori,
            sumber=sumber,
            alokasi_belanja=alokasi_belanja,
            thread_id=thread_id,
        )
    )


@mcp.tool()
def putuskan_draf(approval_id: str, user_email: str, approved: bool, catatan: str = "") -> dict:
    """Simpan (approved=true) atau batalkan (approved=false) draf transaksi milik pengguna."""
    return _safe(
        lambda: _service.resolve_approval(
            approval_id=approval_id, user_email=user_email.strip().lower(), approved=approved, note=catatan
        )
    )


@mcp.tool()
def cari_tips(topik: str) -> dict:
    """Cari tips keuangan keluarga (dana darurat, hemat, atur anggaran, menabung, Plan, dll)."""
    return _service.cari_tips(topik)


@mcp.tool()
def reset_demo_hari_ini() -> dict:
    """Seed ulang database demo ke kondisi awal untuk bulan berjalan."""
    _service.reset_demo(today=date.today())
    return {"status": "ok", "message": "Database demo berhasil direset."}


if __name__ == "__main__":
    seed_db(_service.db_path)
    mcp.run()
