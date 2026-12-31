"""Tes lapisan bisnis FinanceService (angka fixture, HITL, peran, kuota, fault)."""
from datetime import date, timedelta

import pytest

from app.services import (
    BusinessRuleError,
    FinanceService,
    NotFoundError,
    ServiceUnavailableError,
)

TODAY = date.today()
ILYAS = "ilyas@example.com"
SITI = "siti.santoso@example.com"
ANDI = "gusti@gmail.com"


def _user(svc, email):
    return svc.require_user(email)


# ------------------------------------------------------------------ angka fixture
def test_balance_family_fixture(service):
    ilyas = _user(service, ILYAS)
    res = service.cek_sisa_anggaran(ilyas, today=TODAY)
    assert res["sisa"] == 450_000
    assert res["limit"] == 1_500_000
    assert res["terpakai"] == 1_050_000
    assert res["base_sisa"] == 2_500_000
    assert res["plan_allocation"] == 1_000_000
    assert res["extra"] == 0
    card = res["card"]
    assert card["title"] == "Sisa Uang Bebas Belanja"
    assert card["value"] == "Rp450.000"
    rows = {r["label"]: r["value"] for r in card["rows"]}
    assert rows == {
        "Batas belanja": "Rp1.500.000",
        "Terpakai": "Rp1.050.000",
        "Pemasukan tambahan": "Rp0",
    }
    assert "Rp450.000" in res["message"]

    # Pasangan melihat angka keluarga yang sama
    siti = _user(service, SITI)
    assert service.cek_sisa_anggaran(siti, today=TODAY)["sisa"] == 450_000


def test_balance_child_fixture(service):
    andi = _user(service, ANDI)
    res = service.cek_sisa_anggaran(andi, today=TODAY)
    assert res["scope"] == "pribadi"
    assert res["jatah"] == 1_000_000
    assert res["terpakai"] == 450_000
    assert res["sisa"] == 550_000
    assert res["card"]["title"] == "Sisa Jatah Bulan Ini"
    assert res["card"]["value"] == "Rp550.000"
    rows = {r["label"]: r["value"] for r in res["card"]["rows"]}
    assert rows == {"Jatah bulanan": "Rp1.000.000", "Terpakai": "Rp450.000"}
    assert "Rp550.000" in res["message"]


def test_balance_other_month_and_validation(service):
    andi = _user(service, ANDI)
    empty = service.cek_sisa_anggaran(andi, bulan="2020-01", today=TODAY)
    assert empty["terpakai"] == 0
    assert empty["sisa"] == 1_000_000
    with pytest.raises(BusinessRuleError) as exc:
        service.cek_sisa_anggaran(andi, bulan="2026-13", today=TODAY)
    assert exc.value.code == "VALIDATION"


def test_expense_summary_family_and_child(service):
    fam = service.ringkas_pengeluaran(_user(service, ILYAS), today=TODAY)
    assert fam["total"] == 3_450_000
    assert fam["primer"] == 2_400_000
    assert fam["sekunder"] == 650_000
    assert fam["tersier"] == 400_000
    assert fam["keinginan"] == 1_050_000
    assert fam["scope"] == "keluarga"
    assert fam["card"]["title"] == "Total Pengeluaran Bulan Ini"
    assert fam["card"]["value"] == "Rp3.450.000"

    child = service.ringkas_pengeluaran(_user(service, ANDI), today=TODAY)
    assert child["scope"] == "pribadi"
    assert child["total"] == 450_000
    assert child["primer"] == 422_000
    assert child["sekunder"] == 28_000
    assert child["tersier"] == 0
    assert child["card"]["value"] == "Rp450.000"


# ------------------------------------------------------------------ transaksi
def test_recent_transactions_family(service):
    res = service.daftar_transaksi(_user(service, ILYAS), limit=5, today=TODAY)
    assert res["scope"] == "keluarga"
    names = [i["name"] for i in res["items"]]
    assert names == ["Beras dan minyak", "Kopi kafe", "Token listrik", "Belanja bulanan", "Makan di luar"]
    assert all(i["is_personal"] is False for i in res["items"])
    assert res["total"] == 1_883_000
    assert res["card"]["title"] == "Transaksi Terakhir"
    assert res["card"]["value"] == "Rp1.883.000"
    assert len(res["card"]["rows"]) == 5
    first_row = res["card"]["rows"][0]
    assert "Beras dan minyak" in first_row["label"] and "Primer" in first_row["label"]
    assert first_row["value"] == "Rp185.000"


