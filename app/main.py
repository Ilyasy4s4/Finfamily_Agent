"""API FastAPI FinFamily Agentic AI (standalone; siap disambungkan ke Flutter/NestJS)."""
from __future__ import annotations

import json
import queue
import threading
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent.graph import new_thread_id, run_finance_agent
from app.agent.llm import LLMClient
from app.agent.offline_planner import OfflinePlanner
from app.config import Settings, get_settings
from app.db.database import init_db
from app.db.seed import seed_db
from app.services.finance_service import (
    BusinessRuleError,
    FinanceService,
    ServiceUnavailableError,
)
from app.services.remote_finance_service import RemoteAuthError, RemoteFinanceService

VERSION = "0.1.0"


class ChatRequest(BaseModel):
    user_email: str | None = Field(default=None, min_length=3, max_length=120, description="Wajib pada mode demo; diabaikan bila BACKEND_API_URL diisi (identitas dari JWT).")
    message: str = Field(min_length=1, max_length=1000)
    thread_id: str | None = Field(default=None, max_length=64, description="Opsional; kosongkan untuk memulai percakapan baru.")


class ApprovalDecisionRequest(BaseModel):
    user_email: str | None = Field(default=None, min_length=3, max_length=120)
    approved: bool
    note: str = Field(default="", max_length=300)


class FaultToggle(BaseModel):
    enabled: bool


def _http_error(exc: BusinessRuleError) -> HTTPException:
    status = {"NOT_FOUND": 404, "ROLE_FORBIDDEN": 403, "ALREADY_DECIDED": 409}.get(exc.code, 400)
    return HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message})


def _planner_info(llm: LLMClient | None, settings: Settings) -> tuple[str, str]:
    if llm is not None:
        if isinstance(llm, OfflinePlanner):
            return "offline", "offline-planner"
        return "llm", getattr(llm, "model", settings.llm_model)
    if settings.llm_api_key:
        return "llm", settings.llm_model
    return "offline", "offline-planner"


