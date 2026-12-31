"""FinanceService yang memakai NestJS/Postgres sebagai sumber data keuangan.

Satu instance per request, membawa JWT pengguna. Thread, draf, kuota, dan audit
tetap di SQLite milik agen; angka keuangan dan penulisan transaksi lewat NestJS.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

import httpx

from app.domain.rules import KATEGORI_LABELS
from app.services.finance_service import (
    BusinessRuleError,
    FinanceService,
    NotFoundError,
    ServiceUnavailableError,
)


class RemoteAuthError(Exception):
    """JWT tidak ada, tidak valid, atau kedaluwarsa."""


class UncertainWriteError(ServiceUnavailableError):
    """Permintaan tulis mungkin sudah diterima backend, hasilnya tidak diketahui."""


_UNCERTAIN_MESSAGE = (
    "Belum pasti apakah transaksi ini tersimpan. Cek Riwayat dulu sebelum mencatat ulang."
)


class RemoteFinanceService(FinanceService):
    def __init__(self, http: httpx.Client, token: str, **kwargs: Any):
        super().__init__(**kwargs)
        self._client = http
        self._headers = {"Authorization": f"Bearer {token}"}
        self._me: dict[str, Any] | None = None

    # ------------------------------------------------------------------ HTTP
    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        is_write = method != "GET"
        try:
            res = self._client.request(method, path, headers=self._headers, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:  # pasti belum terkirim
            raise ServiceUnavailableError("Server FinFamily tidak dapat dihubungi.") from exc
        except httpx.HTTPError as exc:
            error = UncertainWriteError if is_write else ServiceUnavailableError
            raise error("Server FinFamily tidak merespons.") from exc

        try:
            body = res.json()
        except ValueError:
            body = None
        if res.is_success and isinstance(body, dict) and "data" in body:
            return body["data"]

        message = body.get("message") if isinstance(body, dict) else None
        if isinstance(message, list):
            message = "; ".join(str(m) for m in message)
        message = str(message or "Permintaan ditolak server FinFamily.")
        if res.status_code == 401:
            raise RemoteAuthError(message)
        if res.status_code == 403:
            raise BusinessRuleError(message, code="ROLE_FORBIDDEN")
        if res.status_code == 404:
            raise NotFoundError(message)
        if 400 <= res.status_code < 500:
            raise BusinessRuleError(message, code="VALIDATION")
        error = UncertainWriteError if is_write else ServiceUnavailableError
        raise error("Server FinFamily sedang mengalami gangguan.")

    # ------------------------------------------------------------------ pengguna
    def me(self) -> dict[str, Any]:
        if self._me is None:
            data = self._request("GET", "auth/me")
            self._me = {
                "email": data["email"].strip().lower(),
                "name": data["name"],
                "role": data["role"],
                "space_id": data["spaceId"],
                "allowance": int(data.get("allowance") or 0),
            }
        return self._me

    def get_user(self, email: str) -> dict[str, Any] | None:
        user = self.me()
        return user if (email or "").strip().lower() == user["email"] else None

    # ------------------------------------------------------------------ baca
    def balance_state(self, user: dict[str, Any], month_first: date, today: date) -> dict[str, Any]:
        month_key = month_first.strftime("%Y-%m")
        if user["role"] == "anak":
            data = self._request("GET", "analysis/child", params={"month": month_key})
            jatah, used = int(data["allowance"]), int(data["usage"]["used"])
            return {
                "role": "anak", "scope": "pribadi", "month": month_key,
                "jatah": jatah, "terpakai": used, "sisa": jatah - used,
            }
        data = self._request("GET", "analysis/summary", params={"month": month_key})
        budget, used = data["budget"], int(data["usage"]["used"])
        return {
            "role": user["role"], "scope": "keluarga", "month": month_key,
            "base_sisa": budget["baseSisa"],
            "extra": budget["extra"],
            "plan_allocation": budget["planAllocation"],
            "before_plan": budget["beforePlan"],
            "unallocated": budget["unallocated"],
            "over_allocated": budget["overAllocated"],
            "limit": budget["limit"],
            "terpakai": used,
            "sisa": budget["limit"] - used,
        }

    def _category_sums(self, user: dict[str, Any], month_key: str) -> dict[str, int]:
        path = "analysis/child" if user["role"] == "anak" else "analysis/summary"
        totals = self._request("GET", path, params={"month": month_key})["totals"]
        return {k: int(totals.get(k, 0)) for k in ("primer", "sekunder", "tersier")}

    def _transaction_items(
        self, user: dict[str, Any], month_key: str, kategori: str | None, limit: int
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"month": month_key, "limit": limit}
        if kategori:
            params["kategori"] = kategori
        data = self._request("GET", "transactions", params=params)
        return [
            {
                "id": t["id"],
                "name": t["name"],
                "amount": int(t["amount"]),
                "kategori": t["kategori"],
                "kategori_label": KATEGORI_LABELS[t["kategori"]],
                "is_personal": bool(t["isPersonal"]),
                "date": t["date"],
                "member_email": t["authorEmail"],
                "author_name": t["authorName"],
            }
            for t in data["items"]
        ]

    def _plan_items(self, user: dict[str, Any], today: date) -> list[dict[str, Any]]:
        data = self._request("GET", "plans", params={"month": today.strftime("%Y-%m")})
        return [
            {
                "id": p["id"],
                "goal": p["goal"],
                "name": p["name"],
                "target_amount": p["targetAmount"],
                "deadline": p["deadline"],
                "saved": p["saved"],
                "remaining": p["remaining"],
                "monthly_need": p["monthlyNeed"],
                "months_left": p["monthsLeft"],
                "progress": p["progress"],
                "status": p["statusLabel"],
            }
            for p in data["items"]
        ]

    # ------------------------------------------------------------------ tulis (HITL)
    def _record_from_view(
        self, view: dict[str, Any], user: dict[str, Any], kind: str, name: str | None = None
    ) -> dict[str, Any]:
        """Bentuk record lama yang dipakai Flutter untuk memperbarui cache."""
        record = {
            "id": view["id"],
            "space_id": user["space_id"],
            "member_email": view.get("authorEmail") or user["email"],
            "name": name or view.get("name") or view.get("note") or view.get("sourceLabel"),
            "amount": view["amount"],
            "date": view["date"],
            "created_at": view["createdAt"],
            "kind": kind,
        }
        if kind == "pengeluaran":
            record.update(kategori=view["kategori"], is_personal=view["isPersonal"])
        else:
            record.update(source=view["source"], spending_allocation=view["spendingAllocation"])
        return record

    def _post_record(self, payload: dict[str, Any]) -> dict[str, Any]:
        if payload["kind"] == "pengeluaran":
            body = {k: payload[k] for k in ("name", "amount", "kategori", "date")}
            body["note"] = "Dicatat lewat Asisten FinFamily"
            return self._request("POST", "transactions", json=body)
        body = {
            "amount": payload["amount"],
            "source": payload["source"],
            "date": payload["date"],
            "note": payload["name"],
            "spendingAllocation": payload["spending_allocation"],
        }
        return self._request("POST", "incomes", json=body)

    def _set_approval(self, sql: str, params: tuple[Any, ...]) -> int:
        with self._tx() as conn:
            return conn.execute(sql, params).rowcount

    def resolve_approval(
        self,
        approval_id: str,
        user_email: str,
        approved: bool,
        note: str = "",
        today: date | None = None,
    ) -> dict[str, Any]:
        user = self.me()
        approval = self.get_approval(approval_id)
        if approval is None:
            raise NotFoundError(f"Draf transaksi {approval_id} tidak ditemukan.")
        if approval["user_email"] != user["email"]:
            raise BusinessRuleError("Draf ini bukan milik pengguna tersebut.", code="ROLE_FORBIDDEN")
        payload = json.loads(approval["payload"])
        kind = payload["kind"]
        wanted = "approved" if approved else "rejected"
        idempotent = approval["status"] != "pending"
        view: dict[str, Any] | None = None

        if idempotent:
            if approval["status"] != wanted:
                raise BusinessRuleError("Draf ini sudah diputuskan sebelumnya.", code="ALREADY_DECIDED")
        else:
            if approved and approval["space_id"] != user["space_id"]:
                raise BusinessRuleError(
                    "Keluarga aktifmu sudah berganti. Buat draf baru ya.", code="VALIDATION"
                )
            now = datetime.now().replace(microsecond=0).isoformat()
            # `decided_at` dipakai sebagai kunci agar satu draf tidak terkirim dua kali.
            claimed = self._set_approval(
                "UPDATE approvals SET decided_at = ?, decision_note = ? "
                "WHERE id = ? AND status = 'pending' AND decided_at IS NULL",
                (now, note, approval_id),
            )
            if not claimed:
                raise BusinessRuleError(_UNCERTAIN_MESSAGE, code="ALREADY_DECIDED")
            if approved:
                try:
                    view = self._post_record(payload)
                except UncertainWriteError:
                    self.log_audit(user["email"], "approval:uncertain", {"approval_id": approval_id})
                    raise ServiceUnavailableError(_UNCERTAIN_MESSAGE)
                except Exception:  # backend pasti tidak menyimpan: boleh dicoba lagi
                    self._set_approval("UPDATE approvals SET decided_at = NULL WHERE id = ?", (approval_id,))
                    raise
            self._set_approval(
                "UPDATE approvals SET status = ?, result_id = ? WHERE id = ?",
                (wanted, view["id"] if view else None, approval_id),
            )
            self.log_audit(
                user["email"], f"approval:{wanted}",
                {"approval_id": approval_id, "summary": approval["summary"]}, approval["thread_id"],
            )

        draft = self._draft_from_approval(approval, "saved" if approved else "cancelled")
        result = {
            "approval_id": approval_id,
            "status": wanted,
            "idempotent": idempotent,
            "answer": f'Baik, draf "{payload["name"]}" dibatalkan dan tidak dicatat.',
            "card": None,
            "draft": draft,
            "record": None,
        }
        if not approved:
            return result

        # Data sudah tersimpan: kegagalan membaca ulang tidak boleh dilaporkan sebagai gagal simpan.
        result["answer"] = f'Siap, "{payload["name"]}" sudah dicatat.'
        try:
            if view is None and approval.get("result_id"):
                resource = "transactions" if kind == "pengeluaran" else "incomes"
                view = self._request("GET", f"{resource}/{approval['result_id']}")
            if view is not None:
                result["record"] = self._record_from_view(view, user, kind, payload["name"])
            today = today or date.today()
            ref_month = str(payload.get("date") or today.isoformat())[:7]
            card = self.cek_sisa_anggaran(user, bulan=ref_month, today=today)["card"]
            result["card"] = card
            result["answer"] = self._confirmation_answer(user, kind, payload["name"], card["value"])
        except (BusinessRuleError, ServiceUnavailableError, RemoteAuthError):
            pass
        return result