def test_transactions_filter_and_scope(service):
    ilyas = _user(service, ILYAS)
    tersier = service.daftar_transaksi(ilyas, kategori="tersier", today=TODAY)
    assert [i["name"] for i in tersier["items"]] == ["Parfum"]
    assert tersier["total"] == 400_000
    assert tersier["filter_kategori"] == "tersier"

    child = service.daftar_transaksi(_user(service, ANDI), limit=20, today=TODAY)
    assert child["scope"] == "pribadi"
    assert {i["name"] for i in child["items"]} == {"Transport kampus", "Buku kuliah", "Boba", "Makan siang"}
    assert all(i["is_personal"] is True for i in child["items"])
    assert child["total"] == 450_000
    assert child["card"]["title"] == "Transaksi Pribadimu"

    # Anak tidak pernah melihat transaksi keluarga, bahkan bila minta limit besar
    assert all(i["name"] != "Beras dan minyak" for i in child["items"])

    with pytest.raises(BusinessRuleError) as exc:
        service.daftar_transaksi(ilyas, kategori="hiburan", today=TODAY)
    assert exc.value.code == "VALIDATION"

    # Limit dibatasi 1..20; transaksi keluarga = 10 (4 transaksi lain milik pribadi Anak)
    assert len(service.daftar_transaksi(ilyas, limit=100, today=TODAY)["items"]) == 10
    child_names = {i["name"] for i in service.daftar_transaksi(ilyas, limit=100, today=TODAY)["items"]}
    assert child_names.isdisjoint({"Boba", "Makan siang", "Buku kuliah", "Transport kampus"})


def test_transactions_empty_month(service):
    res = service.daftar_transaksi(_user(service, ILYAS), bulan="2020-01", today=TODAY)
    assert res["items"] == []
    assert res["card"] is None
    assert "Belum ada transaksi" in res["message"]


# ------------------------------------------------------------------ plan
def test_plans_family(service):
    res = service.daftar_plan(_user(service, ILYAS), today=TODAY)
    plans = res["plans"]
    assert [(p["name"], p["monthly_need"], p["status"]) for p in plans] == [
        ("Liburan Keluarga", 250_000, "On Track"),
        ("Dana Darurat", 400_000, "On Track"),
        ("Kuliah Anak", 350_000, "Butuh Akselerasi"),
    ]
    assert res["total_monthly_need"] == 1_000_000
    assert res["card"]["title"] == "Daftar Plan Keluarga"
    assert res["card"]["value"] == "Rp1.000.000/bulan"
    assert len(res["card"]["rows"]) == 3
    assert res["card"]["rows"][0] == {"label": "Liburan Keluarga · On Track", "value": "Rp250.000/bln"}
    assert "Rp1.000.000" in res["message"]


def test_plans_filter_and_role(service):
    siti = _user(service, SITI)
    filtered = service.daftar_plan(siti, kata_kunci="kuliah", today=TODAY)
    assert [p["name"] for p in filtered["plans"]] == ["Kuliah Anak"]
    assert filtered["total_monthly_need"] == 350_000

    none = service.daftar_plan(siti, kata_kunci="tidakada", today=TODAY)
    assert none["plans"] == []
    assert none["card"] is None
    assert "tidakada" in none["message"]

    with pytest.raises(BusinessRuleError) as exc:
        service.daftar_plan(_user(service, ANDI), today=TODAY)
    assert exc.value.code == "ROLE_FORBIDDEN"


# ------------------------------------------------------------------ tips
def test_tips_search(service):
    res = service.cari_tips("dana darurat")
    assert res["tips"]
    assert res["tips"][0]["title"] == "Dana darurat"
    assert "Dana darurat" in res["message"]
    assert len(res["tips"]) <= 3

    hemat = service.cari_tips("hemat listrik")
    assert hemat["tips"][0]["id"] == "tips-02"

    kosong = service.cari_tips("zzzqqqxxx")
    assert kosong["tips"] == []
    assert "Belum ada tips" in kosong["message"]


