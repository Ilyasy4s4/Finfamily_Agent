"""Tes API FastAPI (HTTP) dan tool MCP FinFamily."""
import asyncio
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services import FinanceService

TODAY = date.today()
ILYAS = "ilyas@example.com"
SITI = "siti.santoso@example.com"
ANDI = "gusti@gmail.com"


@pytest.fixture
def api(db_path, offline):
    svc = FinanceService(db_path)
    app = create_app(service=svc, llm=offline)
    with TestClient(app) as client:
        yield client, svc


def chat(client, email, message, thread_id=None):
    body = {"user_email": email, "message": message}
    if thread_id is not None:
        body["thread_id"] = thread_id
    return client.post("/api/agent/chat", json=body)


# ------------------------------------------------------------------ info
def test_root_health_meta_and_state(api):
    client, svc = api
    root = client.get("/")
    assert root.status_code == 200
    assert root.json()["service"] == "FinFamily Agentic AI"
    assert root.json()["chat"] == "POST /api/agent/chat"

    assert client.get("/health").json() == {"status": "ok"}

    meta = client.get("/api/meta").json()
    assert meta["service"] == "FinFamily Agentic AI"
    assert meta["llm_mode"] == "offline" and meta["model"] == "offline-planner"
    assert meta["max_agent_steps"] == 6
    assert meta["daily_question_limit"] == 20
    assert meta["large_expense_threshold"] == 1_000_000
    assert meta["max_history_messages"] == 16
    assert meta["fault_services"] == ["finance_db"]
    assert {(u["email"], u["role"]) for u in meta["users"]} == {
        (ILYAS, "kepala"), (SITI, "pasangan"), (ANDI, "anak"),
    }

    state = client.get("/api/state").json()
    assert len(state["users"]) == 3
    assert len(state["plans"]) == 3
    assert len(state["transactions"]) == 14
    assert state["faults"] == [{"service_name": "finance_db", "enabled": False}]


# ------------------------------------------------------------------ chat
def test_chat_balance_and_thread_continuation(api):
    client, _ = api
    res = chat(client, ILYAS, "Berapa sisa uang belanja bulan ini?")
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"thread_id", "status", "answer", "card", "draft", "approval_id", "quota", "trace"}
    assert body["status"] == "completed"
    assert body["answer"] == "Sisa uang bebas belanja bulan ini Rp450.000."
    assert body["card"]["title"] == "Sisa Uang Bebas Belanja"
    assert body["card"]["value"] == "Rp450.000"
    assert body["draft"] is None and body["approval_id"] is None
    assert body["quota"] == {"limit": 20, "remaining": 19, "used": 1}
    assert body["trace"]["planner"] == "offline" and body["trace"]["tool_calls"] == 1
    thread_id = body["thread_id"]
    assert thread_id.startswith("THR-")

    nxt = chat(client, ILYAS, "Total pengeluaran bulan ini berapa?", thread_id=thread_id).json()
    assert nxt["thread_id"] == thread_id
    assert nxt["card"]["title"] == "Total Pengeluaran Bulan Ini"
    assert nxt["card"]["value"] == "Rp3.450.000"
    assert nxt["quota"] == {"limit": 20, "remaining": 18, "used": 2}
    assert nxt["trace"]["steps"][1]["detail"]["history_count"] == 2

    # Email dinormalisasi (huruf besar & spasi) dan thread bisa ditentukan klien
    custom = chat(client, "  ILYAS@Example.com ", "Halo", thread_id="THR-CUSTOM-1").json()
    assert custom["thread_id"] == "THR-CUSTOM-1"
    assert custom["status"] == "completed"

    detail = client.get(f"/api/threads/{thread_id}", params={"user_email": ILYAS})
    assert detail.status_code == 200
    msgs = detail.json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[0]["content"] == "Berapa sisa uang belanja bulan ini?"
    assert msgs[-1]["content"] == "Total pengeluaran keluarga bulan ini Rp3.450.000."


