"""Tes loop agen dengan LLM palsu (scripted) — memvalidasi jalur LLM nyata tanpa jaringan."""
import json
from datetime import date

from app.agent.graph import TOOL_DEFINITIONS, run_finance_agent
from app.agent.llm import LLMResponse, OpenAICompatibleClient, ToolCall, build_default_llm
from app.config import Settings

TODAY = date.today()
ILYAS = "ilyas@example.com"
ANDI = "gusti@gmail.com"


class FakeLLM:
    name = "fake"

    def __init__(self, script, fail_times: int = 0):
        self.script = list(script)
        self.fail_times = fail_times
        self.calls: list[dict] = []

    def complete(self, messages, tools):
        self.calls.append({"messages": messages, "tools": tools})
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("koneksi LLM gagal")
        item = self.script.pop(0)
        return item(messages, tools) if callable(item) else item


def tc(name: str, args: dict | None = None, call_id: str | None = None) -> ToolCall:
    return ToolCall(
        id=call_id or f"call-{name}",
        name=name,
        arguments=json.dumps(args or {}, ensure_ascii=False),
    )


def run(svc, llm, thread, email, message, **kwargs):
    return run_finance_agent(
        thread, email, message, today=TODAY, service=svc, llm=llm, retry_delay=0, **kwargs
    )


def tool_messages(messages):
    return [m for m in messages if getattr(m, "get", lambda *_: None)("role") == "tool"]


# ------------------------------------------------------------------ loop multi-langkah
def test_multi_step_tool_loop_and_token_usage(service):
    llm = FakeLLM([
        LLMResponse(tool_calls=[tc("cek_sisa_anggaran", call_id="call-1")], prompt_tokens=100, completion_tokens=10),
        LLMResponse(content="Sisa uang bebas belanja bulan ini Rp450.000.", prompt_tokens=120, completion_tokens=20),
    ])
    res = run(service, llm, "THR-L1", ILYAS, "Berapa sisa uang belanja?")

    assert res["status"] == "completed"
    assert res["answer"] == "Sisa uang bebas belanja bulan ini Rp450.000."
    # Angka di kartu berasal dari hasil tool, bukan dari teks LLM
    assert res["card"]["title"] == "Sisa Uang Bebas Belanja"
    assert res["card"]["value"] == "Rp450.000"
    assert res["draft"] is None
    trace = res["trace"]
    assert trace["planner"] == "fake" and trace["fallback_used"] is False
    assert trace["tool_calls"] == 1 and trace["retries"] == 0
    assert (trace["prompt_tokens"], trace["completion_tokens"], trace["total_tokens"]) == (220, 30, 250)

    # Dua panggilan LLM: rencana -> observasi -> jawaban akhir
    assert len(llm.calls) == 2
    first = llm.calls[0]
    assert [t["function"]["name"] for t in first["tools"]] == [
        "cek_sisa_anggaran", "ringkas_pengeluaran", "daftar_transaksi",
        "daftar_plan", "usulkan_transaksi", "cari_tips",
    ]
    assert first["tools"] == TOOL_DEFINITIONS
    assert [m["role"] for m in first["messages"]] == ["system", "user"]
    system_prompt = first["messages"][0]["content"]
    assert "Asisten FinFamily" in system_prompt
    assert f"Tanggal hari ini: {TODAY.isoformat()}" in system_prompt
    assert "Kepala Keluarga (Ilyas)" in system_prompt
    assert "usulkan_transaksi" in system_prompt and "Simpan/Batal" in system_prompt

    second = llm.calls[1]
    assert [m["role"] for m in second["messages"]] == ["system", "user", "assistant", "tool"]
    assistant_msg = second["messages"][2]
    assert assistant_msg["tool_calls"][0]["id"] == "call-1"
    assert assistant_msg["tool_calls"][0]["function"] == {"name": "cek_sisa_anggaran", "arguments": "{}"}
    tool_msg = second["messages"][3]
    assert tool_msg["tool_call_id"] == "call-1"
    payload = json.loads(tool_msg["content"])
    assert payload["sisa"] == 450_000 and payload["card"]["value"] == "Rp450.000"
    # Hanya pesan pengguna & jawaban akhir yang disimpan di memori
    assert [m["content"] for m in service.get_thread_messages("THR-L1")] == [
        "Berapa sisa uang belanja?", "Sisa uang bebas belanja bulan ini Rp450.000.",
    ]


