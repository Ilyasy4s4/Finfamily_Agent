import os
import tempfile
from datetime import date
from pathlib import Path

# Atur environment SEBELUM modul app diimpor supaya tes tidak menyentuh DB/LLM asli.
_TMP = tempfile.mkdtemp(prefix="finfamily-agent-test-")
os.environ["DATABASE_PATH"] = str(Path(_TMP) / "default.db")
os.environ["LLM_API_KEY"] = ""
os.environ["TOOL_RETRY_DELAY_SECONDS"] = "0"
os.environ["SEED_ON_START"] = "true"

import pytest  # noqa: E402

from app.agent.offline_planner import OfflinePlanner  # noqa: E402
from app.db.seed import seed_db  # noqa: E402
from app.services import FinanceService  # noqa: E402

TODAY = date.today()


@pytest.fixture
def db_path(tmp_path) -> Path:
    path = tmp_path / "finfamily_test.db"
    seed_db(path, today=TODAY, force=True)
    return path


@pytest.fixture
def service(db_path) -> FinanceService:
    return FinanceService(db_path)


@pytest.fixture
def offline() -> OfflinePlanner:
    return OfflinePlanner()
