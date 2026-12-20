"""What became of each turn, by request id, for a client that lost its stream.

The server keeps running a turn after the connection drops (a phone that backgrounds the app). The
client then asks how it ended instead of guessing from the saved session, and a stop has to be said
explicitly: the turn ends at its next event and never commits.

Kept in memory on purpose: after a restart no turn is running, and a turn that was saved before it is
still known from the database (``db.last_committed_turn``).
"""

from __future__ import annotations

import contextlib
import threading
import time
from typing import Any, Callable, Iterator

from rplab.storage import db

KEEP_SECS = 900
RUNNING, SAVED, FAILED, STOPPED, UNKNOWN = "running", "saved", "failed", "stopped", "unknown"

_LOCK = threading.Lock()
_TURNS: dict[str, dict[str, Any]] = {}  # request id -> {session_id, status, error, ts}
_STOPS: dict[str, float] = {}  # request id -> when the player pressed Stop; may come before the turn


class TurnStopped(Exception):
    """The turn ends here and nothing is saved: the client is gone or the player stopped it.

    Only the turn's own event writer raises it. A connection error from a model provider is a failed
    turn (an error event, logged), not a client that went away.
    """


class TurnCancelled(TurnStopped):
    """The player pressed Stop on this turn."""


def _forget_old(now: float) -> None:
    for rid in [r for r, t in _STOPS.items() if now - t > KEEP_SECS]:
        _STOPS.pop(rid, None)
    for rid in [r for r, t in _TURNS.items() if t["status"] != RUNNING and now - t["ts"] > KEEP_SECS]:
        _TURNS.pop(rid, None)


def cancel(request_id: str) -> None:
    with _LOCK:
        now = time.time()
        _forget_old(now)
        _STOPS[request_id] = now


def cancelled(request_id: str | None) -> bool:
    """The player stopped this turn and it is not saved yet (a saved turn can no longer be stopped)."""
    if not request_id:
        return False
    with _LOCK:
        return request_id in _STOPS and (_TURNS.get(request_id) or {}).get("status") != SAVED


def raise_if_cancelled(request_id: str | None) -> None:
    if cancelled(request_id):
        raise TurnCancelled(request_id)


def _end(request_id: str | None, status: str, error: str = "") -> None:
    with _LOCK:
        turn = _TURNS.get(request_id or "")
        if turn and turn["status"] != SAVED:  # whatever happens after the save, the turn is saved
            turn.update(status=status, error=error, ts=time.time())


def mark_saved(request_id: str | None) -> None:
    _end(request_id, SAVED)


@contextlib.contextmanager
def track(request_id: str | None, session_id: str | None) -> Iterator[None]:
    """Register a turn for as long as it runs. A repeated request id keeps the first run's result."""
    if not request_id:
        yield
        return
    with _LOCK:
        _forget_old(time.time())
        if (_TURNS.get(request_id) or {}).get("status") != SAVED:
            _TURNS[request_id] = {"session_id": session_id or "", "status": RUNNING, "error": "", "ts": time.time()}
    try:
        yield
    except TurnStopped:
        _end(request_id, STOPPED)
        raise
    except BaseException as exc:
        _end(request_id, FAILED, str(exc))
        raise
    finally:
        with _LOCK:
            turn = _TURNS.get(request_id)
            if turn and turn["status"] == RUNNING:
                turn.update(status=STOPPED if request_id in _STOPS else FAILED, ts=time.time())


def event_writer(request_id: str | None, send: Callable[[dict], None]) -> Callable[[dict], None]:
    """``emit`` for a turn: ends a stopped turn at its next event and remembers how the turn ended."""

    def emit(ev: dict) -> None:
        raise_if_cancelled(request_id)
        if ev.get("type") == "commit":
            mark_saved(request_id)
        elif ev.get("type") == "error":
            _end(request_id, FAILED, str(ev.get("text") or ""))
        send(ev)

    return emit


def status(request_id: str, session_id: str) -> dict[str, Any]:
    """``{status, error, info}`` of a turn of this session; ``unknown`` when this server never saw it.

    ``info`` is the handoff of the session's last saved turn (who speaks next), so a client that lost
    the stream can still carry a chain of replies on.
    """
    with _LOCK:
        turn = dict(_TURNS.get(request_id) or {})
    if turn and turn["session_id"] != session_id:
        turn = {}
    last_id, info = db.last_committed_turn(session_id)
    if last_id == request_id:
        return {"status": SAVED, "error": "", "info": info}
    return {"status": turn.get("status") or UNKNOWN, "error": turn.get("error") or "", "info": {}}


def running_count() -> int:
    with _LOCK:
        return sum(t["status"] == RUNNING for t in _TURNS.values())
