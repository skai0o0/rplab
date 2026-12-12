"""Per-turn limits for external inference requests."""

from __future__ import annotations

import contextvars
import math
import time
from contextlib import contextmanager

_ROLES = ("logic", "decision", "writer")
_turn = contextvars.ContextVar("rplab_request_budget", default=None)
_role = contextvars.ContextVar("rplab_request_role", default=None)


class BudgetExceeded(RuntimeError):
    """A request was blocked by the active turn budget."""


class Budget:
    def __init__(self):
        self._start = time.monotonic()
        self._roles = {role: 0 for role in _ROLES}
        self._blocked = 0
        self._first_token = None
        self._usage = {}

    def report(self):
        totals = [value["total_tokens"] for value in self._usage.values() if value.get("total_tokens") is not None]
        costs = [value["cost"] for value in self._usage.values() if value.get("cost") is not None]
        return {"limit": 3, "requests": sum(self._roles.values()), "roles": dict(self._roles),
                "blocked": self._blocked, "first_token_ms": self._first_token,
                "elapsed_ms": (time.monotonic() - self._start) * 1000,
                "total_tokens": sum(totals) if totals else None,
                "cost": sum(costs) if costs else None,
                "tokens_complete": len(totals) == sum(self._roles.values()),
                "cost_complete": len(costs) == sum(self._roles.values())}


def current():
    return _turn.get()


@contextmanager
def turn():
    budget = Budget()
    turn_token = _turn.set(budget)
    role_token = _role.set(None)
    try:
        yield budget
    finally:
        _role.reset(role_token)
        _turn.reset(turn_token)


@contextmanager
def role(name):
    if current() is None:
        yield
        return
    token = _role.set(name)
    try:
        yield
    finally:
        _role.reset(token)


def before_send():
    budget = current()
    if budget is None:
        return
    name = _role.get()
    if (not isinstance(name, str) or name not in _ROLES or budget._roles[name]
            or sum(budget._roles.values()) >= 3):
        budget._blocked += 1
        raise BudgetExceeded("External request exceeds the turn budget or has no valid role")
    budget._roles[name] += 1


def _number(value, *, integer=False):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0):
        return None
    if integer and (not isinstance(value, int) and not value.is_integer()):
        return None
    return int(value) if integer else value


def record_usage(usage):
    budget, name = current(), _role.get()
    if (budget is None or not isinstance(name, str) or name not in _ROLES
            or not budget._roles[name] or not isinstance(usage, dict)):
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


def first_token():
    budget = current()
    if budget is not None and budget._first_token is None:
        budget._first_token = (time.monotonic() - budget._start) * 1000