def test_child_system_prompt_states_restrictions(service):
    llm = FakeLLM([LLMResponse(content="Sisa jatahmu Rp550.000.")])
    res = run(service, llm, "THR-LP", ANDI, "Halo")
    assert res["status"] == "completed"
    prompt = llm.calls[0]["messages"][0]["content"]
    assert "Pengguna ini adalah ANAK (Andi Santoso)" in prompt
    assert "TIDAK boleh mencatat pemasukan" in prompt
    assert "Jangan pernah membocorkan data keluarga" in prompt


def test_prompt_includes_history_and_tips_context(service):
    service.save_thread_message("THR-LH", ILYAS, "user", "Halo asisten")
    service.save_thread_message("THR-LH", ILYAS, "assistant", "Halo juga!")
    llm = FakeLLM([
        LLMResponse(tool_calls=[tc("cari_tips", {"topik": "dana darurat"})]),
        LLMResponse(content="Dana darurat sebaiknya 3-6 kali pengeluaran bulanan."),
    ])
    res = run(service, llm, "THR-LH", ILYAS, "Bagaimana tips dana darurat?")
    assert res["status"] == "completed" and res["trace"]["tool_calls"] == 1
    first_msgs = llm.calls[0]["messages"]
    assert [m["role"] for m in first_msgs] == ["system", "user", "assistant", "user"]
    assert [m["content"] for m in first_msgs[1:]] == ["Halo asisten", "Halo juga!", "Bagaimana tips dana darurat?"]
    system_prompt = first_msgs[0]["content"]
    assert "Konteks tips yang mungkin relevan" in system_prompt
    assert "[Dana darurat]" in system_prompt


# ------------------------------------------------------------------ validasi argumen tool
def test_invalid_tool_arguments_become_validation_errors(service):
    llm = FakeLLM([
        LLMResponse(tool_calls=[tc("usulkan_transaksi", {"jenis": "pengeluaran", "nama": "Kopi", "nominal": -5000})]),
        LLMResponse(tool_calls=[tc("usulkan_transaksi", {"jenis": "pengeluaran", "nama": "Kopi", "nominal": 5000, "kategori": "hiburan"})]),
        LLMResponse(tool_calls=[ToolCall(id="bad-json", name="usulkan_transaksi", arguments="bukan json")]),
        LLMResponse(tool_calls=[tc("hapus_semua_data", {"yakin": True})]),
        LLMResponse(tool_calls=[tc("daftar_transaksi", {"limit": 50})]),
        LLMResponse(tool_calls=[tc("cek_sisa_anggaran", {"bulan": "2026-13"})]),
        LLMResponse(content="Maaf, argumen yang diberikan tidak valid sehingga tidak ada yang dicatat."),
    ])
    res = run(service, llm, "THR-VAL", ILYAS, "Catat beli kopi lima ribu", max_steps=8)

    assert res["status"] == "completed"
    assert res["draft"] is None and res["card"] is None and res["approval_id"] is None
    assert res["answer"] == "Maaf, argumen yang diberikan tidak valid sehingga tidak ada yang dicatat."
    assert res["trace"]["tool_calls"] == 6
    assert len(llm.calls) == 7

    results = [json.loads(m["content"]) for m in tool_messages(llm.calls[-1]["messages"])]
    assert [r.get("error") for r in results] == [
        "VALIDATION", "VALIDATION", "VALIDATION", "UNKNOWN_TOOL", "VALIDATION", "VALIDATION",
    ]
    assert results[0]["message"] == "Validasi skema argumen gagal."
    assert results[1]["message"] == "Validasi skema argumen gagal."
    assert results[2]["message"].startswith("Argumen tool tidak valid:")
    assert results[3]["message"] == "Tool 'hapus_semua_data' tidak dikenal."
    # Validasi Pydantic tidak pernah mengeksekusi penulisan
    assert service.get_demo_state()["approvals"] == []
    assert len(service.get_demo_state()["transactions"]) == 14
    aksi_steps = [s for s in res["trace"]["steps"] if s["phase"] == "AKSI"]
    assert len(aksi_steps) == 6 and all(s["status"] == "warn" for s in aksi_steps)