# ------------------------------------------------------------------ usul pengeluaran
def test_propose_expense_creates_pending_draft_only(service):
    ilyas = _user(service, ILYAS)
    res = service.propose_transaction(
        ilyas, jenis="pengeluaran", nama="Kopi", nominal=28_000, thread_id="THR-A", today=TODAY
    )
    assert res["status"] == "WAITING_APPROVAL"
    assert res["projected_remaining"] == 422_000
    draft = res["draft"]
    assert draft["approval_id"] == res["approval_id"]
    assert draft["is_income"] is False
    assert draft["name"] == "Kopi"
    assert draft["amount"] == 28_000
    assert draft["kategori"] == "sekunder"
    assert draft["kategori_label"] == "Sekunder"
    assert draft["source"] is None and draft["kategori"] is not None
    assert draft["status"] == "pending"
    assert draft["scope"] == "keluarga"
    assert draft["date"] == TODAY.isoformat()
    assert "Kopi" in draft["summary"] and "Rp28.000" in draft["summary"]
    assert "Mengurangi sisa uang bebas belanja (Sekunder)" in draft["reason"]
    assert "Rp450.000" in draft["reason"] and "Rp422.000" in draft["reason"]
    card = res["preview_card"]
    assert card["title"] == "Sisa Setelah Draf Disimpan"
    assert card["value"] == "Rp422.000"
    assert [(r["label"], r["value"]) for r in card["rows"]] == [
        ("Sisa saat ini", "Rp450.000"),
        ("Draf ini", "-Rp28.000"),
    ]
    assert "Simpan" in res["message"]

    # Belum ada perubahan di buku besar
    assert service.cek_sisa_anggaran(ilyas, today=TODAY)["sisa"] == 450_000
    assert service.ringkas_pengeluaran(ilyas, today=TODAY)["total"] == 3_450_000
    pending = service.get_pending_approval("THR-A", ILYAS)
    assert pending is not None and pending["id"] == res["approval_id"]
    assert service.get_pending_approval("THR-A", SITI) is None
    assert service.get_pending_approval("THR-LAIN", ILYAS) is None


def test_propose_expense_classification_auto_and_override(service):
    ilyas = _user(service, ILYAS)
    primer = service.propose_transaction(ilyas, jenis="pengeluaran", nama="Beras dan minyak", nominal=100_000, today=TODAY)
    assert primer["draft"]["kategori"] == "primer"
    assert primer["projected_remaining"] == 450_000
    assert primer["preview_card"]["rows"][1] == {"label": "Draf ini", "value": "Tidak mengurangi batas (Primer)"}
    assert "tidak mengurangi batas belanja" in primer["draft"]["reason"]

    overridden = service.propose_transaction(
        ilyas, jenis="pengeluaran", nama="Kopi", nominal=50_000, kategori="tersier", today=TODAY
    )
    assert overridden["draft"]["kategori"] == "tersier"
    assert overridden["draft"]["kategori_label"] == "Tersier"
    assert overridden["projected_remaining"] == 400_000


def test_propose_expense_warnings(service):
    ilyas = _user(service, ILYAS)
    big = service.propose_transaction(ilyas, jenis="pengeluaran", nama="Gadget baru", nominal=1_200_000, today=TODAY)
    assert "Termasuk pengeluaran besar" in big["draft"]["reason"]
    assert "melebihi sisa uang bebas belanja" in big["draft"]["reason"]
    assert big["projected_remaining"] == -750_000
    assert big["preview_card"]["value"] == "-Rp750.000"

    over = service.propose_transaction(ilyas, jenis="pengeluaran", nama="Sepatu", nominal=600_000, today=TODAY)
    assert "melebihi sisa uang bebas belanja" in over["draft"]["reason"]
    assert "Termasuk pengeluaran besar" not in over["draft"]["reason"]
    assert over["projected_remaining"] == -150_000


