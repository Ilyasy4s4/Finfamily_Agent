"""Pencatat jejak eksekusi agen (observability) untuk respons API & demo."""
from __future__ import annotations

import time
from typing import Any


class ExecutionTracer:
    def __init__(self, thread_id: str, planner: str = "offline") -> None:
        self.thread_id = thread_id
        self.planner = planner
        self.fallback_used = False
        self.start_time = time.perf_counter()
        self.steps: list[dict[str, Any]] = []
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.tool_calls_count = 0
        self.retries_count = 0

    def add_step(
        self,
        phase: str,
        title: str,
        detail: Any = None,
        duration_ms: float | None = None,
        status: str = "ok",
    ) -> dict[str, Any]:
        entry = {
            "step": len(self.steps) + 1,
            "phase": phase,
            "title": title,
            "detail": detail,
            "duration_ms": round(duration_ms, 1) if duration_ms is not None else None,
            "status": status,
        }
        self.steps.append(entry)
        return entry

    def add_usage(self, prompt_tokens: int, completion_tokens: int) -> None:
        self.prompt_tokens += prompt_tokens or 0
        self.completion_tokens += completion_tokens or 0

    def summary(self) -> dict[str, Any]:
        total_ms = (time.perf_counter() - self.start_time) * 1000
        return {
            "thread_id": self.thread_id,
            "planner": self.planner,
            "fallback_used": self.fallback_used,
            "total_latency_ms": round(total_ms, 1),
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            "tool_calls": self.tool_calls_count,
            "retries": self.retries_count,
            "steps": self.steps,
        }