def create_app(
    service: FinanceService | None = None,
    llm: LLMClient | None = None,
    settings: Settings | None = None,
    backend_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    if service is None:
        svc_settings = settings or get_settings()
        svc = FinanceService(db_path=svc_settings.db_full_path, settings=svc_settings)
    else:
        svc = service
        svc_settings = settings or svc.settings

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        init_db(svc.db_path)
        if svc_settings.seed_on_start:
            seed_db(svc.db_path)
        yield

    app = FastAPI(
        title="FinFamily Agentic AI",
        description="Asisten keuangan keluarga agentic: LangGraph + tool calling + HITL + MCP.",
        version=VERSION,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.service = svc

    remote = bool(svc_settings.backend_api_url.strip())
    http = (
        httpx.Client(
            base_url=svc_settings.backend_api_url.strip().rstrip("/") + "/",
            timeout=svc_settings.backend_timeout_seconds,
            transport=backend_transport,
        )
        if remote
        else None
    )

    def request_service(authorization: str | None = Header(default=None)) -> FinanceService:
        """Mode remote: layanan per-request yang membawa JWT milik pemanggil."""
        if http is None:
            return svc
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise RemoteAuthError("Sesi tidak valid. Silakan login kembali.")
        return RemoteFinanceService(http, token.strip(), db_path=svc.db_path, settings=svc_settings)

    def demo_only() -> None:
        """Endpoint demo membuka data semua pengguna, jadi ditutup pada mode remote."""
        if remote:
            raise HTTPException(status_code=404, detail="Tidak tersedia.")

    @app.exception_handler(RemoteAuthError)
    def _on_auth_error(_: Request, exc: RemoteAuthError):
        return JSONResponse(status_code=401, content={"detail": str(exc)})

    @app.exception_handler(ServiceUnavailableError)
    def _on_unavailable(_: Request, exc: ServiceUnavailableError):
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(BusinessRuleError)
    def _on_business_error(_: Request, exc: BusinessRuleError):
        error = _http_error(exc)
        return JSONResponse(status_code=error.status_code, content={"detail": error.detail})

    def _identity(service: FinanceService, email: str | None) -> str:
        if isinstance(service, RemoteFinanceService):
            return service.me()["email"]
        if not email:
            raise HTTPException(status_code=422, detail="user_email wajib diisi.")
        return email.strip().lower()

    def _require_user(service: FinanceService, email: str | None) -> dict:
        email = _identity(service, email)
        user = service.get_user(email)
        if user is None:
            raise HTTPException(status_code=404, detail=f"Pengguna '{email}' tidak ditemukan.")
        return user

    def _check_thread(thread_id: str | None, email: str) -> str:
        tid = thread_id or new_thread_id()
        owner = svc.get_thread_owner(tid)
        if owner is not None and owner != email:
            raise HTTPException(
                status_code=403,
                detail={"code": "ROLE_FORBIDDEN", "message": "Thread percakapan ini milik pengguna lain."},
            )
        return tid

    # ------------------------------------------------------------------ info
    @app.get("/")
    def root():
        return {
            "service": "FinFamily Agentic AI",
            "version": VERSION,
            "docs": "/docs",
            "meta": "/api/meta",
            "chat": "POST /api/agent/chat",
            "chat_stream": "POST /api/agent/chat/stream",
            "approval_decision": "POST /api/approvals/{approval_id}/decision",
        }

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/meta")
    def meta():
        mode, model = _planner_info(llm, svc_settings)
        return {
            "service": "FinFamily Agentic AI",
            "version": VERSION,
            "llm_mode": mode,
            "model": model,
            "max_agent_steps": svc_settings.max_agent_steps,
            "daily_question_limit": svc_settings.daily_question_limit,
            "large_expense_threshold": svc_settings.large_expense_threshold,
            "max_history_messages": svc_settings.max_history_messages,
            "fault_services": [f["service_name"] for f in svc.list_faults()],
            "data_source": "backend" if remote else "demo",
            "users": [] if remote else [
                {"email": u["email"], "name": u["name"], "role": u["role"]} for u in svc.list_users()
            ],
        }

    @app.get("/api/state", dependencies=[Depends(demo_only)])
    def state():
        return svc.get_demo_state()

    @app.get("/api/threads/{thread_id}")
    def thread_detail(
        thread_id: str,
        user_email: str | None = Query(default=None, min_length=3, max_length=120),
        service: FinanceService = Depends(request_service),
    ):
        email = _identity(service, user_email)
        owner = svc.get_thread_owner(thread_id)
        if owner is None:
            raise HTTPException(status_code=404, detail="Thread tidak ditemukan.")
        if owner != email:
            raise HTTPException(status_code=403, detail="Thread ini milik pengguna lain.")
        return {
            "thread_id": thread_id,
            "user_email": owner,
            "messages": svc.get_thread_messages(thread_id, limit=100),
        }

    # ------------------------------------------------------------------ agent
    @app.post("/api/agent/chat")
    def chat(req: ChatRequest, service: FinanceService = Depends(request_service)):
        user = _require_user(service, req.user_email)
        tid = _check_thread(req.thread_id, user["email"])
        try:
            return run_finance_agent(
                thread_id=tid,
                user_email=user["email"],
                user_message=req.message,
                service=service,
                llm=llm,
                daily_limit=svc_settings.daily_question_limit,
                max_steps=svc_settings.max_agent_steps,
            )
        except BusinessRuleError as exc:
            raise _http_error(exc)
        except ServiceUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc))

    @app.post("/api/agent/chat/stream")
    def chat_stream(req: ChatRequest, service: FinanceService = Depends(request_service)):
        """SSE: event `step`/`status` tiap langkah agen, lalu `final` berisi respons lengkap."""
        user = _require_user(service, req.user_email)
        tid = _check_thread(req.thread_id, user["email"])
        event_q: queue.Queue[dict | None] = queue.Queue()

        def worker() -> None:
            try:
                result = run_finance_agent(
                    thread_id=tid,
                    user_email=user["email"],
                    user_message=req.message,
                    service=service,
                    llm=llm,
                    daily_limit=svc_settings.daily_question_limit,
                    max_steps=svc_settings.max_agent_steps,
                    on_event=lambda ev: event_q.put(ev),
                )
                event_q.put({"type": "final", "data": result})
            except Exception as exc:  # error tak terduga dikirim sebagai event
                event_q.put({"type": "error", "message": str(exc)})
            finally:
                event_q.put(None)

        threading.Thread(target=worker, daemon=True).start()

        def generate():
            while True:
                item = event_q.get()
                if item is None:
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False, default=str)}\n\n"

        return StreamingResponse(generate(), media_type="text/event-stream")

    @app.post("/api/approvals/{approval_id}/decision")
    def decide_approval(
        approval_id: str,
        body: ApprovalDecisionRequest,
        service: FinanceService = Depends(request_service),
    ):
        email = _identity(service, body.user_email)
        try:
            return service.resolve_approval(
                approval_id=approval_id,
                user_email=email,
                approved=body.approved,
                note=body.note,
            )
        except BusinessRuleError as exc:
            raise _http_error(exc)
        except ServiceUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc))

    # ------------------------------------------------------------------ demo
    @app.post("/api/faults/{service_name}", dependencies=[Depends(demo_only)])
    def toggle_fault(service_name: str, body: FaultToggle):
        try:
            return svc.set_fault(service_name, body.enabled)
        except BusinessRuleError as exc:
            raise _http_error(exc)

    @app.post("/api/reset-demo", dependencies=[Depends(demo_only)])
    def reset_demo():
        svc.reset_demo()
        return {"status": "ok", "message": "Database demo berhasil direset ke kondisi awal."}

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    _settings = get_settings()
    uvicorn.run("app.main:app", host=_settings.app_host, port=_settings.app_port, reload=True)
