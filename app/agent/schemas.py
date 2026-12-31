"""Skema argumen tool (Pydantic v2) — dipakai sebagai JSON schema function calling."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Kategori = Literal["primer", "sekunder", "tersier"]
JenisTransaksi = Literal["pengeluaran", "pemasukan"]
SumberPemasukan = Literal["gaji", "freelance", "bonus", "beasiswa", "lainnya"]
BULAN_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"


class CekSisaAnggaranInput(BaseModel):
    bulan: str | None = Field(
        default=None,
        pattern=BULAN_PATTERN,
        description="Opsional, format YYYY-MM. Default: bulan ini.",
    )


class RingkasPengeluaranInput(BaseModel):
    bulan: str | None = Field(
        default=None,
        pattern=BULAN_PATTERN,
        description="Opsional, format YYYY-MM. Default: bulan ini.",
    )


class DaftarTransaksiInput(BaseModel):
    limit: int = Field(default=5, ge=1, le=20, description="Jumlah transaksi terbaru yang ditampilkan (1-20).")
    kategori: Kategori | None = Field(default=None, description="Filter kategori opsional.")
    bulan: str | None = Field(
        default=None,
        pattern=BULAN_PATTERN,
        description="Opsional, format YYYY-MM. Default: bulan ini.",
    )


class DaftarPlanInput(BaseModel):
    kata_kunci: str | None = Field(
        default=None, max_length=60, description="Opsional, filter nama Plan (mis. 'kuliah')."
    )


class UsulkanTransaksiInput(BaseModel):
    jenis: JenisTransaksi = Field(description="'pengeluaran' atau 'pemasukan'.")
    nama: str = Field(min_length=1, max_length=80, description="Nama singkat transaksi, mis. 'Kopi' atau 'Gaji'.")
    nominal: int = Field(
        gt=0, le=1_000_000_000, description="Nominal rupiah penuh, mis. 28000 untuk 28 ribu, 1200000 untuk 1,2 juta."
    )
    kategori: Kategori | None = Field(
        default=None,
        description="Khusus pengeluaran. Jika kosong, sistem mengklasifikasi otomatis dari nama (Primer/Sekunder/Tersier).",
    )
    sumber: SumberPemasukan | None = Field(
        default=None, description="Khusus pemasukan. Jika kosong, sistem menebak dari nama (gaji/freelance/bonus/beasiswa/lainnya)."
    )
    alokasi_belanja: int | None = Field(
        default=None,
        ge=0,
        le=1_000_000_000,
        description="Khusus pemasukan: porsi yang menambah batas belanja bulan ini. Default = seluruh nominal.",
    )


class CariTipsInput(BaseModel):
    topik: str = Field(
        min_length=1, max_length=200, description="Topik atau pertanyaan, mis. 'dana darurat' atau 'hemat listrik'."
    )