def test_chat_request_validation_and_errors(api):
    client, _ = api
    assert chat(client, ILYAS, "").status_code == 422
    assert client.post("/api/agent/chat", json={"user_email": ILYAS}).status_code == 422
    assert client.post("/api/agent/chat", json={"message": "Halo"}).status_code == 422
    assert chat(client, ILYAS, "x" * 1001).status_code == 422

    unknown = chat(client, "tidak.ada@example.com", "Halo")
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == "Pengguna 'tidak.ada@example.com' tidak ditemukan."

    # Parameter antre thread yang belum ada boleh langsung dipakai
    fresh = chat(client, ILYAS, "Halo", thread_id="THR-ANYAR").json()
    assert fresh["thread_id"] == "THR-ANYAR" and fresh["quota"]["used"] == 1

    # Thread detail: tidak ada / milik orang lain / parameter kurang
    assert client.get("/api/threads/THR-TIDAKADA", params={"user_email": ILYAS}).status_code == 404
    assert client.get("/api/threads/THR-ANYAR", params={"user_email": SITI}).status_code == 403
    assert client.get("/api/threads/THR-ANYAR").status_code == 422


# ------------------------------------------------------------------ approval HITL
def test_draft_approval_endpoint_flow(api):
    client, svc = api
    draft_res = chat(client, ILYAS, "Catat beli kopi 28 ribu").json()
    assert draft_res["status"] == "waiting_approval"
    approval_id = draft_res["approval_id"]
    assert approval_id.startswith("APR-")
    assert draft_res["draft"]["approval_id"] == approval_id
    assert draft_res["draft"]["name"] == "Beli kopi"
    assert draft_res["draft"]["amount"] == 28_000
    assert draft_res["draft"]["kategori"] == "sekunder" and draft_res["draft"]["kategori_label"] == "Sekunder"
    assert draft_res["draft"]["status"] == "pending" and draft_res["draft"]["scope"] == "keluarga"
    assert draft_res["draft"]["is_income"] is False
    assert draft_res["card"] is None
    thread_id = draft_res["thread_id"]

    # Draf belum menulis apa pun ke buku besar
    state = client.get("/api/state").json()
    assert len(state["transactions"]) == 14
    assert [(a["id"], a["status"]) for a in state["approvals"]] == [(approval_id, "pending")]

    # Pengguna lain tidak boleh memutuskan draf ini
    wrong = client.post(f"/api/approvals/{approval_id}/decision", json={"user_email": SITI, "approved": True})
    assert wrong.status_code == 403
    assert wrong.json()["detail"]["code"] == "ROLE_FORBIDDEN"

    # Setujui
    ok = client.post(
        f"/api/approvals/{approval_id}/decision",
        json={"user_email": ILYAS, "approved": True, "note": "Sudah dicek"},
    )
    assert ok.status_code == 200
    approved = ok.json()
    assert approved["status"] == "approved" and approved["idempotent"] is False
    assert approved["draft"]["status"] == "saved" and approved["approval_id"] == approval_id
    assert approved["answer"] == 'Siap, pengeluaran "Beli kopi" sudah kucatat. Sisa uang bebas belanja sekarang Rp422.000.'
    assert approved["card"]["value"] == "Rp422.000"
    assert approved["record"]["name"] == "Beli kopi" and approved["record"]["amount"] == 28_000
    assert approved["record"]["date"] == TODAY.isoformat()

    # Idempoten untuk keputusan sama, konflik untuk keputusan berbeda
    again = client.post(f"/api/approvals/{approval_id}/decision", json={"user_email": ILYAS, "approved": True})
    assert again.status_code == 200 and again.json()["idempotent"] is True
    conflict = client.post(f"/api/approvals/{approval_id}/decision", json={"user_email": ILYAS, "approved": False})
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "ALREADY_DECIDED"

    state = client.get("/api/state").json()
    assert len(state["transactions"]) == 15
    assert state["approvals"][0]["status"] == "approved"
    assert state["approvals"][0]["decision_note"] == "Sudah dicek"

    # Saldo terbaru lewat chat
    after = chat(client, ILYAS, "Berapa sisa uang belanja?").json()
    assert after["card"]["value"] == "Rp422.000"

    # Draf melalui endpoint tidak menambah pesan thread; hanya giliran chat draf tadi
    detail = client.get(f"/api/threads/{thread_id}", params={"user_email": ILYAS}).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]

    # Validasi & tidak ditemukan
    assert client.post(f"/api/approvals/{approval_id}/decision", json={"user_email": ILYAS}).status_code == 422
    missing = client.post("/api/approvals/APR-TIDAKADA/decision", json={"user_email": ILYAS, "approved": True})
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "NOT_FOUND"


