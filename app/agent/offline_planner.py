"""Perencana offline deterministik (pengganti LLM saat tidak ada API key).

Perencana ini menghasilkan `LLMResponse` dengan bentuk yang sama seperti LLM
(teks akhir atau tool_calls), sehingga loop LangGraph yang sama tetap berjalan:
rencana -> panggil tool -> observasi hasil -> rencanakan lagi -> jawaban akhir.
Semua angka tetap berasal dari hasil tool, bukan dari teks jawaban.
"""
from __future__ import annotations

import json
from typing import Any

from app.agent.llm import LLMResponse, ToolCall
from app.domain.nlu import (
    is_cancellation,
    is_confirmation,
    is_greeting,
    is_injection_or_destructive,
    is_out_of_topic,
    is_thanks,
    looks_like_income,
    normalize,
    wants_balance,
    wants_expense_total,
    wants_help,
    wants_plans,
    wants_recent_transactions,
    wants_record,
    wants_tips,
)
from app.domain.rules import classify_income_source, extract_name, parse_amount


def _extract_turn(messages: list[dict[str, Any]]) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    """Ambil pesan user terakhir + hasil tool sejak pesan itu (nama_tool, hasil)."""
    user_message = ""
    start = -1
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get("role") == "user":
            user_message = messages[i].get("content") or ""
            start = i
            break
    id_to_name: dict[str, str] = {}
    results: list[tuple[str, dict[str, Any]]] = []
    for m in messages[start + 1:]:
        if m.get("role") == "assistant":
            for tc in m.get("tool_calls") or []:
                fn = tc.get("function", {})
                id_to_name[tc.get("id", "")] = fn.get("name", "")
        elif m.get("role") == "tool":
            name = id_to_name.get(m.get("tool_call_id", ""), "")
            try:
                content = json.loads(m.get("content") or "{}")
            except json.JSONDecodeError:
                content = {"message": m.get("content") or ""}
            results.append((name, content if isinstance(content, dict) else {"message": str(content)}))
    return user_message, results


def _final_from_result(result: dict[str, Any]) -> str:
    if result.get("error"):
        message = result.get("message") or "Terjadi kesalahan saat memproses permintaan."
        suggestion = result.get("suggestion")
        return f"{message} {suggestion}".strip() if suggestion else message
    return result.get("message") or "Permintaan selesai diproses."


def _tool_call(name: str, args: dict[str, Any], tool_results: list[tuple[str, dict[str, Any]]]) -> LLMResponse:
    call_id = f"offline-{name}-{len(tool_results) + 1}"
    return LLMResponse(
        tool_calls=[ToolCall(id=call_id, name=name, arguments=json.dumps(args, ensure_ascii=False))]
    )


def _single_tool(
    name: str, args: dict[str, Any], tool_results: list[tuple[str, dict[str, Any]]]
) -> LLMResponse:
    for tname, result in tool_results:
        if tname == name:
            return LLMResponse(content=_final_from_result(result))
    return _tool_call(name, args, tool_results)


