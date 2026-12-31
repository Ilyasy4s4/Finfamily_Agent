"""Guardrail FinFamily: semua aksi tulis wajib persetujuan pengguna (HITL).

Agen hanya boleh MENGUSULKAN transaksi lewat `usulkan_transaksi`; penulisan ke
buku besar baru terjadi setelah pengguna menekan Simpan / mengetik konfirmasi
(atau lewat endpoint keputusan approval). Modul ini menilai risiko usulan dan
menyusun alasan yang ditampilkan ke pengguna.
"""
from __future__ import annotations

from app.domain.money import format_rupiah
from app.domain.rules import KATEGORI_LABELS, SUMBER_LABELS


def evaluate_transaction_guardrail(
    *,
    user: dict,
    kind: str,
    amount: int,
    kategori: str | None,
    spending_allocation: int,
    state: dict,
    large_threshold: int,
) -> tuple[bool, str]:
    """Mengembalikan (perlu_persetujuan, alasan).

    Semua transaksi selalu perlu persetujuan pengguna. Alasan menjelaskan
    dampaknya terhadap sisa uang bebas belanja / jatah dan memberi peringatan
    bila nominal melebihi sisa atau tergolong besar.
    """
    reasons: list[str] = ["Wajib dikonfirmasi pengguna sebelum disimpan."]
    sisa = int(state.get("sisa", 0))

    if kind == "pemasukan":
        allocation = spending_allocation
        if user["role"] == "anak":
            reasons.append("Anak tidak diizinkan mencatat pemasukan.")
            return True, " ".join(reasons)
        projected = int(state.get("projected_after_income", sisa + allocation))
        if allocation <= 0:
            reasons.append("Porsi yang menambah batas belanja Rp0, jadi sisa uang bebas belanja tidak berubah.")
        else:
            reasons.append(
                f"Menambah batas belanja {format_rupiah(allocation)}; sisa uang bebas belanja "
                f"menjadi {format_rupiah(projected)}."
            )
        return True, " ".join(reasons)

    # Pengeluaran
    if user["role"] == "anak":
        if amount > sisa:
            reasons.append(
                f"Nominal {format_rupiah(amount)} melebihi sisa jatah {format_rupiah(sisa)}."
            )
        else:
            reasons.append(
                f"Mengurangi sisa jatah dari {format_rupiah(sisa)} menjadi {format_rupiah(sisa - amount)}."
            )
    elif kategori == "primer":
        reasons.append("Pengeluaran Primer tidak mengurangi batas belanja Sekunder/Tersier.")
    else:
        label = KATEGORI_LABELS.get(kategori or "sekunder", "Sekunder")
        if amount > sisa:
            reasons.append(
                f"Nominal {format_rupiah(amount)} melebihi sisa uang bebas belanja {format_rupiah(sisa)}."
            )
        else:
            reasons.append(
                f"Mengurangi sisa uang bebas belanja ({label}) dari {format_rupiah(sisa)} "
                f"menjadi {format_rupiah(sisa - amount)}."
            )
    if amount >= large_threshold:
        reasons.insert(1, f"Termasuk pengeluaran besar (≥ {format_rupiah(large_threshold)}).")
    return True, " ".join(reasons)


def income_source_label(source: str | None) -> str | None:
    return SUMBER_LABELS.get(source) if source else None
