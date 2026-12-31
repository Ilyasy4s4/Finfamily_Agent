"""Tes guardrail HITL: semua aksi tulis wajib persetujuan + alasan yang jelas."""
from app.agent.guardrails import evaluate_transaction_guardrail, income_source_label

KEPALA = {"email": "ilyas@example.com", "name": "Ilyas", "role": "kepala"}
PASANGAN = {"email": "siti.santoso@example.com", "name": "Siti Santoso", "role": "pasangan"}
ANAK = {"email": "gusti@gmail.com", "name": "Andi Santoso", "role": "anak"}

STATE_KELUARGA = {"sisa": 450_000, "limit": 1_500_000, "terpakai": 1_050_000}
STATE_ANAK = {"sisa": 550_000, "jatah": 1_000_000, "terpakai": 450_000}
THRESHOLD = 1_000_000


def expense(user, amount, kategori, sisa=450_000, state=None):
    return evaluate_transaction_guardrail(
        user=user,
        kind="pengeluaran",
        amount=amount,
        kategori=kategori,
        spending_allocation=0,
        state=state or {**STATE_KELUARGA, "sisa": sisa},
        large_threshold=THRESHOLD,
    )


def income(user, amount, allocation, projected=None):
    state = {**STATE_KELUARGA}
    if projected is not None:
        state["projected_after_income"] = projected
    return evaluate_transaction_guardrail(
        user=user,
        kind="pemasukan",
        amount=amount,
        kategori=None,
        spending_allocation=allocation,
        state=state,
        large_threshold=THRESHOLD,
    )


def test_everything_always_requires_approval():
    cases = [
        expense(KEPALA, 28_000, "sekunder"),
        expense(KEPALA, 10_000, "primer"),
        expense(PASANGAN, 50_000, "tersier"),
        expense(ANAK, 15_000, "sekunder", state=STATE_ANAK),
        expense(ANAK, 900_000, "tersier", state=STATE_ANAK),
        income(KEPALA, 100_000, 100_000),
        income(KEPALA, 5_000_000, 0),
        income(ANAK, 100_000, 100_000),
    ]
    for need, reason in cases:
        assert need is True
        assert reason.startswith("Wajib dikonfirmasi pengguna sebelum disimpan.")


def test_family_expense_secondary_and_tertiary_reduce_balance():
    _, reason = expense(KEPALA, 28_000, "sekunder")
    assert "Mengurangi sisa uang bebas belanja (Sekunder) dari Rp450.000 menjadi Rp422.000." in reason
    assert "pengeluaran besar" not in reason

    _, reason = expense(PASANGAN, 50_000, "tersier")
    assert "Mengurangi sisa uang bebas belanja (Tersier) dari Rp450.000 menjadi Rp400.000." in reason


def test_family_expense_primer_does_not_reduce_spending_limit():
    _, reason = expense(KEPALA, 200_000, "primer")
    assert "Pengeluaran Primer tidak mengurangi batas belanja Sekunder/Tersier." in reason
    assert "Mengurangi" not in reason
    # Walau nominal primer melebihi sisa, pesan tidak menyebut "melebihi sisa"
    _, reason = expense(KEPALA, 600_000, "primer")
    assert "melebihi sisa" not in reason


def test_family_expense_over_remaining_balance():
    _, reason = expense(KEPALA, 600_000, "sekunder")
    assert "Nominal Rp600.000 melebihi sisa uang bebas belanja Rp450.000." in reason
    assert "menjadi" not in reason


def test_large_expense_warning_at_and_above_threshold():
    _, below = expense(KEPALA, 999_999, "sekunder")
    assert "pengeluaran besar" not in below
    _, at = expense(KEPALA, 1_000_000, "sekunder")
    assert "Termasuk pengeluaran besar (≥ Rp1.000.000)." in at
    # Peringatan besar diletakkan tepat setelah kalimat wajib konfirmasi
    assert at.split(". ")[1].startswith("Termasuk pengeluaran besar")
    _, above = expense(KEPALA, 1_200_000, "tersier")
    assert "Termasuk pengeluaran besar" in above
    assert "melebihi sisa uang bebas belanja" in above


def test_child_expense_uses_allowance():
    _, reason = expense(ANAK, 15_000, "tersier", state=STATE_ANAK)
    # Untuk anak kategori tidak mengubah perhitungan: selalu mengurangi jatah
    assert "Mengurangi sisa jatah dari Rp550.000 menjadi Rp535.000." in reason
    assert "batas belanja" not in reason

    _, reason = expense(ANAK, 600_000, "primer", state=STATE_ANAK)
    assert "Nominal Rp600.000 melebihi sisa jatah Rp550.000." in reason

    # Pengeluaran besar anak tetap diberi peringatan
    _, reason = expense(ANAK, 1_000_000, "sekunder", state=STATE_ANAK)
    assert "Termasuk pengeluaran besar" in reason
    assert "melebihi sisa jatah" in reason


def test_income_guardrail_reasoning():
    _, reason = income(KEPALA, 100_000, 100_000, projected=550_000)
    assert "Menambah batas belanja Rp100.000; sisa uang bebas belanja menjadi Rp550.000." in reason

    # Tanpa projected_after_income dihitung dari sisa + alokasi
    _, reason = income(KEPALA, 100_000, 100_000)
    assert "menjadi Rp550.000." in reason

    _, reason = income(KEPALA, 5_000_000, 0, projected=450_000)
    assert "Porsi yang menambah batas belanja Rp0, jadi sisa uang bebas belanja tidak berubah." in reason


def test_child_income_is_forbidden():
    need, reason = income(ANAK, 100_000, 100_000)
    assert need is True
    assert "Anak tidak diizinkan mencatat pemasukan." in reason


def test_income_source_label():
    assert income_source_label("gaji") == "Gaji"
    assert income_source_label("freelance") == "Freelance"
    assert income_source_label(None) is None
    assert income_source_label("entah") is None