@pytest.mark.parametrize(
    "kwargs, code",
    [
        ({"nama": "", "nominal": 10_000}, "VALIDATION"),
        ({"nama": "Kopi", "nominal": 0}, "VALIDATION"),
        ({"nama": "Kopi", "nominal": -5_000}, "VALIDATION"),
        ({"nama": "Kopi", "nominal": 2_000_000_000}, "VALIDATION"),
        ({"nama": "Kopi", "nominal": 10_000, "kategori": "hiburan"}, "VALIDATION"),
    ],
)
def test_propose_expense_validation(service, kwargs, code):
    with pytest.raises(BusinessRuleError) as exc:
        service.propose_transaction(_user(service, ILYAS), jenis="pengeluaran", today=TODAY, **kwargs)
    assert exc.value.code == code


def test_propose_bad_jenis(service):
    with pytest.raises(BusinessRuleError) as exc:
        service.propose_transaction(_user(service, ILYAS), jenis="transfer", nama="X", nominal=1000, today=TODAY)
    assert exc.value.code == "VALIDATION"


def test_child_expense_and_role_rules(service):
    andi = _user(service, ANDI)
    res = service.propose_transaction(andi, jenis="pengeluaran", nama="Boba", nominal=15_000, thread_id="THR-C", today=TODAY)
    draft = res["draft"]
    assert draft["scope"] == "pribadi"
    assert draft["kategori"] == "sekunder"
    assert res["projected_remaining"] == 535_000
    assert res["preview_card"]["title"] == "Sisa Jatah Setelah Draf Disimpan"
    assert res["preview_card"]["value"] == "Rp535.000"
    assert "Mengurangi sisa jatah dari Rp550.000 menjadi Rp535.000." in draft["reason"]

    big = service.propose_transaction(andi, jenis="pengeluaran", nama="Sepatu", nominal=600_000, today=TODAY)
    assert "melebihi sisa jatah Rp550.000" in big["draft"]["reason"]

    with pytest.raises(BusinessRuleError) as exc:
        service.propose_transaction(andi, jenis="pemasukan", nama="Gaji", nominal=100_000, today=TODAY)
    assert exc.value.code == "ROLE_FORBIDDEN"


# ------------------------------------------------------------------ pemasukan
def test_propose_income_default_allocation_and_approval(service):
    ilyas = _user(service, ILYAS)
    res = service.propose_transaction(ilyas, jenis="pemasukan", nama="Jualan kue", nominal=100_000, today=TODAY)
    draft = res["draft"]
    assert draft["is_income"] is True
    assert draft["source"] == "freelance"
    assert draft["source_label"] == "Freelance"
    assert draft["kategori"] is None
    assert draft["scope"] == "keluarga"
    assert res["projected_remaining"] == 550_000
    assert res["preview_card"]["title"] == "Sisa Setelah Draf Disimpan"
    assert res["preview_card"]["value"] == "Rp550.000"
    assert res["preview_card"]["rows"][1] == {"label": "Pemasukan ini", "value": "+Rp100.000"}
    assert "Menambah batas belanja Rp100.000" in draft["reason"]
    assert "menjadi Rp550.000" in draft["reason"]
    assert "pemasukan" in res["message"]

    # Belum tersimpan
    assert service.cek_sisa_anggaran(ilyas, today=TODAY)["sisa"] == 450_000

    approved = service.resolve_approval(res["approval_id"], ILYAS, True, today=TODAY)
    assert approved["status"] == "approved"
    assert approved["draft"]["status"] == "saved"
    assert approved["record"]["kind"] == "pemasukan"
    assert approved["card"]["value"] == "Rp550.000"
    assert "pemasukan" in approved["answer"].lower()

    state = service.cek_sisa_anggaran(ilyas, today=TODAY)
    assert state["extra"] == 100_000
    assert state["limit"] == 1_600_000
    assert state["sisa"] == 550_000
    assert state["card"]["rows"][2] == {"label": "Pemasukan tambahan", "value": "Rp100.000"}