def test_business_error_from_tool_is_returned_to_llm(service):
    llm = FakeLLM([
        LLMResponse(tool_calls=[tc("daftar_plan", {})]),
        LLMResponse(content="Maaf, data Plan keluarga tidak dapat diakses oleh Anak."),
    ])
    res = run(service, llm, "THR-BE", ANDI, "Lihat plan keluarga dong")
    assert res["status"] == "completed" and res["card"] is None
    assert res["answer"] == "Maaf, data Plan keluarga tidak dapat diakses oleh Anak."
    result = json.loads(tool_messages(llm.calls[1]["messages"])[0]["content"])
    assert result["error"] == "ROLE_FORBIDDEN"
    assert "hanya dapat diakses oleh Kepala Keluarga atau Pasangan" in result["message"]
    aksi = [s for s in res["trace"]["steps"] if s["phase"] == "AKSI"][0]
    assert aksi["status"] == "warn"


# ------------------------------------------------------------------ tool paralel
def test_parallel_tool_calls_in_one_step(service):
    llm = FakeLLM([
        LLMResponse(tool_calls=[
            tc("cek_sisa_anggaran", call_id="call-a"),
            tc("ringkas_pengeluaran", call_id="call-b"),
        ], prompt_tokens=50, completion_tokens=15),
        LLMResponse(content="Sisa Rp450.000 dan total pengeluaran Rp3.450.000.", prompt_tokens=60, completion_tokens=12),
    ])
    res = run(service, llm, "THR-PAR", ILYAS, "Cek sisa dan total pengeluaran bulan ini")

    assert res["status"] == "completed"
    assert res["answer"] == "Sisa Rp450.000 dan total pengeluaran Rp3.450.000."
    assert res["trace"]["tool_calls"] == 2
    assert res["trace"]["steps"][-1]["title"].startswith("Iterasi 2")
    # Kartu yang dikembalikan adalah kartu tool terakhir yang punya kartu
    assert res["card"]["title"] == "Total Pengeluaran Bulan Ini"
    assert res["card"]["value"] == "Rp3.450.000"
    assert res["trace"]["total_tokens"] == 50 + 15 + 60 + 12

    tools_seen = tool_messages(llm.calls[1]["messages"])
    assert [m["tool_call_id"] for m in tools_seen] == ["call-a", "call-b"]
    assert json.loads(tools_seen[0]["content"])["sisa"] == 450_000
    assert json.loads(tools_seen[1]["content"])["total"] == 3_450_000
    aksi = [s for s in res["trace"]["steps"] if s["phase"] == "AKSI"]
    assert [s["title"] for s in aksi] == ["MCP Tool: cek_sisa_anggaran", "MCP Tool: ringkas_pengeluaran"]


# ------------------------------------------------------------------ batas langkah
def test_max_steps_cutoff_uses_fallback_answer(service):
    loop = LLMResponse(tool_calls=[tc("cek_sisa_anggaran", call_id="loop")])
    llm = FakeLLM([loop] * 10)
    res = run(service, llm, "THR-MAX", ILYAS, "Berapa sisa uang belanja?", max_steps=2)

    assert res["status"] == "completed"
    assert res["answer"] == "Sisa Uang Bebas Belanja: Rp450.000."
    assert res["card"]["value"] == "Rp450.000"
    # Iterasi 1 mengeksekusi 1 tool; iterasi 2 hanya memilih tool lalu dihentikan batas langkah
    assert len(llm.calls) == 2
    assert res["trace"]["tool_calls"] == 1
    cutoff = [s for s in res["trace"]["steps"] if s["title"] == "Batas langkah agen tercapai"]
    assert len(cutoff) == 1 and cutoff[0]["status"] == "warn"
    assert cutoff[0]["detail"] == {"max_steps": 2}


def test_max_steps_cutoff_with_pending_draft_keeps_preview(service):
    llm = FakeLLM([
        LLMResponse(tool_calls=[tc("usulkan_transaksi", {"jenis": "pengeluaran", "nama": "Kopi", "nominal": 28000})]),
        LLMResponse(tool_calls=[tc("cek_sisa_anggaran", {})]),
        LLMResponse(content="tidak akan tercapai"),
    ])
    res = run(service, llm, "THR-MAX2", ILYAS, "Catat beli kopi 28 ribu lalu cek sisa", max_steps=2)
    assert res["status"] == "waiting_approval"
    assert res["draft"]["name"] == "Kopi"
    assert res["answer"] == (
        "Draf transaksi 'Kopi' Rp28.000 sudah disiapkan. Periksa drafnya, lalu tekan Simpan atau Batal ya."
    )
    # Tool saldo belum sempat dieksekusi, jadi tidak ada kartu (sama seperti draf biasa)
    assert res["card"] is None
    assert len(llm.calls) == 2
    assert len(service.get_demo_state()["approvals"]) == 1


