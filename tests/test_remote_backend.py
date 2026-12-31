"""Mode remote: data dari NestJS (dipalsukan dengan httpx.MockTransport)."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent.offline_planner import OfflinePlanner
from app.config import Settings
from app.main import create_app
from app.services import FinanceService
from app.services.remote_finance_service import RemoteFinanceService

AUTH = {"Authorization": "Bearer token-ilyas"}
NOW = "2026-01-01T00:00:00.000Z"


class Backend:
    def __init__(self):
        self.used = 100_000
        self.posts = []
        self.post_error = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        def ok(data, status=200):
            return httpx.Response(status, json={"success": True, "data": data})

        if request.headers.get("Authorization") != AUTH["Authorization"]:
            return httpx.Response(401, json={"message": "Unauthorized"})
        path = request.url.path.removeprefix("/api/v1/")
        if path == "auth/me":
            return ok({"email": "ilyas@gmail.com", "name": "Ilyas", "role": "kepala",
                       "spaceId": "ilyas@gmail.com", "allowance": 0})
        if path == "analysis/summary":
            return ok({
                "totals": {"primer": 0, "sekunder": self.used, "tersier": 0},
                "usage": {"used": self.used},
                "budget": {"baseSisa": 900_000, "extra": 0, "planAllocation": 0, "beforePlan": 900_000,
                           "unallocated": 900_000, "overAllocated": False, "limit": 900_000},
            })
        if path == "transactions" and request.method == "POST":
            if self.post_error:
                raise self.post_error
            body = json.loads(request.content)
            self.posts.append(body)
            self.used += body["amount"]
            return ok({**body, "id": "tx-1", "isPersonal": False,
                       "authorEmail": "ilyas@gmail.com", "createdAt": NOW}, 201)
        return httpx.Response(404, json={"message": "tidak ada"})


@pytest.fixture
def backend():
    return Backend()


@pytest.fixture
def client(tmp_path, backend):
    settings = Settings(_env_file=None, llm_api_key="", backend_api_url="http://nest/api/v1",
                        database_path=str(tmp_path / "remote.db"))
    app = create_app(
        service=FinanceService(settings.db_full_path, settings=settings),
        llm=OfflinePlanner(), settings=settings, backend_transport=httpx.MockTransport(backend),
    )
    with TestClient(app) as test_client:
        yield test_client


def _draft(client):
    res = client.post("/api/agent/chat", headers=AUTH, json={"message": "catat beli kopi 25 ribu"})
    assert res.status_code == 200, res.text
    return res.json()


def _decide(client, approval_id, approved=True):
    return client.post(f"/api/approvals/{approval_id}/decision", headers=AUTH, json={"approved": approved})


def test_balance_comes_from_backend(client):
    res = client.post("/api/agent/chat", headers=AUTH, json={"message": "sisa uang bulan ini berapa?"})
    assert res.json()["card"]["value"] == "Rp800.000"


def test_requires_valid_token(client):
    body = {"message": "halo", "user_email": "ilyas@gmail.com"}
    assert client.post("/api/agent/chat", json=body).status_code == 401
    bad = {"Authorization": "Bearer salah"}
    assert client.post("/api/agent/chat", headers=bad, json=body).status_code == 401


def test_demo_endpoints_closed(client):
    assert client.get("/api/state").status_code == 404
    assert client.post("/api/reset-demo").status_code == 404
    assert client.get("/api/meta").json()["users"] == []


def test_approval_posts_once(client, backend):
    draft = _draft(client)
    assert backend.posts == []
    first = _decide(client, draft["approval_id"]).json()
    assert first["record"]["id"] == "tx-1"
    assert first["card"]["value"] == "Rp775.000"
    assert _decide(client, draft["approval_id"]).json()["idempotent"] is True
    assert len(backend.posts) == 1


def test_reject_never_posts(client, backend):
    draft = _draft(client)
    assert _decide(client, draft["approval_id"], False).json()["status"] == "rejected"
    assert backend.posts == []


def test_retry_allowed_when_request_never_sent(client, backend):
    draft = _draft(client)
    backend.post_error = httpx.ConnectError("mati")
    assert _decide(client, draft["approval_id"]).status_code == 503
    backend.post_error = None
    assert _decide(client, draft["approval_id"]).status_code == 200
    assert len(backend.posts) == 1


def test_no_resend_when_result_unknown(client, backend):
    draft = _draft(client)
    backend.post_error = httpx.ReadTimeout("lama")
    assert _decide(client, draft["approval_id"]).status_code == 503
    backend.post_error = None
    assert _decide(client, draft["approval_id"]).status_code == 409
    assert backend.posts == []


def test_category_summary_from_backend(tmp_path, backend):
    http = httpx.Client(base_url="http://nest/api/v1/", transport=httpx.MockTransport(backend))
    service = RemoteFinanceService(http, "token-ilyas", db_path=tmp_path / "s.db")
    result = service.ringkas_pengeluaran(service.me())
    assert (result["total"], result["sekunder"]) == (100_000, 100_000)