def test_reject_flow_and_typed_confirmation_via_api(api):
    client, _ = api
    first = chat(client, ILYAS, "Catat beli kopi 28 ribu").json()
    rejected = client.post(
        f"/api/approvals/{first['approval_id']}/decision", json={"user_email": ILYAS, "approved": False}
    ).json()
    assert rejected["status"] == "rejected"
    assert rejected["draft"]["status"] == "cancelled"
    assert rejected["card"] is None and rejected["record"] is None
    assert rejected["answer"] == 'Baik, draf "Beli kopi" dibatalkan dan tidak dicatat.'
    conflict = client.post(
        f"/api/approvals/{first['approval_id']}/decision", json={"user_email": ILYAS, "approved": True}
    )
    assert conflict.status_code == 409
    assert chat(client, ILYAS, "Berapa sisa uang belanja?").json()["card"]["value"] == "Rp450.000"

    # Konfirmasi lewat ketikan di thread yang sama
    draft = chat(client, ILYAS, "Catat beli kopi 28 ribu").json()
    tid = draft["thread_id"]
    saved = chat(client, ILYAS, "simpan", thread_id=tid).json()
    assert saved["status"] == "completed"
    assert saved["draft"]["status"] == "saved" and saved["draft"]["approval_id"] == draft["approval_id"]
    assert saved["card"]["value"] == "Rp422.000"
    assert saved["approval_id"] == draft["approval_id"]

    # Draf lagi lalu dibatalkan lewat ketikan
    draft2 = chat(client, ILYAS, "Catat beli kopi 28 ribu", thread_id=tid).json()
    assert draft2["approval_id"] != saved["approval_id"]
    cancelled = chat(client, ILYAS, "batal", thread_id=tid).json()
    assert cancelled["draft"]["status"] == "cancelled"
    assert cancelled["draft"]["approval_id"] == draft2["approval_id"]
    assert cancelled["card"] is None
    # Saldo tetap hasil penyimpanan pertama
    assert chat(client, ILYAS, "Berapa sisa uang belanja?").json()["card"]["value"] == "Rp422.000"


# ------------------------------------------------------------------ peran anak
def test_child_role_isolation_via_api(api):
    client, _ = api
    balance = chat(client, ANDI, "Cek sisa jatahku dong").json()
    assert balance["status"] == "completed"
    assert balance["card"]["title"] == "Sisa Jatah Bulan Ini" and balance["card"]["value"] == "Rp550.000"
    child_thread = balance["thread_id"]

    plans = chat(client, ANDI, "Daftar plan keluarga").json()
    assert plans["card"] is None and "hanya dapat diakses oleh Kepala Keluarga atau Pasangan" in plans["answer"]
    assert "Kuliah" not in plans["answer"]

    income = chat(client, ANDI, "Catat pemasukan gaji 1 juta").json()
    assert income["status"] == "completed" and income["draft"] is None
    assert income["answer"] == "Anak hanya dapat mencatat pengeluaran pribadi dari jatah bulanan, bukan pemasukan."

    draft = chat(client, ANDI, "Catat beli boba 15 ribu").json()
    assert draft["status"] == "waiting_approval" and draft["draft"]["scope"] == "pribadi"
    # Kepala keluarga tidak bisa menyimpan draf milik anak
    forbidden = client.post(
        f"/api/approvals/{draft['approval_id']}/decision", json={"user_email": ILYAS, "approved": True}
    )
    assert forbidden.status_code == 403
    saved = client.post(
        f"/api/approvals/{draft['approval_id']}/decision", json={"user_email": ANDI, "approved": True}
    ).json()
    assert saved["status"] == "approved" and saved["card"]["value"] == "Rp535.000"
    assert saved["answer"] == 'Siap, pengeluaran "Beli boba" sudah kucatat. Sisa jatahmu sekarang Rp535.000.'

    # Keuangan keluarga tidak tersentuh; anak tidak bisa memakai thread keluarga
    assert chat(client, ILYAS, "Berapa sisa uang belanja?").json()["card"]["value"] == "Rp450.000"
    intrude = chat(client, ANDI, "Berapa sisa uang belanja?", thread_id=child_thread + "-x")
    assert intrude.status_code == 200  # thread baru miliknya sendiri
    ilyas_thread = chat(client, ILYAS, "Halo").json()["thread_id"]
    hijack = chat(client, ANDI, "Halo", thread_id=ilyas_thread)
    assert hijack.status_code == 403
    assert hijack.json()["detail"]["code"] == "ROLE_FORBIDDEN"