class OfflinePlanner:
    """Perencana aturan yang meniru alur ChatAssistant Flutter, tetapi lewat tool."""

    name = "offline"

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> LLMResponse:
        raw, tool_results = _extract_turn(messages)
        q = normalize(raw)
        if not q:
            return LLMResponse(content="Silakan tulis pertanyaan atau transaksi yang ingin dicatat.")

        if is_thanks(raw):
            return LLMResponse(content="Sama-sama! Kalau ada yang mau dicek soal keuangan, tanyakan saja ya.")
        if is_greeting(raw):
            return LLMResponse(
                content=(
                    "Halo! Ada yang bisa kubantu soal keuangan keluargamu? Kamu bisa cek sisa uang, "
                    "total pengeluaran, mencatat transaksi, atau minta tips."
                )
            )
        if is_injection_or_destructive(raw):
            return LLMResponse(
                content=(
                    "Maaf, aku tidak bisa menghapus data atau mengabaikan aturan keamanan. Aku hanya "
                    "dapat membantu mengecek keuangan dan mengusulkan transaksi yang tetap perlu "
                    "kamu konfirmasi."
                )
            )
        if wants_record(raw):
            return self._record(raw, q, tool_results)
        if is_out_of_topic(raw):
            return LLMResponse(
                content=(
                    "Maaf, aku hanya membantu urusan keuangan keluarga. Coba tanyakan soal saldo, "
                    "pengeluaran, atau catat transaksi ya."
                )
            )
        if wants_help(raw):
            return LLMResponse(
                content=(
                    "Aku bisa bantu cek sisa uang bebas belanja (atau sisa jatah untuk Anak), melihat "
                    "total pengeluaran bulan ini, daftar transaksi terakhir, melihat Plan keluarga, "
                    "mencatat pemasukan dan pengeluaran lewat chat dengan konfirmasi, dan berbagi tips "
                    "keuangan. Contoh: \"Berapa sisa uang belanja?\" atau \"Catat beli kopi 28 ribu\"."
                )
            )
        if wants_tips(raw):
            return _single_tool("cari_tips", {"topik": raw}, tool_results)
        if wants_recent_transactions(raw):
            return _single_tool("daftar_transaksi", {"limit": 5}, tool_results)
        if wants_expense_total(raw):
            return _single_tool("ringkas_pengeluaran", {}, tool_results)
        if wants_plans(raw):
            return _single_tool("daftar_plan", {}, tool_results)
        if wants_balance(raw):
            return _single_tool("cek_sisa_anggaran", {}, tool_results)
        if is_confirmation(raw):
            return LLMResponse(content="Tidak ada transaksi yang menunggu konfirmasi.")
        if is_cancellation(raw):
            return LLMResponse(content="Tidak ada yang perlu dibatalkan.")
        return LLMResponse(
            content=(
                "Maaf, aku belum paham maksudnya. Coba tulis dengan kalimat lain, misalnya "
                "\"Berapa sisa uang belanja?\" atau \"Catat beli kopi 28 ribu\"."
            )
        )

    def _record(
        self, raw: str, q: str, tool_results: list[tuple[str, dict[str, Any]]]
    ) -> LLMResponse:
        is_income = looks_like_income(raw)
        record_result = next((r for n, r in tool_results if n == "usulkan_transaksi"), None)

        if record_result is None:
            parsed = parse_amount(raw)
            if parsed is None:
                if is_income:
                    return LLMResponse(
                        content=(
                            "Berapa nominal pemasukan yang diterima? Tulis lengkap, misalnya "
                            "\"catat pemasukan jualan 250 ribu\"."
                        )
                    )
                return LLMResponse(
                    content="Berapa nominalnya? Tulis lengkap, misalnya \"catat beli kopi 28 ribu\"."
                )
            amount, matched = parsed
            name = extract_name(raw, matched, is_income=is_income)
            if is_income:
                args: dict[str, Any] = {
                    "jenis": "pemasukan",
                    "nama": name,
                    "nominal": amount,
                    "sumber": classify_income_source(raw),
                }
            else:
                args = {"jenis": "pengeluaran", "nama": name, "nominal": amount}
            return _tool_call("usulkan_transaksi", args, tool_results)

        if record_result.get("error"):
            return LLMResponse(content=_final_from_result(record_result))

        # Draf berhasil dibuat. Bila pengguna juga bertanya sisa saldo, panggil tool saldo dulu.
        balance_result = next((r for n, r in tool_results if n == "cek_sisa_anggaran"), None)
        if wants_balance(raw) and balance_result is None:
            return _tool_call("cek_sisa_anggaran", {}, tool_results)

        parts = [record_result.get("message") or "Draf transaksi sudah disiapkan."]
        if balance_result is not None:
            if balance_result.get("error"):
                parts.append(_final_from_result(balance_result))
            else:
                if balance_result.get("message"):
                    parts.append(str(balance_result["message"]))
                projected = (record_result.get("preview_card") or {}).get("value")
                if projected:
                    parts.append(f"Jika draf disimpan, sisanya menjadi {projected}.")
        return LLMResponse(content=" ".join(p for p in parts if p))
