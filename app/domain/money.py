"""Format rupiah & nama bulan (Bahasa Indonesia)."""

BULAN = {
    1: "Januari",
    2: "Februari",
    3: "Maret",
    4: "April",
    5: "Mei",
    6: "Juni",
    7: "Juli",
    8: "Agustus",
    9: "September",
    10: "Oktober",
    11: "November",
    12: "Desember",
}


def format_rupiah(amount: int | float) -> str:
    """Format angka menjadi rupiah, mis. 450000 -> 'Rp450.000' (negatif: '-Rp5.000')."""
    value = int(round(amount))
    sign = "-" if value < 0 else ""
    return f"{sign}Rp{abs(value):,}".replace(",", ".")


def month_name(year: int, month: int) -> str:
    return f"{BULAN.get(month, str(month))} {year}"


def format_date_short(iso_date: str) -> str:
    """'2026-12-29' -> '29 Des 2026' (ringkas untuk baris kartu)."""
    short = ["", "Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
    try:
        y, m, d = iso_date.split("-")
        return f"{int(d)} {short[int(m)]} {y}"
    except (ValueError, IndexError):
        return iso_date
