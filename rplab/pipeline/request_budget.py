"""Per-turn limits for external LLM inference requests + non-blocking embedding telemetry."""

from __future__ import annotations

import contextvars
import math
import time
from contextlib import contextmanager

_LLM_ROLES = ("logic", "decision", "writer")
_turn = contextvars.ContextVar("rplab_v3_request_budget", default=None)
_role = contextvars.ContextVar("rplab_v3_request_role", default=None)


class BudgetExceeded(RuntimeError):
    """Raised when an external LLM request exceeds the 3-role turn budget."""


class Budget:
    def __init__(self, limit: int = 3):
        self._limit = int(limit)
        self._start = time.monotonic()
        self._roles = {role: 0 for role in _LLM_ROLES}
        self._blocked = 0
        self._first_token = None
        self._usage = {}
        self._embedding_calls = 0
        self._embedding_tokens = 0
        self._embedding_cost = 0.0
        self._embedding_ms = 0.0
        self._sensor_calls = 0

    def record_embedding(self, *, tokens: int | None = None, cost: float | None = None, elapsed_ms: float | None = None) -> None:
        self._embedding_calls += 1
        t = _number(tokens, integer=True)
        if t is not None:
            self._embedding_tokens += t
        c = _number(cost)
        if c is not None:
            self._embedding_cost += c
        ms = _number(elapsed_ms)
        if ms is not None:
            self._embedding_ms += ms

    def report(self) -> dict:
        totals = [value["total_tokens"] for value in self._usage.values() if value.get("total_tokens") is not None]
        costs = [value["cost"] for value in self._usage.values() if value.get("cost") is not None]
        llm_requests = sum(self._roles.values())
        return {
            "limit": self._limit,
            "requests": llm_requests,
            "roles": dict(self._roles),
            "blocked": self._blocked,
            "first_token_ms": self._first_token,
            "elapsed_ms": (time.monotonic() - self._start) * 1000,
            "total_tokens": sum(totals) if totals else None,
            "cost": sum(costs) if costs else None,
            "tokens_complete": len(totals) == llm_requests,
            "cost_complete": len(costs) == llm_requests,
            "embedding_calls": self._embedding_calls,
            "embedding_tokens": self._embedding_tokens,
            "embedding_cost": round(self._embedding_cost, 8),
            "embedding_ms": round(self._embedding_ms, 2),
            "sensor_calls": self._sensor_calls,
        }


def current() -> Budget | None:
    return _turn.get()


@contextmanager
def turn(limit: int = 3):
    budget = Budget(limit=limit)
    turn_token = _turn.set(budget)
    role_token = _role.set(None)
    try:
        yield budget
    finally:
        _role.reset(role_token)
        _turn.reset(turn_token)


@contextmanager
def role(name: str):
    if current() is None:
        yield
        return
    token = _role.set(name)
    try:
        yield
    finally:
        _role.reset(token)


def before_send() -> None:
    budget = current()
    if budget is None:
        return
    name = _role.get()
    if name == "sensor":
        if budget._sensor_calls >= 4:
            budget._blocked += 1
            raise BudgetExceeded("External sensor requests exceeded per-turn limit")
        budget._sensor_calls += 1
        return
    if (
        not isinstance(name, str)
        or name not in _LLM_ROLES
        or budget._roles[name]
        or sum(budget._roles.values()) >= budget._limit
    ):
        budget._blocked += 1
        raise BudgetExceeded("External request exceeds the turn budget or has no valid role")
    budget._roles[name] += 1


def _number(value, *, integer: bool = False):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        return None
    if integer and (not isinstance(value, int) and not value.is_integer()):
        return None
    return int(value) if integer else float(value)


def record_usage(usage) -> None:
    budget, name = current(), _role.get()
    if (
        budget is None
        or not isinstance(name, str)
        or name not in _LLM_ROLES
        or not budget._roles[name]
        or not isinstance(usage, dict)
    ):
        return
    total = _number(usage.get("total_tokens"), integer=True)
    if total is None:
        prompt = _number(usage.get("prompt_tokens", usage.get("input_tokens")), integer=True)
        completion = _number(usage.get("completion_tokens", usage.get("output_tokens")), integer=True)
        if prompt is not None and completion is not None:
            total = prompt + completion
    cost = _number(usage.get("cost"))
    if total is not None or cost is not None:
        recorded = budget._usage.setdefault(name, {"total_tokens": None, "cost": None})
        if recorded["total_tokens"] is None:
            recorded["total_tokens"] = total
        if recorded["cost"] is None:
            recorded["cost"] = cost


def record_embedding_usage(*, tokens: int | None = None, cost: float | None = None, elapsed_ms: float | None = None) -> None:
    budget = current()
    if budget is not None:
        budget.record_embedding(tokens=tokens, cost=cost, elapsed_ms=elapsed_ms)


def first_token() -> None:
    budget = current()
    if budget is not None and budget._first_token is None:
        budget._first_token = (time.monotonic() - budget._start) * 1000
