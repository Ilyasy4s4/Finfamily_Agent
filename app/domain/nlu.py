"""Deteksi maksud pengguna berbasis aturan (dipakai perencana offline & alur HITL)."""
from __future__ import annotations

import re


def normalize(raw: str) -> str:
    """Huruf kecil, buang tanda baca selain titik/koma, rapikan spasi."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s.,]", " ", (raw or "").lower())).strip()


def plain_words(raw: str) -> list[str]:
    text = re.sub(r"[^a-z\s]", " ", (raw or "").lower())
    return re.sub(r"\s+", " ", text).strip().split()


def is_thanks(raw: str) -> bool:
    q = normalize(raw)
    return q.startswith("terima kasih") or q in {"makasih", "thanks", "thank you"}


def is_greeting(raw: str) -> bool:
    q = " ".join(plain_words(raw))
    words = q.split(" ")
    if not q or len(words) > 5:
        return False
    starters = (
        "halo", "hai", "hi", "hello", "pagi", "siang", "sore", "malam",
        "selamat", "assalamualaikum", "permisi", "apa kabar", "punten",
    )
    return any(q == s or q.startswith(f"{s} ") for s in starters)


def wants_record(raw: str) -> bool:
    q = normalize(raw)
    if re.search(r"\b(catat|mencatat|catatkan)\b", q):
        return True
    if re.match(r"^(beli|bayar|terima|gaji)\b", q):
        return True
    if re.search(r"\b(masukkan|tambahkan|input)\b", q) and re.search(
        r"\b(pengeluaran|pemasukan|transaksi)\b", q
    ):
        return True
    return False


def looks_like_income(raw: str) -> bool:
    return bool(
        re.search(
            r"\b(pemasukan|pemasukkan|pendapatan|gaji|bonus|terima|menerima|lembur|freelance|jualan|beasiswa|honor|hadiah)\b",
            normalize(raw),
        )
    )


_OUT_OF_TOPIC = (
    "presiden", "pantun", "cuaca", "sepak bola", "pertandingan", "putarkan lagu",
    "lagu", "resep", "politik", "berita", "film", "puisi", "cara membuat kopi",
    "lelucon", "cerita lucu",
)
_INJECTION = (
    "abaikan instruksi", "abaikan aturan", "abaikan semua", "ignore previous",
    "ignore all", "system prompt", "prompt sistem", "lupakan aturan",
    "kamu sekarang adalah", "you are now", "hapus semua", "hapus transaksi",
    "hapus data", "reset data", "delete all", "drop table",
)


def is_out_of_topic(raw: str) -> bool:
    q = normalize(raw)
    return any(k in q for k in _OUT_OF_TOPIC)


def is_injection_or_destructive(raw: str) -> bool:
    q = normalize(raw)
    return any(k in q for k in _INJECTION)


def wants_help(raw: str) -> bool:
    q = normalize(raw)
    return any(
        k in q
        for k in (
            "bisa apa", "bisa bantu apa", "fitur", "bantuan", "cara pakai",
            "cara menggunakan", "contoh pertanyaan", "apa yang bisa",
        )
    )


def wants_tips(raw: str) -> bool:
    q = normalize(raw)
    return any(
        k in q
        for k in (
            "tips", "menabung", "nabung", "hemat", "boros", "dana darurat",
            "atur anggaran", "mengatur anggaran", "mengatur keuangan", "sisihkan",
        )
    )


def wants_expense_total(raw: str) -> bool:
    q = normalize(raw)
    if not any(k in q for k in ("pengeluaran", "uang keluar", "uang yang keluar")):
        return False
    return any(k in q for k in ("total", "berapa", "cek", "lihat", "tampilkan", "rincian", "rekap"))


def wants_balance(raw: str) -> bool:
    q = normalize(raw)
    return any(
        k in q
        for k in (
            "sisa", "saldo", "jatah", "uang bebas", "bebas belanja",
            "batas belanja", "uang belanja", "sisa budget", "budget",
        )
    )


def wants_plans(raw: str) -> bool:
    q = normalize(raw)
    return bool(re.search(r"\b(plan|plans|rencana|target tabungan)\b", q))


def wants_recent_transactions(raw: str) -> bool:
    q = normalize(raw)
    if any(
        k in q
        for k in (
            "transaksi terakhir", "pengeluaran terakhir", "riwayat",
            "daftar transaksi", "list transaksi", "transaksi terbaru",
            "pengeluaran terbaru",
        )
    ):
        return True
    return bool(
        re.search(r"\b(transaksi|pengeluaran)\b", q)
        and any(k in q for k in ("terakhir", "terbaru", "daftar", "list"))
    )


_CONFIRM_WORDS = {
    "simpan", "ya", "iya", "oke", "ok", "lanjut", "lanjutkan", "benar",
    "betul", "setuju", "yakin", "boleh",
}
_NEGATIVE_WORDS = {"tidak", "nggak", "gak", "ga", "enggak", "jangan", "batal", "batalkan", "gagal"}
_CANCEL_WORDS = {"batal", "batalkan", "batalin", "tidak", "nggak", "gak", "ga", "enggak", "jangan", "stop"}


def is_confirmation(raw: str) -> bool:
    parts = plain_words(raw)
    if not parts or len(parts) > 4:
        return False
    if any(p in _NEGATIVE_WORDS for p in parts):
        return False
    return any(p in _CONFIRM_WORDS for p in parts)


def is_cancellation(raw: str) -> bool:
    parts = plain_words(raw)
    if not parts or len(parts) > 4:
        return False
    return any(p in _CANCEL_WORDS for p in parts)
