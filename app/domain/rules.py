"""Aturan domain yang disamakan dengan aplikasi Flutter FinFamily.

- Klasifikasi pengeluaran: Primer / Sekunder / Tersier.
- Klasifikasi sumber pemasukan: gaji / freelance / bonus / beasiswa / lainnya.
- Parsing nominal rupiah dari kalimat ("28 ribu", "1,2 juta", "Rp28.000").
- Ekstraksi nama transaksi dari kalimat.
"""
from __future__ import annotations

import re

KATEGORI = ("primer", "sekunder", "tersier")
KATEGORI_LABELS = {"primer": "Primer", "sekunder": "Sekunder", "tersier": "Tersier"}

SUMBER_PEMASUKAN = ("gaji", "freelance", "bonus", "beasiswa", "lainnya")
SUMBER_LABELS = {
    "gaji": "Gaji",
    "freelance": "Freelance",
    "bonus": "Bonus",
    "beasiswa": "Beasiswa",
    "lainnya": "Lainnya",
}

# Sama dengan CategoryService Flutter (urutan cek: tersier -> sekunder -> primer).
TERSIER_KEYWORDS = (
    "cincin", "emas", "perhiasan", "kalung", "gelang", "anting", "berlian",
    "parfum", "branded", "liburan", "villa",
)
SEKUNDER_KEYWORDS = (
    "kopi", "es", "jajan", "boba", "snack", "keripik", "cemilan", "camilan",
    "hiburan", "bioskop", "streaming", "langganan", "gadget", "hobi", "kafe",
    "cafe", "restoran", "game", "coklat", "cokelat", "soda", "permen",
)
PRIMER_KEYWORDS = (
    "beras", "sayur", "bayam", "cabe", "cabai", "bawang", "telur", "minyak",
    "gula", "garam", "daging", "ayam", "ikan", "tahu", "tempe", "susu",
    "listrik", "token", "air", "gas", "transportasi", "bensin", "sekolah",
    "spp", "buku", "obat", "sabun", "sembako", "sayuran", "pulsa",
)


def _contains_word(text: str, keywords: tuple[str, ...]) -> bool:
    for kw in keywords:
        if re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text):
            return True
    return False


def classify_item_name(name: str) -> str:
    """Tebak kategori pengeluaran dari nama barang. Default: sekunder."""
    text = (name or "").lower()
    if _contains_word(text, TERSIER_KEYWORDS):
        return "tersier"
    if _contains_word(text, SEKUNDER_KEYWORDS):
        return "sekunder"
    if _contains_word(text, PRIMER_KEYWORDS):
        return "primer"
    return "sekunder"


def classify_income_source(text: str) -> str:
    """Tebak sumber pemasukan dari kalimat/nama. Default: lainnya."""
    q = (text or "").lower()
    if re.search(r"\b(gaji|upah|honor|lembur)\b", q):
        return "gaji"
    if re.search(r"\b(freelance|lepas|proyek|project|jasa|jualan|usaha|dagang)\b", q):
        return "freelance"
    if re.search(r"\b(bonus|thr|insentif|komisi|hadiah)\b", q):
        return "bonus"
    if re.search(r"\bbeasiswa\b", q):
        return "beasiswa"
    return "lainnya"


_AMOUNT_RE = re.compile(
    r"(\d+(?:[.,]\d+)*)\s*(ribu|rb|k|juta|jt|juta)?(?![a-z])",
    re.IGNORECASE,
)


def parse_amount(text: str) -> tuple[int, str] | None:
    """Ambil nominal rupiah pertama dari kalimat.

    Mengembalikan (amount, matched_text) atau None.
    Aturan sama dengan ChatAssistant Flutter: tanpa satuan, angka < 1000
    dianggap bukan nominal (mis. "beli 3 telur").
    """
    for m in _AMOUNT_RE.finditer(text):
        number = m.group(1)
        unit = (m.group(2) or "").lower()
        if unit:
            try:
                value: float | None = float(number.replace(",", "."))
            except ValueError:
                value = None
        else:
            digits = re.sub(r"[.,]", "", number)
            try:
                value = float(int(digits))
            except ValueError:
                value = None
            if value is not None and value < 1000:
                continue
        if value is None or value <= 0:
            continue
        multiplier = 1_000 if unit in {"ribu", "rb", "k"} else 1_000_000 if unit in {"juta", "jt"} else 1
        amount = round(value * multiplier)
        if amount <= 0:
            continue
        return amount, m.group(0)
    return None


_STOPWORDS = {
    "tolong", "mohon", "coba", "catat", "catatkan", "mencatat", "masukkan",
    "tambahkan", "input", "saya", "aku", "tadi", "mau", "ingin", "pengeluaran",
    "pemasukan", "pemasukkan", "transaksi", "sebesar", "rp", "rupiah", "ya",
    "dong", "deh", "kak", "kakak", "min", "ini", "itu", "untuk", "buat", "ke",
    "dalam", "lewat", "chat",
    # tambahan agar nama pemasukan tidak ikut kata kerja
    "terima", "menerima", "dapat", "dapet", "dapatkan", "pendapatan",
}


# Pemotong klausa agar kalimat multi-maksud tidak ikut masuk nama transaksi,
# mis. "catat beli kopi 28 ribu, terus sisaku berapa?" -> nama "Beli kopi".
_CLAUSE_SPLIT_RE = re.compile(
    r"[,;.]|\b(?:terus|trus|lalu|kemudian|setelah itu|habis itu|sekalian|plus|"
    r"dan cek|dan lihat|dan berapa|dan sisa|dan total|dan pengeluaran|dan pemasukan)\b",
    re.IGNORECASE,
)


def extract_name(raw: str, matched_amount: str, *, is_income: bool = False) -> str:
    """Ambil nama singkat transaksi dari kalimat pengguna (maks 6 kata)."""
    text = raw.replace(matched_amount, " ", 1)
    text = _CLAUSE_SPLIT_RE.split(text, maxsplit=1)[0]
    text = re.sub(r"[^a-zA-Z0-9\s]", " ", text).lower()
    text = re.sub(r"\s+", " ", text).strip()
    words = [w for w in text.split(" ") if w and w not in _STOPWORDS]
    if not words or (len(words) == 1 and words[0] in {"beli", "bayar"}):
        return "Pemasukan" if is_income else "Pengeluaran"
    name = " ".join(words[:6])
    return name[0].upper() + name[1:] if name else ("Pemasukan" if is_income else "Pengeluaran")
