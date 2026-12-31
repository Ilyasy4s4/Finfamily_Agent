"""State LangGraph untuk satu percakapan agen FinFamily."""
from __future__ import annotations

from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    thread_id: str
    user_email: str
    user_role: str
    user_name: str
    user_message: str
    today: str
    context: str
    messages: list[dict[str, Any]]
    iterations: int
    max_steps: int
    final_answer: str
    status: str  # "completed" | "waiting_approval" | "error"
    card: dict[str, Any] | None
    preview_card: dict[str, Any] | None
    draft: dict[str, Any] | None
    use_offline: bool
    planner: str  # "llm" | "offline"
