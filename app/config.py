from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM OpenAI-compatible (Groq default, bisa Gemini/OpenRouter via .env)
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str = ""
    llm_model: str = "openai/gpt-oss-20b"
    llm_timeout_seconds: float = 45.0
    agent_offline_fallback: bool = True

    # Server
    app_host: str = "127.0.0.1"
    app_port: int = 8000

    # Agent & guardrails
    max_agent_steps: int = 6
    daily_question_limit: int = 20
    large_expense_threshold: int = 1_000_000
    tool_retry_delay_seconds: float = 0.35
    max_history_messages: int = 16

    # Backend NestJS. Bila diisi (mis. http://127.0.0.1:3000/api/v1), data keuangan
    # diambil & ditulis lewat NestJS memakai JWT pengguna. Kosong = demo SQLite.
    backend_api_url: str = ""
    backend_timeout_seconds: float = 15.0

    # Database SQLite (mode remote: hanya thread, draf, kuota, dan audit)
    database_path: str = "data/finfamily.db"
    seed_on_start: bool = True

    @property
    def db_full_path(self) -> Path:
        p = Path(self.database_path)
        return p if p.is_absolute() else BASE_DIR / p


@lru_cache
def get_settings() -> Settings:
    return Settings()