# ------------------------------------------------------------------ kuota
def test_daily_quota_20_then_21st_is_blocked(api):
    client, _ = api
    for i in range(20):
        res = chat(client, ILYAS, "Halo")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "completed"
        assert body["quota"] == {"limit": 20, "remaining": 19 - i, "used": i + 1}

    blocked = chat(client, ILYAS, "Berapa sisa uang belanja?").json()
    assert blocked["status"] == "quota_exceeded"
    assert blocked["answer"] == "Kuota pertanyaan harianmu sudah habis (20 pertanyaan/hari). Coba lagi besok ya."
    assert blocked["card"] is None and blocked["draft"] is None and blocked["approval_id"] is None
    assert blocked["quota"] == {"limit": 20, "remaining": 0, "used": 20}
    assert blocked["trace"]["tool_calls"] == 0

    # Pengguna lain tetap punya kuota 20 sendiri
    other = chat(client, SITI, "Berapa sisa uang belanja?").json()
    assert other["status"] == "completed" and other["quota"] == {"limit": 20, "remaining": 19, "used": 1}


# ------------------------------------------------------------------ SSE
def test_chat_stream_sends_steps_and_final_event(api):
    client, _ = api
    payload = {"user_email": ILYAS, "message": "Catat beli kopi 28 ribu, terus sisaku berapa?"}
    events = []
    with client.stream("POST", "/api/agent/chat/stream", json=payload) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        for line in resp.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: "):]))

    assert events, "SSE harus mengirim minimal satu event"
    assert events[-1]["type"] == "final"
    final = events[-1]["data"]
    assert final["status"] == "waiting_approval"
    assert final["draft"]["name"] == "Beli kopi"
    assert final["card"]["title"] == "Sisa Setelah Draf Disimpan"
    assert final["card"]["value"] == "Rp422.000"
    assert final["quota"] == {"limit": 20, "remaining": 19, "used": 1}

    middle = events[:-1]
    types = {e["type"] for e in middle}
    assert types == {"step", "status"}
    step_titles = [e["step"]["title"] for e in middle if e["type"] == "step"]
    assert "MCP Tool: usulkan_transaksi" in step_titles
    assert "MCP Tool: cek_sisa_anggaran" in step_titles
    statuses = [e["label"] for e in middle if e["type"] == "status"]
    assert "Menjalankan tool usulkan_transaksi..." in statuses

    # Event final juga tercatat di riwayat thread
    detail = client.get(f"/api/threads/{final['thread_id']}", params={"user_email": ILYAS}).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]

    # Pengguna tidak dikenal ditolak sebelum stream dimulai
    bad = client.post("/api/agent/chat/stream", json={"user_email": "x@example.com", "message": "Halo"})
    assert bad.status_code == 404


# ------------------------------------------------------------------ fault & reset demo
def test_fault_toggle_endpoint_and_chat_degradation(api):
    client, _ = api
    draft = chat(client, ILYAS, "Catat beli kopi 28 ribu").json()
    approval_id = draft["approval_id"]

    toggled = client.post("/api/faults/finance_db", json={"enabled": True})
    assert toggled.status_code == 200
    assert toggled.json() == {"service_name": "finance_db", "enabled": True}
    assert client.get("/api/state").json()["faults"][0]["enabled"] is True

    degraded = chat(client, ILYAS, "Berapa sisa uang belanja?").json()
    assert degraded["status"] == "completed"
    assert degraded["card"] is None and degraded["draft"] is None
    assert "gangguan sementara" in degraded["answer"]
    assert degraded["trace"]["retries"] == 1

    blocked_decision = client.post(
        f"/api/approvals/{approval_id}/decision", json={"user_email": ILYAS, "approved": True}
    )
    assert blocked_decision.status_code == 503
    assert "gangguan sementara" in blocked_decision.json()["detail"]

    assert client.post("/api/faults/tidak_ada", json={"enabled": True}).status_code == 404
    assert client.post("/api/faults/finance_db", json={}).status_code == 422

    assert client.post("/api/faults/finance_db", json={"enabled": False}).json()["enabled"] is False
    recovered = chat(client, ILYAS, "Berapa sisa uang belanja?").json()
    assert recovered["card"]["value"] == "Rp450.000"
    approved = client.post(
        f"/api/approvals/{approval_id}/decision", json={"user_email": ILYAS, "approved": True}
    ).json()
    assert approved["status"] == "approved" and approved["card"]["value"] == "Rp422.000"


