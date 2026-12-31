"""Basis pengetahuan tips keuangan + pencarian ringan BM25 (RAG ringan)."""
from __future__ import annotations

import re

from rank_bm25 import BM25Okapi

TIPS: list[dict[str, str]] = [
    {
        "id": "tips-01",
        "title": "Dana darurat",
        "category": "tabungan",
        "content": (
            "Dana darurat sebaiknya dikumpulkan 3–6 kali pengeluaran bulanan dan disimpan "
            "terpisah dari uang belanja. Mulai dari target kecil, lalu naikkan bertahap ya."
        ),
    },
    {
        "id": "tips-02",
        "title": "Hemat listrik dan tagihan",
        "category": "hemat",
        "content": (
            "Tips hemat: buat daftar belanja dan tetapkan batas anggaran, tunda pembelian yang "
            "tidak mendesak selama satu hari, matikan alat elektronik yang tidak dipakai, dan "
            "gabungkan perjalanan dalam satu rute agar hemat bensin dan listrik."
        ),
    },
    {
        "id": "tips-03",
        "title": "Mengatur anggaran keluarga",
        "category": "anggaran",
        "content": (
            "Atur anggaran dengan urutan: dahulukan kebutuhan pokok, cicilan, dan pendidikan; "
            "sisihkan tabungan; baru keinginan. Setelah itu cek sisa batas belanja secara rutin "
            "supaya pengeluaran Sekunder dan Tersier tidak melebihi batas."
        ),
    },
    {
        "id": "tips-04",
        "title": "Sisihkan 10% di awal",
        "category": "tabungan",
        "content": (
            "Mulai dari menyisihkan 10% pemasukan di awal, segera setelah uang masuk, lalu "
            "naikkan bertahap. Untuk target tertentu, tentukan jumlah dan tenggatnya, lalu bagi "
            "kekurangannya dengan sisa bulan untuk tahu setoran per bulan."
        ),
    },
    {
        "id": "tips-05",
        "title": "Bedakan kebutuhan dan keinginan",
        "category": "anggaran",
        "content": (
            "Sebelum membeli, tanyakan: ini kebutuhan Primer atau keinginan Sekunder/Tersier? "
            "Kebutuhan pokok seperti beras, listrik, transportasi, dan pendidikan didahulukan. "
            "Keinginan seperti kopi kafe, langganan streaming, atau barang branded sebaiknya "
            "masuk sisa uang bebas belanja dan tetap dalam batas."
        ),
    },
    {
        "id": "tips-06",
        "title": "Catat setiap pengeluaran",
        "category": "kebiasaan",
        "content": (
            "Catat pengeluaran sekecil apa pun, misalnya kopi atau jajan anak, supaya angka di "
            "Beranda dan Analisis selalu akurat. Kamu bisa mencatat lewat chat: tulis nominal "
            "lengkap lalu tekan Simpan pada draf yang muncul."
        ),
    },
    {
        "id": "tips-07",
        "title": "Kurangi langganan yang jarang dipakai",
        "category": "hemat",
        "content": (
            "Periksa langganan streaming, aplikasi, atau layanan bulanan. Hentikan yang jarang "
            "dipakai, lalu alihkan dananya ke Plan atau dana darurat. Penghematan kecil yang "
            "konsisten akan terasa besar dalam setahun."
        ),
    },
    {
        "id": "tips-08",
        "title": "Masak di rumah dan bawa bekal",
        "category": "hemat",
        "content": (
            "Memasak di rumah dan membawa bekal bisa menekan pengeluaran makan di luar yang "
            "termasuk kategori Sekunder. Rencanakan menu mingguan dan belanja bahan pokok "
            "sekaligus agar lebih hemat."
        ),
    },
    {
        "id": "tips-09",
        "title": "Liburan hemat",
        "category": "hemat",
        "content": (
            "Rencanakan liburan jauh hari, tetapkan anggaran, dan sisihkan lewat Plan Liburan "
            "secara bulanan. Pilih waktu di luar musim ramai dan bandingkan harga penginapan "
            "sebelum memesan agar tidak mengganggu sisa uang belanja."
        ),
    },
    {
        "id": "tips-10",
        "title": "Mengelola cicilan dan utang",
        "category": "anggaran",
        "content": (
            "Jaga total cicilan tetap aman terhadap pemasukan bulanan. Dahulukan cicilan dengan "
            "bunga tinggi, hindari utang baru untuk keinginan Tersier, dan sisihkan dana darurat "
            "agar tidak perlu berutang saat ada kebutuhan mendadak."
        ),
    },
    {
        "id": "tips-11",
        "title": "Dana pendidikan anak",
        "category": "tabungan",
        "content": (
            "Tentukan target biaya pendidikan, pilih Plan pendidikan, lalu setor rutin setiap "
            "bulan sesuai kebutuhan. Tinjau setoran bila sisa target atau sisa waktu berubah "
            "supaya Plan tetap On Track."
        ),
    },
    {
        "id": "tips-12",
        "title": "Jatah bulanan anak",
        "category": "keluarga",
        "content": (
            "Beri anak jatah bulanan dan ajak mereka mencatat pengeluarannya. Anak dapat "
            "mengecek sisa jatah pribadinya lewat asisten, dan Kepala Keluarga dapat memantau "
            "pengeluaran pribadi anak dari layar pemantauan."
        ),
    },
]

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


_DOC_TOKENS = [_tokenize(f"{t['title']} {t['category']} {t['content']}") for t in TIPS]
_BM25 = BM25Okapi(_DOC_TOKENS)


def search_tips(query: str, top_k: int = 2) -> list[dict]:
    """Cari tips paling relevan; kembalikan [] bila tidak ada kecocokan kata kunci."""
    tokens = _tokenize(query)
    if not tokens:
        return []
    scores = _BM25.get_scores(tokens)
    ranked = sorted(range(len(TIPS)), key=lambda i: scores[i], reverse=True)
    out: list[dict] = []
    for idx in ranked:
        if scores[idx] <= 0:
            break
        item = dict(TIPS[idx])
        item["score"] = round(float(scores[idx]), 3)
        out.append(item)
        if len(out) >= top_k:
            break
    return out
