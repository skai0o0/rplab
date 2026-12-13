"""Adaptive Stage 2 decision rounds.

The engine decides how many Decision requests a turn deserves, within a round cap and a
time budget measured on Decision calls only:

- R1 memory gate   : only when retrieval found more memory candidates than the profile keeps.
- R2 appraisal     : the existing director call (always, when available).
- R3 escalation    : only when R2 is unsure or contradicts the relationship without a memory.

An optional round runs only if (a) a round remains after reserving the ones still required,
and (b) time spent so far plus an estimate of one more call fits the budget. Optional rounds
never raise: any failure (provider error, refusal, budget) just keeps the cheaper answer.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from . import request_budget as rb

DEFAULT_MAX_ROUNDS = 3
DEFAULT_TIME_BUDGET_S = 4.0
DEFAULT_ESTIMATE_MS = 1500.0
MIN_ESTIMATE_MS = 250.0  # a real Decision request is never faster; also guards coarse clocks


def _clamp_rounds(value: Any) -> int:
    try:
        return max(1, min(3, int(value)))
    except (TypeError, ValueError):
        return DEFAULT_MAX_ROUNDS


class Planner:
    def __init__(self, options: dict | None = None):
        opts = options or {}
        self.max_rounds = _clamp_rounds(opts.get("decision_max_rounds", DEFAULT_MAX_ROUNDS))
        try:
            self.time_budget_ms = max(0.0, float(opts.get("decision_time_budget_s", DEFAULT_TIME_BUDGET_S))) * 1000
        except (TypeError, ValueError):
            self.time_budget_ms = DEFAULT_TIME_BUDGET_S * 1000
        self.memory_gate = opts.get("memory_gate", True) is not False
        self.escalation = opts.get("appraisal_escalation", True) is not False
        self.used = 0
        self.spent_ms = 0.0
        self.durations: list[float] = []
        self.log: list[dict] = []

    # ------------------------------------------------------------------ accounting
    def rounds_left(self) -> int:
        local = self.max_rounds - self.used
        global_left = rb.decision_rounds_left()
        return local if global_left is None else min(local, global_left)

    def estimate_ms(self) -> float:
        return max(MIN_ESTIMATE_MS, max(self.durations)) if self.durations else DEFAULT_ESTIMATE_MS

    def can_run_optional(self, *, reserve: int = 0) -> tuple[bool, str]:
        if self.rounds_left() - reserve < 1:
            return False, "no_round_left"
        if self.spent_ms + self.estimate_ms() > self.time_budget_ms:
            return False, "time_budget"
        return True, ""

    def skip(self, name: str, reason: str) -> None:
        self.log.append({"round": name, "status": "skipped", "reason": reason})

    def run(self, name: str, fn: Callable[[], dict], *, questions: int = 0, required: bool = False) -> dict | None:
        """Run one Decision round. Required rounds propagate BudgetExceeded; optional ones swallow everything."""
        started = time.monotonic()
        status, result, error = "ok", None, None
        try:
            with rb.role("decision"):
                result = fn()
        except rb.BudgetExceeded:
            status, error = "blocked", "budget"
            if required:
                raise
        except Exception as exc:
            status, error = "error", f"{type(exc).__name__}: {str(exc)[:160]}"
            if required:
                raise
        finally:
            ms = (time.monotonic() - started) * 1000
            self.used += 1
            self.spent_ms += ms
            self.durations.append(ms)
            entry = {"round": name, "status": status, "ms": round(ms, 1), "questions": questions}
            if error:
                entry["error"] = error
            if isinstance(result, dict) and result.get("cost") is not None:
                entry["cost"] = result.get("cost")
            self.log.append(entry)
        return result if isinstance(result, dict) else None

    def cost(self) -> float:
        return round(sum(float(e.get("cost") or 0.0) for e in self.log), 7)