def test_reset_demo_endpoint(api):
    client, _ = api
    draft = chat(client, ILYAS, "Catat beli kopi 28 ribu").json()
    client.post(f"/api/approvals/{draft['approval_id']}/decision", json={"user_email": ILYAS, "approved": True})
    assert chat(client, ILYAS, "Berapa sisa uang belanja?").json()["card"]["value"] == "Rp422.000"

    reset = client.post("/api/reset-demo")
    assert reset.status_code == 200
    assert reset.json()["status"] == "ok"

    state = client.get("/api/state").json()
    assert len(state["transactions"]) == 14
    assert state["approvals"] == [] and state["usage_daily"] == [] and state["threads"] == []
    fresh = chat(client, ILYAS, "Berapa sisa uang belanja?").json()
    assert fresh["card"]["value"] == "Rp450.000" and fresh["quota"]["used"] == 1


# ------------------------------------------------------------------ MCP
def test_mcp_server_tools_share_business_layer(db_path):
    from app.mcp_server import server as mcp_mod

    original = mcp_mod._service.db_path
    mcp_mod._service.db_path = db_path
    try:
        tools = asyncio.run(mcp_mod.mcp.list_tools())
        assert sorted(t.name for t in tools) == sorted([
            "cek_sisa_anggaran", "ringkas_pengeluaran", "daftar_transaksi", "daftar_plan",
            "usulkan_transaksi", "putuskan_draf", "cari_tips", "reset_demo_hari_ini",
        ])

        # Panggilan lewat protokol MCP (CallToolResult -> JSON)
        proto = asyncio.run(mcp_mod.mcp.call_tool("cek_sisa_anggaran", {"user_email": ILYAS}))
        payload = json.loads(proto.content[0].text)
        assert payload["sisa"] == 450_000 and payload["card"]["value"] == "Rp450.000"

        # Fungsi tool langsung
        assert mcp_mod.cek_sisa_anggaran(ANDI)["sisa"] == 550_000
        assert mcp_mod.ringkas_pengeluaran(ILYAS)["total"] == 3_450_000
        assert mcp_mod.ringkas_pengeluaran(ANDI)["total"] == 450_000
        txs = mcp_mod.daftar_transaksi(ILYAS, limit=3)
        assert len(txs["items"]) == 3 and txs["scope"] == "keluarga"
        child_txs = mcp_mod.daftar_transaksi(ANDI)
        assert child_txs["scope"] == "pribadi" and child_txs["total"] == 450_000
        assert [p["name"] for p in mcp_mod.daftar_plan(ILYAS, kata_kunci="kuliah")["plans"]] == ["Kuliah Anak"]
        assert mcp_mod.cari_tips("dana darurat")["tips"][0]["title"] == "Dana darurat"

        # Aturan peran & HITL tetap berlaku di MCP
        forbidden_plan = mcp_mod.daftar_plan(ANDI)
        assert forbidden_plan["error"] == "ROLE_FORBIDDEN"
        forbidden_income = mcp_mod.usulkan_transaksi(ANDI, jenis="pemasukan", nama="Gaji", nominal=100_000)
        assert forbidden_income["error"] == "ROLE_FORBIDDEN"
        unknown = mcp_mod.cek_sisa_anggaran("tidak.ada@example.com")
        assert unknown["error"] == "NOT_FOUND"

        draft = mcp_mod.usulkan_transaksi(ILYAS, jenis="pengeluaran", nama="Kopi", nominal=28_000)
        assert draft["status"] == "WAITING_APPROVAL"
        approval_id = draft["approval_id"]
        assert mcp_mod.cek_sisa_anggaran(ILYAS)["sisa"] == 450_000  # belum tersimpan
        assert mcp_mod.putuskan_draf(approval_id, SITI, True)["error"] == "ROLE_FORBIDDEN"
        approved = mcp_mod.putuskan_draf(approval_id, ILYAS, True, "lewat MCP")
        assert approved["status"] == "approved" and approved["card"]["value"] == "Rp422.000"
        assert mcp_mod.cek_sisa_anggaran(ILYAS)["sisa"] == 422_000
        assert mcp_mod.putuskan_draf(approval_id, ILYAS, False)["error"] == "ALREADY_DECIDED"

        reset = mcp_mod.reset_demo_hari_ini()
        assert reset["status"] == "ok"
        assert mcp_mod.cek_sisa_anggaran(ILYAS)["sisa"] == 450_000
    finally:
        mcp_mod._service.db_path = original