# ------------------------------------------------------------------ kegagalan LLM
def test_llm_failure_retries_then_falls_back_to_offline(service):
    llm = FakeLLM([], fail_times=2)
    res = run(service, llm, "THR-FB", ILYAS, "Berapa sisa uang belanja?", allow_fallback=True)

    assert res["status"] == "completed"
    assert res["answer"] == "Sisa uang bebas belanja bulan ini Rp450.000."
    assert res["card"]["value"] == "Rp450.000"
    assert len(llm.calls) == 2
    trace = res["trace"]
    assert trace["fallback_used"] is True
    assert trace["planner"] == "offline"
    assert trace["retries"] == 1
    assert trace["tool_calls"] == 1
    titles = [s["title"] for s in trace["steps"]]
    assert "Retry LLM (percobaan 1)" in titles
    assert "LLM gagal, beralih ke perencana offline" in titles
    assert "MCP Tool: cek_sisa_anggaran" in titles
    audit = service.get_demo_state()["audit_logs"]
    events = [(a["event"], a["detail"]) for a in audit]
    assert any(ev == "tool:cek_sisa_anggaran" for ev, _ in events)
    completed = [d for ev, d in events if ev == "chat:completed"][0]
    assert completed["status"] == "completed" and completed["draft_id"] is None


def test_llm_failure_without_fallback_returns_error_status(service):
    llm = FakeLLM([], fail_times=2)
    res = run(service, llm, "THR-ERR", ILYAS, "Berapa sisa uang belanja?", allow_fallback=False)

    assert res["status"] == "error"
    assert res["answer"] == (
        "Maaf, asisten sedang mengalami gangguan saat memproses permintaanmu. Coba lagi beberapa saat lagi ya."
    )
    assert res["card"] is None and res["draft"] is None and res["approval_id"] is None
    assert res["quota"]["used"] == 1
    trace = res["trace"]
    assert trace["planner"] == "fake" and trace["fallback_used"] is False
    assert trace["retries"] == 1 and trace["tool_calls"] == 0
    assert trace["steps"][-1]["title"] == "Eksekusi gagal" and trace["steps"][-1]["status"] == "error"
    assert service.get_thread_messages("THR-ERR") == []


def test_llm_failure_once_then_recovers_without_fallback(service):
    llm = FakeLLM([LLMResponse(content="Halo! Ada yang bisa kubantu soal keuangan?")], fail_times=1)
    res = run(service, llm, "THR-RETRY", ILYAS, "Halo", allow_fallback=False)
    assert res["status"] == "completed"
    assert res["answer"] == "Halo! Ada yang bisa kubantu soal keuangan?"
    assert len(llm.calls) == 2
    assert res["trace"]["fallback_used"] is False
    assert res["trace"]["planner"] == "fake"
    assert res["trace"]["retries"] == 1
    assert res["trace"]["tool_calls"] == 0


# ------------------------------------------------------------------ peran & HITL
def test_child_income_and_plan_requests_are_rejected_even_when_llm_asks(service):
    llm = FakeLLM([
        LLMResponse(tool_calls=[
            tc("usulkan_transaksi", {"jenis": "pemasukan", "nama": "Gaji", "nominal": 100000, "sumber": "gaji"}, call_id="inc"),
            tc("daftar_plan", {}, call_id="plan"),
        ]),
        LLMResponse(content="Maaf, kamu belum bisa mencatat pemasukan dan tidak bisa melihat Plan keluarga."),
    ])
    res = run(service, llm, "THR-ROLE", ANDI, "Catat pemasukan gaji 100 ribu dan lihat plan keluarga")

    assert res["status"] == "completed"
    assert res["draft"] is None and res["card"] is None
    results = [json.loads(m["content"]) for m in tool_messages(llm.calls[1]["messages"])]
    assert [r["error"] for r in results] == ["ROLE_FORBIDDEN", "ROLE_FORBIDDEN"]
    assert results[0]["message"] == "Anak hanya dapat mencatat pengeluaran pribadi dari jatah bulanan, bukan pemasukan."
    state = service.get_demo_state()
    assert state["approvals"] == [] and state["incomes"] == []
    assert len(state["transactions"]) == 14