def test_propose_income_allocation_variants(service):
    ilyas = _user(service, ILYAS)
    zero = service.propose_transaction(
        ilyas, jenis="pemasukan", nama="Bonus", nominal=100_000, alokasi_belanja=0, today=TODAY
    )
    assert zero["draft"]["source"] == "bonus"
    assert zero["projected_remaining"] == 450_000
    assert zero["preview_card"]["rows"][1] == {"label": "Pemasukan ini", "value": "Rp0 (tidak menambah batas)"}
    assert "Rp0" in zero["draft"]["reason"]

    partial = service.propose_transaction(
        ilyas, jenis="pemasukan", nama="Gaji", nominal=1_000_000, alokasi_belanja=500_000, today=TODAY
    )
    assert partial["draft"]["source"] == "gaji"
    assert partial["projected_remaining"] == 950_000

    besar = service.propose_transaction(ilyas, jenis="pemasukan", nama="Bonus tahunan", nominal=5_000_000, today=TODAY)
    assert besar["projected_remaining"] == 5_450_000

    with pytest.raises(BusinessRuleError) as exc:
        service.propose_transaction(ilyas, jenis="pemasukan", nama="Gaji", nominal=100_000, alokasi_belanja=-1, today=TODAY)
    assert exc.value.code == "VALIDATION"
    with pytest.raises(BusinessRuleError) as exc:
        service.propose_transaction(ilyas, jenis="pemasukan", nama="Gaji", nominal=100_000, alokasi_belanja=200_000, today=TODAY)
    assert exc.value.code == "VALIDATION"
    with pytest.raises(BusinessRuleError) as exc:
        service.propose_transaction(ilyas, jenis="pemasukan", nama="Gaji", nominal=100_000, sumber="warisan", today=TODAY)
    assert exc.value.code == "VALIDATION"


# ------------------------------------------------------------------ keputusan HITL
def _draft_kopi(svc, email=ILYAS, thread="THR-H", amount=28_000):
    user = svc.require_user(email)
    return svc.propose_transaction(user, jenis="pengeluaran", nama="Kopi", nominal=amount, thread_id=thread, today=TODAY)


def test_approve_expense_persists_once(service):
    res = _draft_kopi(service)
    approved = service.resolve_approval(res["approval_id"], ILYAS, True, note="oke", today=TODAY)
    assert approved["status"] == "approved"
    assert approved["idempotent"] is False
    assert approved["draft"]["status"] == "saved"
    assert approved["card"]["title"] == "Sisa Uang Bebas Belanja"
    assert approved["card"]["value"] == "Rp422.000"
    assert approved["answer"] == 'Siap, pengeluaran "Kopi" sudah kucatat. Sisa uang bebas belanja sekarang Rp422.000.'
    record = approved["record"]
    assert record["kind"] == "pengeluaran" and record["name"] == "Kopi" and record["amount"] == 28_000
    assert record["kategori"] == "sekunder" and record["is_personal"] is False
    assert record["date"] == TODAY.isoformat()
    assert record["member_email"] == ILYAS

    ilyas = _user(service, ILYAS)
    assert service.cek_sisa_anggaran(ilyas, today=TODAY)["sisa"] == 422_000
    assert service.ringkas_pengeluaran(ilyas, today=TODAY)["total"] == 3_478_000
    top = service.daftar_transaksi(ilyas, limit=1, today=TODAY)["items"][0]
    assert top["name"] == "Kopi" and top["amount"] == 28_000
    assert service.get_pending_approval("THR-H", ILYAS) is None

    # Idempoten: keputusan sama tidak menggandakan catatan
    again = service.resolve_approval(res["approval_id"], ILYAS, True, today=TODAY)
    assert again["status"] == "approved"
    assert again["idempotent"] is True
    assert again["record"]["id"] == record["id"]
    assert service.cek_sisa_anggaran(ilyas, today=TODAY)["sisa"] == 422_000
    assert service.ringkas_pengeluaran(ilyas, today=TODAY)["total"] == 3_478_000

    # Keputusan berlawanan ditolak
    with pytest.raises(BusinessRuleError) as exc:
        service.resolve_approval(res["approval_id"], ILYAS, False, today=TODAY)
    assert exc.value.code == "ALREADY_DECIDED"


def test_reject_expense_and_conflicts(service):
    res = _draft_kopi(service)
    rejected = service.resolve_approval(res["approval_id"], ILYAS, False, note="salah catat", today=TODAY)
    assert rejected["status"] == "rejected"
    assert rejected["idempotent"] is False
    assert rejected["draft"]["status"] == "cancelled"
    assert rejected["card"] is None and rejected["record"] is None
    assert rejected["answer"] == 'Baik, draf "Kopi" dibatalkan dan tidak dicatat.'
    ilyas = _user(service, ILYAS)
    assert service.cek_sisa_anggaran(ilyas, today=TODAY)["sisa"] == 450_000

    again = service.resolve_approval(res["approval_id"], ILYAS, False, today=TODAY)
    assert again["idempotent"] is True and again["status"] == "rejected"

    with pytest.raises(BusinessRuleError) as exc:
        service.resolve_approval(res["approval_id"], ILYAS, True, today=TODAY)
    assert exc.value.code == "ALREADY_DECIDED"


def test_approval_ownership_and_not_found(service):
    res = _draft_kopi(service)
    with pytest.raises(BusinessRuleError) as exc:
        service.resolve_approval(res["approval_id"], SITI, True, today=TODAY)
    assert exc.value.code == "ROLE_FORBIDDEN"
    # Draf tetap pending setelah percobaan pengguna lain
    assert service.get_approval(res["approval_id"])["status"] == "pending"

    with pytest.raises(NotFoundError):
        service.resolve_approval("APR-TIDAKADA", ILYAS, True, today=TODAY)


def test_child_approval_updates_only_personal_allowance(service):
    andi = _user(service, ANDI)
    res = service.propose_transaction(andi, jenis="pengeluaran", nama="Boba", nominal=15_000, thread_id="THR-C", today=TODAY)

    with pytest.raises(BusinessRuleError) as exc:
        service.resolve_approval(res["approval_id"], ILYAS, True, today=TODAY)
    assert exc.value.code == "ROLE_FORBIDDEN"

    approved = service.resolve_approval(res["approval_id"], ANDI, True, today=TODAY)
    assert approved["status"] == "approved"
    assert approved["draft"]["scope"] == "pribadi"
    assert approved["card"]["title"] == "Sisa Jatah Bulan Ini"
    assert approved["card"]["value"] == "Rp535.000"
    assert approved["answer"] == 'Siap, pengeluaran "Boba" sudah kucatat. Sisa jatahmu sekarang Rp535.000.'
    assert approved["record"]["is_personal"] is True

    # Jatah anak berkurang, keuangan keluarga tidak berubah
    assert service.cek_sisa_anggaran(_user(service, ANDI), today=TODAY)["sisa"] == 535_000
    assert service.cek_sisa_anggaran(_user(service, ILYAS), today=TODAY)["sisa"] == 450_000
    assert service.ringkas_pengeluaran(_user(service, ILYAS), today=TODAY)["total"] == 3_450_000
    assert service.ringkas_pengeluaran(_user(service, ANDI), today=TODAY)["total"] == 465_000
    # Transaksi pribadi anak tidak muncul di daftar keluarga
    fam = service.daftar_transaksi(_user(service, ILYAS), limit=20, today=TODAY)
    assert "Boba" not in [i["name"] for i in fam["items"]]


# ------------------------------------------------------------------ memori thread
def test_thread_memory_and_ownership(service):
    assert service.get_thread_owner("THR-M") is None
    for i in range(5):
        service.save_thread_message("THR-M", ILYAS, "user" if i % 2 == 0 else "assistant", f"pesan {i}")
    assert service.get_thread_owner("THR-M") == ILYAS

    all_msgs = service.get_thread_messages("THR-M", limit=16)
    assert [m["content"] for m in all_msgs] == [f"pesan {i}" for i in range(5)]
    last3 = service.get_thread_messages("THR-M", limit=3)
    assert [m["content"] for m in last3] == ["pesan 2", "pesan 3", "pesan 4"]
    assert last3[-1]["role"] == "user"

    with pytest.raises(BusinessRuleError) as exc:
        service.save_thread_message("THR-M", SITI, "user", "menyusup")
    assert exc.value.code == "ROLE_FORBIDDEN"
    assert len(service.get_thread_messages("THR-M", limit=16)) == 5

    # Thread milik pengguna lain tidak tercampur
    service.save_thread_message("THR-S", SITI, "user", "halo dari Siti")
    assert service.get_thread_owner("THR-S") == SITI
    assert [m["content"] for m in service.get_thread_messages("THR-S", limit=16)] == ["halo dari Siti"]