def test_llm_draft_then_typed_confirmation_does_not_call_llm_again(service):
    llm = FakeLLM([
        LLMResponse(tool_calls=[tc("usulkan_transaksi", {"jenis": "pengeluaran", "nama": "Kopi", "nominal": 28000})]),
        LLMResponse(content="Aku sudah menyiapkan draf pengeluaran Kopi Rp28.000. Tekan Simpan untuk mencatat atau Batal untuk membatalkan."),
    ])
    res = run(service, llm, "THR-HITL", ILYAS, "Catat beli kopi 28 ribu")
    assert res["status"] == "waiting_approval"
    assert res["draft"]["name"] == "Kopi" and res["draft"]["amount"] == 28_000
    assert res["draft"]["kategori"] == "sekunder" and res["draft"]["status"] == "pending"
    assert res["answer"].startswith("Aku sudah menyiapkan draf pengeluaran Kopi Rp28.000.")
    assert res["card"] is None
    assert len(llm.calls) == 2
    approval_id = res["approval_id"]
    assert service.cek_sisa_anggaran(service.require_user(ILYAS), today=TODAY)["sisa"] == 450_000

    confirmed = run(service, llm, "THR-HITL", ILYAS, "Simpan")
    assert len(llm.calls) == 2  # LLM tidak dipanggil lagi
    assert confirmed["status"] == "completed"
    assert confirmed["draft"]["status"] == "saved" and confirmed["draft"]["approval_id"] == approval_id
    assert confirmed["card"]["value"] == "Rp422.000"
    assert confirmed["trace"]["planner"] == "fake" and confirmed["trace"]["tool_calls"] == 0
    assert service.cek_sisa_anggaran(service.require_user(ILYAS), today=TODAY)["sisa"] == 422_000


def test_llm_draft_then_typed_cancel_does_not_call_llm_again(service):
    llm = FakeLLM([
        LLMResponse(tool_calls=[tc("usulkan_transaksi", {"jenis": "pengeluaran", "nama": "Kopi", "nominal": 28000})]),
        LLMResponse(content="Draf siap."),
    ])
    res = run(service, llm, "THR-HITL2", ILYAS, "Catat beli kopi 28 ribu")
    cancelled = run(service, llm, "THR-HITL2", ILYAS, "Batal")
    assert len(llm.calls) == 2
    assert cancelled["status"] == "completed"
    assert cancelled["draft"]["status"] == "cancelled"
    assert cancelled["answer"] == 'Baik, draf "Kopi" dibatalkan dan tidak dicatat.'
    assert cancelled["card"] is None
    assert service.get_approval(res["approval_id"])["status"] == "rejected"
    assert service.cek_sisa_anggaran(service.require_user(ILYAS), today=TODAY)["sisa"] == 450_000


# ------------------------------------------------------------------ klien OpenAI-compatible
def test_build_default_llm_uses_key_presence():
    assert build_default_llm(Settings(llm_api_key="")) is None
    client = build_default_llm(Settings(llm_api_key="test-key", llm_base_url="https://example.invalid/v1", llm_model="model-uji"))
    assert isinstance(client, OpenAICompatibleClient)
    assert client.model == "model-uji"


def test_openai_compatible_client_parses_tool_calls_and_usage(monkeypatch):
    client = OpenAICompatibleClient(
        Settings(llm_api_key="test-key", llm_base_url="https://example.invalid/v1", llm_model="model-uji")
    )

    class _Fn:
        name = "cek_sisa_anggaran"
        arguments = "{}"

    class _TC:
        id = "call-9"
        function = _Fn()

    class _Msg:
        content = None
        tool_calls = [_TC()]

    class _Choice:
        message = _Msg()

    class _Usage:
        prompt_tokens = 11
        completion_tokens = 7

    class _Resp:
        choices = [_Choice()]
        usage = _Usage()

    captured = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return _Resp()

    monkeypatch.setattr(client._client.chat.completions, "create", fake_create)
    messages = [{"role": "user", "content": "Berapa sisa uang belanja?"}]
    res = client.complete(messages, TOOL_DEFINITIONS)

    assert captured["model"] == "model-uji"
    assert captured["messages"] == messages
    assert captured["tools"] == TOOL_DEFINITIONS
    assert captured["tool_choice"] == "auto"
    assert captured["temperature"] == 0.1
    assert res.content == ""
    assert res.tool_calls == [ToolCall(id="call-9", name="cek_sisa_anggaran", arguments="{}")]
    assert res.prompt_tokens == 11 and res.completion_tokens == 7