# ------------------------------------------------------------------ kuota
def test_quota_20_per_day_per_user(service):
    day = date(2026, 12, 29)
    for i in range(20):
        q = service.consume_quota(ILYAS, day, 20)
        assert q["allowed"] is True
        assert q["used"] == i + 1
        assert q["remaining"] == 19 - i
    blocked = service.consume_quota(ILYAS, day, 20)
    assert blocked == {"allowed": False, "limit": 20, "remaining": 0, "used": 20}
    assert service.get_quota(ILYAS, day, 20) == {"limit": 20, "remaining": 0, "used": 20}

    # Pengguna lain & hari lain punya kuota sendiri
    assert service.consume_quota(SITI, day, 20)["remaining"] == 19
    assert service.consume_quota(ILYAS, date(2026, 12, 30), 20)["remaining"] == 19


# ------------------------------------------------------------------ fault & reset demo
def test_fault_toggle_blocks_finance_reads_and_writes(service):
    ilyas = _user(service, ILYAS)
    draft = _draft_kopi(service)
    assert service.is_fault_on("finance_db") is False
    assert service.list_faults() == [{"service_name": "finance_db", "enabled": False}]

    assert service.set_fault("finance_db", True) == {"service_name": "finance_db", "enabled": True}
    assert service.is_fault_on("finance_db") is True
    for call in (
        lambda: service.cek_sisa_anggaran(ilyas, today=TODAY),
        lambda: service.ringkas_pengeluaran(ilyas, today=TODAY),
        lambda: service.daftar_transaksi(ilyas, today=TODAY),
        lambda: service.daftar_plan(ilyas, today=TODAY),
        lambda: _draft_kopi(service),
        lambda: service.resolve_approval(draft["approval_id"], ILYAS, True, today=TODAY),
    ):
        with pytest.raises(ServiceUnavailableError):
            call()

    # Tips tidak bergantung DB tetap bisa
    assert service.cari_tips("dana darurat")["tips"]

    with pytest.raises(NotFoundError):
        service.set_fault("tidak_ada", True)

    assert service.set_fault("finance_db", False)["enabled"] is False
    assert service.cek_sisa_anggaran(ilyas, today=TODAY)["sisa"] == 450_000


def test_reset_demo_restores_seed(service):
    ilyas = _user(service, ILYAS)
    draft = _draft_kopi(service)
    service.resolve_approval(draft["approval_id"], ILYAS, True, today=TODAY)
    service.consume_quota(ILYAS, TODAY, 20)
    service.set_fault("finance_db", True)
    assert service.is_fault_on("finance_db") is True

    service.reset_demo(today=TODAY)
    assert service.is_fault_on("finance_db") is False
    ilyas = _user(service, ILYAS)
    assert service.cek_sisa_anggaran(ilyas, today=TODAY)["sisa"] == 450_000
    assert service.ringkas_pengeluaran(ilyas, today=TODAY)["total"] == 3_450_000
    assert service.get_quota(ILYAS, TODAY, 20)["used"] == 0
    state = service.get_demo_state()
    assert len(state["approvals"]) == 0
    assert len(state["threads"]) == 0
    assert len(state["transactions"]) == 14
    assert len(state["users"]) == 3
    assert len(state["plans"]) == 3


def test_unknown_user_and_demo_state_shape(service):
    assert service.get_user("tidak.ada@example.com") is None
    with pytest.raises(NotFoundError):
        service.require_user("tidak.ada@example.com")
    # Email dinormalisasi (huruf besar/spasi)
    assert service.require_user("  ILYAS@Example.com ")["role"] == "kepala"

    state = service.get_demo_state()
    for key in (
        "users", "finance_setups", "plans", "transactions", "incomes", "approvals",
        "faults", "audit_logs", "usage_daily", "threads",
    ):
        assert key in state
    assert state["users"][0]["role"] == "kepala"
    assert len(state["faults"]) == 1
