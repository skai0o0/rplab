"""SQLite persistent storage for RP Lab v2 (sessions, settings, lorebooks, editor worlds, traces)."""
from __future__ import annotations

from contextlib import closing, contextmanager
import copy
import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
import zlib

from rplab.storage import settings as rp_settings, vault_ctx
from rplab.world.state import migrate_state
from typing import Any

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.path.join(ROOT_DIR, "data")
DB_PATH = os.environ.get("RPLAB_DB") or os.path.join(DATA_DIR, "rplab.db")

_LOCK = threading.RLock()
_INITIALIZED_PATHS: set[str] = set()


def _resolve_path(db_path: str | None = None) -> str:
    return os.path.abspath(db_path or DB_PATH)


@contextmanager
def _db(db_path: str | None = None, *, ensure_init: bool = True):
    path = _resolve_path(db_path)
    if ensure_init and path not in _INITIALIZED_PATHS:
        init_db(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        with conn:
            yield conn
    finally:
        conn.close()


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _state(raw: str | None) -> Any:
    """A stored session state, brought to the current shape (rplab.world.state)."""
    return migrate_state(_loads(raw, {}))


def init_db(db_path: str | None = None) -> str:
    """Create SQLite schema and enable WAL mode for the target database path."""
    path = _resolve_path(db_path)
    with _LOCK:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with closing(sqlite3.connect(path, timeout=15.0, check_same_thread=False)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            with conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS sessions (
                        id TEXT PRIMARY KEY,
                        mode TEXT NOT NULL,
                        title TEXT NOT NULL DEFAULT '',
                        pack_json TEXT NOT NULL,
                        state_json TEXT NOT NULL,
                        history_json TEXT NOT NULL,
                        turn_count INTEGER NOT NULL DEFAULT 0,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_sessions_mode_updated
                        ON sessions(mode, updated_at DESC);

                    CREATE TABLE IF NOT EXISTS settings (
                        scope TEXT PRIMARY KEY,
                        data_json TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS lorebooks (
                        scope TEXT PRIMARY KEY,
                        data_json TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS editor_worlds (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL DEFAULT '',
                        world_json TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS traces (
                        session_id TEXT NOT NULL,
                        turn_id INTEGER NOT NULL,
                        prefix_hash TEXT NOT NULL DEFAULT '',
                        trace_json TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        PRIMARY KEY (session_id, turn_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_traces_sid_turn
                        ON traces(session_id, turn_id DESC);

                    CREATE TABLE IF NOT EXISTS trace_invalidations (
                        session_id TEXT PRIMARY KEY,
                        first_invalid_turn INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS timeline_checkpoints (
                        id TEXT PRIMARY KEY,
                        session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                        label TEXT NOT NULL,
                        pack_json TEXT NOT NULL,
                        state_json TEXT NOT NULL,
                        history_json TEXT NOT NULL,
                        created_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_timeline_session ON timeline_checkpoints(session_id, created_at, id);

                    CREATE TABLE IF NOT EXISTS turn_snapshots (
                        session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                        snapshot_id TEXT NOT NULL,
                        payload BLOB NOT NULL,
                        PRIMARY KEY (session_id, snapshot_id)
                    );

                    CREATE TABLE IF NOT EXISTS simulation_commits (
                        session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                        request_id TEXT NOT NULL,
                        source_revision INTEGER NOT NULL,
                        response_json TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS embedding_cache (
                        model_id TEXT NOT NULL,
                        scope TEXT NOT NULL,
                        item_key TEXT NOT NULL,
                        text_hash TEXT NOT NULL,
                        vector_json TEXT NOT NULL,
                        dim INTEGER NOT NULL,
                        created_at REAL NOT NULL,
                        PRIMARY KEY (model_id, scope, item_key)
                    );
                    CREATE INDEX IF NOT EXISTS idx_embedding_scope
                        ON embedding_cache(model_id, scope);

                    CREATE TABLE IF NOT EXISTS memory_atom_sources (
                        session_id TEXT NOT NULL,
                        turn_id INTEGER,
                        source_hash TEXT NOT NULL,
                        status TEXT NOT NULL,
                        atom_count INTEGER NOT NULL DEFAULT 0,
                        cost REAL NOT NULL DEFAULT 0,
                        created_at REAL NOT NULL,
                        PRIMARY KEY (session_id, turn_id, source_hash)
                    );

                    CREATE TABLE IF NOT EXISTS memory_atoms (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        turn_id INTEGER,
                        source_hash TEXT NOT NULL,
                        atom_json TEXT NOT NULL,
                        created_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_memory_atoms_session
                        ON memory_atoms(session_id, turn_id);

                    CREATE TABLE IF NOT EXISTS spend_ledger (
                        ts REAL NOT NULL,
                        vault_id TEXT,
                        session_id TEXT,
                        route TEXT,
                        purpose TEXT,
                        model TEXT,
                        provider TEXT,
                        prompt_tokens INTEGER,
                        cached_tokens INTEGER,
                        completion_tokens INTEGER,
                        reasoning_tokens INTEGER,
                        cost REAL,
                        ok INTEGER NOT NULL DEFAULT 1,
                        gen_id TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_spend_ledger_ts ON spend_ledger(ts);

                    CREATE TABLE IF NOT EXISTS message_reactions (
                        session_id TEXT NOT NULL,
                        turn_id INTEGER NOT NULL,
                        content_sig TEXT NOT NULL,
                        level INTEGER NOT NULL,
                        updated_at REAL NOT NULL,
                        PRIMARY KEY (session_id, turn_id)
                    );

                    CREATE TABLE IF NOT EXISTS library_items (
                        id TEXT PRIMARY KEY,
                        kind TEXT NOT NULL CHECK(kind IN ('char', 'world')),
                        vault_id TEXT,
                        slug TEXT NOT NULL DEFAULT '',
                        name TEXT NOT NULL DEFAULT '',
                        summary TEXT NOT NULL DEFAULT '',
                        avatar TEXT NOT NULL DEFAULT '',
                        version INTEGER NOT NULL DEFAULT 1,
                        data_json TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_library_kind_vault_updated
                        ON library_items(kind, vault_id, updated_at DESC);

                    CREATE TABLE IF NOT EXISTS vault_kv (
                        scope TEXT PRIMARY KEY,
                        data_json TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    """
                )
                # V4 Phase 4: sessions belong to a vault (NULL = the owner's pre-vault data).
                cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
                if "vault_id" not in cols:
                    conn.execute("ALTER TABLE sessions ADD COLUMN vault_id TEXT")
        _INITIALIZED_PATHS.add(path)
    return path


REACTION_LEVELS = (1, 2, 3, 4, 5)


def content_sig(content: str) -> str:
    """Short fingerprint of a message's text: a reaction counts only while the text it rated is unchanged."""
    return hashlib.sha1(str(content or "").strip().encode("utf-8")).hexdigest()[:16]


def set_reaction(session_id: str, turn_id: int, content: str, level: int, *, db_path: str | None = None) -> None:
    """Rate a character message 1 (rất không hài lòng) .. 5 (rất hài lòng); level 0 removes the rating.

    Kept outside the session row on purpose: rating never bumps simulation_revision, so it can be
    dropped while a turn is still running without making that turn's commit conflict.
    """
    with _LOCK, _db(db_path) as conn, conn:
        if int(level) == 0:
            conn.execute("DELETE FROM message_reactions WHERE session_id = ? AND turn_id = ?", (session_id, int(turn_id)))
            return
        if int(level) not in REACTION_LEVELS:
            raise ValueError("Mức cảm xúc phải từ 1 đến 5.")
        conn.execute(
            "INSERT INTO message_reactions (session_id, turn_id, content_sig, level, updated_at) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(session_id, turn_id) DO UPDATE SET content_sig = excluded.content_sig,"
            " level = excluded.level, updated_at = excluded.updated_at",
            (session_id, int(turn_id), content_sig(content), int(level), time.time()),
        )


def reactions_for(session_id: str, history: list[dict], *, db_path: str | None = None) -> dict[int, int]:
    """{turn_id: level} for the messages of ``history`` whose text is still the one that was rated."""
    if not session_id:
        return {}
    with _LOCK, _db(db_path) as conn:
        rows = conn.execute(
            "SELECT turn_id, content_sig, level FROM message_reactions WHERE session_id = ?", (session_id,)
        ).fetchall()
    stored = {int(r["turn_id"]): (r["content_sig"], int(r["level"])) for r in rows}
    out: dict[int, int] = {}
    for m in history or []:
        tid = m.get("turn_id")
        if isinstance(tid, int) and tid in stored and m.get("speaker") != "user":
            sig, level = stored[tid]
            if sig == content_sig(m.get("content") or ""):
                out[tid] = level
    return out


def list_sessions(mode: str | None = None, *, limit: int = 200, db_path: str | None = None) -> list[dict]:
    """Return session metadata ordered by most recently updated first (current vault only)."""
    vclause, vargs = vault_ctx.session_owner_clause()
    with _LOCK, _db(db_path) as conn:
        if mode:
            rows = conn.execute(
                "SELECT id, mode, title, turn_count, created_at, updated_at FROM sessions"
                f" WHERE mode = ?{vclause} ORDER BY updated_at DESC LIMIT ?",
                (mode, *vargs, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, mode, title, turn_count, created_at, updated_at FROM sessions"
                f" WHERE 1=1{vclause} ORDER BY updated_at DESC LIMIT ?",
                (*vargs, int(limit)),
            ).fetchall()
    return [dict(r) for r in rows]


def get_session(session_id: str, *, db_path: str | None = None) -> dict | None:
    """Load a full session payload by ID, or None if missing."""
    sid = (session_id or "").strip()
    if not sid:
        return None
    with _LOCK, _db(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, mode, title, pack_json, state_json, history_json, turn_count, created_at, updated_at
            FROM sessions WHERE id = ?""" + vault_ctx.session_owner_clause()[0],
            (sid, *vault_ctx.session_owner_clause()[1]),
        ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "mode": row["mode"],
        "title": row["title"],
        "pack": _loads(row["pack_json"], None),
        "state": _state(row["state_json"]),
        "history": _loads(row["history_json"], []),
        "turn_count": row["turn_count"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


SIMULATION_MODES = ("group", "single")


def upsert_session(
    session_id: str,
    mode: str,
    title: str,
    pack: Any,
    state: Any,
    history: Any,
    *,
    db_path: str | None = None,
) -> dict:
    """Insert or update a single or group RP session atomically."""
    sid = (session_id or "").strip()
    if not sid:
        raise ValueError("session_id is required")
    m = (mode or "single").strip()
    hist_list = history if isinstance(history, list) else []
    stored_state = migrate_state(copy.deepcopy(state if isinstance(state, dict) else {}))
    simulation = m in SIMULATION_MODES
    now = time.time()
    clean_title = (title or "").strip() or ("Cuộc trò chuyện mới" if m == "single" else "Ván group mới")
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT created_at, state_json, history_json, vault_id FROM sessions WHERE id = ?", (sid,)).fetchone()
        if row is not None and not vault_ctx.owns(row["vault_id"]):
            raise ValueError("Phiên này thuộc vault khác.")
        existing = _state(row["state_json"]) if row else {}
        if simulation:
            revision = stored_state.get("simulation_revision")
            if row:
                if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
                    raise ValueError("Revision phiên mô phỏng không hợp lệ.")
                if revision != existing.get("simulation_revision"):
                    raise ValueError("Phiên đã thay đổi. Hãy tải lại trước khi lưu.")
                # A metadata-only UI save can race a completed background summary.
                upto = int(existing.get("summarized_upto") or 0)
                if (
                    upto > int(stored_state.get("summarized_upto") or 0)
                    and history_fingerprint(hist_list, upto) == history_fingerprint(_loads(row["history_json"], []), upto)
                ):
                    for field in ("summarized_upto", "scene_capsules", "arc_summaries"):
                        stored_state[field] = existing.get(field)
                revision += 1
            else:
                # Brand-new V3 simulation session
                if revision is None:
                    revision = 0
                elif isinstance(revision, bool) or not isinstance(revision, int) or revision != 0:
                    raise ValueError("Phiên mô phỏng mới phải bắt đầu ở revision 0.")
            stored_state["simulation_revision"] = revision
        created_at = float(row["created_at"]) if row else now
        conn.execute(
            """
            INSERT INTO sessions (id, mode, title, pack_json, state_json, history_json, turn_count, created_at, updated_at, vault_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                mode = excluded.mode,
                title = excluded.title,
                pack_json = excluded.pack_json,
                state_json = excluded.state_json,
                history_json = excluded.history_json,
                turn_count = excluded.turn_count,
                updated_at = excluded.updated_at
            """,
            (
                sid,
                m,
                clean_title,
                _dumps(pack),
                _dumps(stored_state if simulation else (state if state is not None else {})),
                _dumps(hist_list),
                len(hist_list),
                created_at,
                now,
                vault_ctx.stamp_id(),
            ),
        )
    result = {
        "ok": True,
        "id": sid,
        "mode": m,
        "title": clean_title,
        "turn_count": len(hist_list),
        "created_at": created_at,
        "updated_at": now,
    }
    if simulation:
        result["simulation_revision"] = stored_state["simulation_revision"]
    return result


def _simulation_row(conn: sqlite3.Connection, session_id: str, request_id: str, revision: int):
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("Thiếu mã phiên mô phỏng.")
    if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200:
        raise ValueError("Mã yêu cầu không hợp lệ.")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("Revision phiên mô phỏng không hợp lệ.")
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    state = _state(row["state_json"]) if row else {}
    if not row or row["mode"] not in SIMULATION_MODES or not isinstance(state, dict):
        raise ValueError("Không tìm thấy phiên mô phỏng. Hãy tạo hoặc tải lại phiên.")
    prior = conn.execute(
        "SELECT request_id, source_revision, response_json FROM simulation_commits WHERE session_id = ?",
        (session_id,),
    ).fetchone()
    current = state.get("simulation_revision")
    if prior and prior["request_id"] == request_id:
        if prior["source_revision"] == revision and current == revision + 1:
            return row, state, _loads(prior["response_json"], None)
        raise ValueError("Yêu cầu này thuộc phiên bản phiên đã thay đổi. Hãy tải lại.")
    if current != revision:
        raise ValueError("Phiên đã thay đổi. Hãy tải lại trước khi tiếp tục.")
    return row, state, None


def check_simulation_turn(session_id: str, request_id: str, revision: int, *, db_path: str | None = None):
    """Return an already committed response or reject a stale starting revision."""
    with _LOCK, _db(db_path) as conn:
        _, _, response = _simulation_row(conn, session_id, request_id, revision)
        return response


def last_committed_turn(session_id: str, *, db_path: str | None = None) -> tuple[str, dict]:
    """``(request id, handoff info)`` of the session's last saved turn."""
    with _LOCK, _db(db_path) as conn:
        row = conn.execute("SELECT request_id, response_json FROM simulation_commits WHERE session_id = ?", (session_id,)).fetchone()
    if not row:
        return "", {}
    return row["request_id"], (_loads(row["response_json"], None) or {}).get("info") or {}


def update_background_state(session_id, revision, state, *, edits_world=True, db_path=None):
    """CAS an existing simulation state without replacing its history or pack.

    ``edits_world=False`` for a change that only steers the telling (the camera): deleting the newest message
    still puts the world back."""
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT mode, state_json, history_json FROM sessions WHERE id = ?", (session_id,)).fetchone()
        current = _state(row["state_json"]) if row else {}
        if not row or row["mode"] not in SIMULATION_MODES or not isinstance(current, dict):
            raise DeleteSessionNotFound("Không tìm thấy phiên mô phỏng nhóm.")
        if current.get("simulation_revision") != revision:
            raise DeleteRevisionConflict("Phiên đã thay đổi. Hãy tải lại trước khi tiếp tục.")
        updated = copy.deepcopy(state)
        updated["simulation_revision"] = revision + 1
        history = _loads(row["history_json"], [])
        if edits_world and isinstance(history, list):
            _mark_world_edited(history)
        conn.execute("UPDATE sessions SET state_json = ?, history_json = ?, updated_at = ? WHERE id = ?",
                     (_dumps(updated), _dumps(history), time.time(), session_id))
        return updated


def mutate_session_cast(session_id: str, revision: int, mutator, *, db_path=None) -> dict:
    """Atomically mutate a live session's pack and state using ``simulation_revision`` CAS."""
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        vclause, vargs = vault_ctx.session_owner_clause()
        row = conn.execute(
            f"SELECT mode, pack_json, state_json, history_json FROM sessions WHERE id = ?{vclause}",
            (session_id, *vargs),
        ).fetchone()
        if not row or row["mode"] not in SIMULATION_MODES:
            raise DeleteSessionNotFound("Không tìm thấy phiên mô phỏng nhóm.")
        current = _state(row["state_json"])
        if not isinstance(current, dict):
            raise DeleteSessionNotFound("Trạng thái phiên không hợp lệ.")
        if current.get("simulation_revision") != revision:
            raise DeleteRevisionConflict("Phiên đã thay đổi. Hãy tải lại trước khi tiếp tục.")
        pack = _loads(row["pack_json"], {})
        history = _loads(row["history_json"], [])
        new_pack, new_state, info = mutator(pack, current, history if isinstance(history, list) else [])
        new_state = copy.deepcopy(new_state)
        new_state["simulation_revision"] = revision + 1
        conn.execute(
            "UPDATE sessions SET pack_json = ?, state_json = ?, updated_at = ? WHERE id = ?",
            (_dumps(new_pack), _dumps(new_state), time.time(), session_id),
        )
        return {"pack": new_pack, "state": new_state, "info": info}


def set_script_queue_status(session_id, status, *, db_path=None):
    """Pause the director's script queue at its cursor, or cancel what is left of it.

    Returns the new state, or ``None`` when there was no live queue (nothing changed). The revision
    moves on, so a turn still running from the old revision cannot commit over the change.
    """
    if status not in ("paused", "cancelled"):
        raise ValueError("Trạng thái hàng đợi không hợp lệ.")
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT mode, state_json FROM sessions WHERE id = ?", (session_id,)).fetchone()
        state = _state(row["state_json"]) if row else {}
        if not row or row["mode"] not in SIMULATION_MODES or not isinstance(state, dict):
            raise DeleteSessionNotFound("Không tìm thấy phiên mô phỏng nhóm.")
        queue = state.get("script_queue")
        if not isinstance(queue, dict) or queue.get("status") not in ("running", "paused"):
            return None
        if int(queue.get("cursor") or 0) >= len(queue.get("steps") or []):
            return None
        queue["status"] = status
        state["simulation_revision"] = int(state.get("simulation_revision") or 0) + 1
        conn.execute("UPDATE sessions SET state_json = ?, updated_at = ? WHERE id = ?",
                     (_dumps(state), time.time(), session_id))
        return state


class DeleteSessionNotFound(ValueError):
    pass


class DeleteRevisionConflict(ValueError):
    pass


def _invalidate_message_traces(conn, trace_sid, history, index):
    suffix = history[index:]
    ids = [entry.get("turn_id") for entry in suffix if isinstance(entry, dict)
           and isinstance(entry.get("turn_id"), int) and not isinstance(entry.get("turn_id"), bool)
           and entry.get("turn_id") >= 0]
    cutoff = min(ids) if ids and len(ids) == len(suffix) else 0
    conn.execute("DELETE FROM traces WHERE session_id=? AND turn_id>=?", (trace_sid, cutoff))
    conn.execute("INSERT INTO trace_invalidations(session_id, first_invalid_turn) VALUES (?, ?) "
                 "ON CONFLICT(session_id) DO UPDATE SET first_invalid_turn=MIN(first_invalid_turn, excluded.first_invalid_turn)",
                 (trace_sid, cutoff))
    return cutoff


def _invalidate_session_embeddings(conn, session_id, turn_ids=None):
    scope = f"session:{session_id}"
    if turn_ids is None:
        conn.execute("DELETE FROM embedding_cache WHERE scope = ?", (scope,))
        return
    for tid in turn_ids:
        if isinstance(tid, int) and not isinstance(tid, bool):
            conn.execute("DELETE FROM embedding_cache WHERE scope = ? AND item_key LIKE ?", (scope, f"turn:{tid}:%"))


def edit_simulation_message(session_id, revision, index, content, trace_sid, *, db_path=None):
    if (not isinstance(session_id, str) or not session_id.strip() or isinstance(revision, bool)
            or not isinstance(revision, int) or revision < 0 or isinstance(index, bool)
            or not isinstance(index, int) or index < 0 or not isinstance(content, str) or not content.strip()
            or len(content) > 20000):
        raise ValueError("Phiên, revision, vị trí hoặc nội dung không hợp lệ.")
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        state = _state(row["state_json"]) if row else {}
        if not row or row["mode"] not in SIMULATION_MODES or not isinstance(state, dict):
            raise DeleteSessionNotFound("Không tìm thấy phiên mô phỏng nhóm.")
        if state.get("simulation_revision") != revision:
            raise DeleteRevisionConflict("Phiên đã thay đổi. Hãy tải lại.")
        history = _loads(row["history_json"], [])
        if not isinstance(history, list) or index >= len(history) or not isinstance(history[index], dict):
            raise ValueError("Không tìm thấy tin cần sửa.")
        message = history[index]
        speaker, old = message.get("speaker"), message.get("content")
        if (not isinstance(speaker, str) or speaker == "command" or message.get("in_context") is False
                or not isinstance(old, str) or message.get("reaction_action") == "silent"):
            raise ValueError("Tin này không hỗ trợ chỉnh sửa.")
        events = message.get("events")
        if events is not None and not isinstance(events, list):
            raise ValueError("Dữ liệu sự kiện của tin không hợp lệ.")
        if events:
            editable = [(i, event) for i, event in enumerate(events) if isinstance(event, dict)
                        and event.get("actor_id") == speaker and event.get("kind") != "move"
                        and isinstance(event.get("text"), str) and event["text"]]
            if len(events) == 1 and len(editable) == 1:
                events[editable[0][0]]["text"] = content
            else:
                candidates = []
                for pos, event in editable:
                    piece = event["text"]
                    if old.count(piece) != 1:
                        continue
                    start = old.index(piece)
                    prefix, suffix = old[:start], old[start + len(piece):]
                    if (content.startswith(prefix) and content.endswith(suffix)
                            and len(content) >= len(prefix) + len(suffix)):
                        replacement = content[len(prefix):len(content) - len(suffix) if suffix else None]
                        if replacement and replacement != piece:
                            candidates.append((pos, replacement))
                if len(candidates) != 1:
                    raise ValueError("Tin có nhiều sự kiện. Hãy chỉ sửa một đoạn có thể xác định rõ mỗi lần.")
                pos, replacement = candidates[0]
                events[pos]["text"] = replacement
        cutoff = _invalidate_message_traces(conn, trace_sid, history, index)
        _invalidate_session_embeddings(conn, session_id, [message.get("turn_id")])
        message["content"] = content
        for field in ("draft", "reasoning", "usage", "judge", "rejudge", "translation", "writer_route", "xray", "error",
                      "director", "reaction_action", "reaction_toward", "request_budget"):
            message.pop(field, None)
        state["simulation_revision"] = revision + 1
        conn.execute("UPDATE sessions SET state_json=?, history_json=?, updated_at=? WHERE id=?",
                     (_dumps(state), _dumps(history), time.time(), session_id))
        conn.execute("DELETE FROM simulation_commits WHERE session_id=?", (session_id,))
        return {"state": state, "history": history, "_trace_cutoff": cutoff}


def _store_snapshot(conn, sid: str, state: dict) -> str:
    """Store compressed turn rewind snapshot in SQLite out of browser localStorage."""
    key = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO turn_snapshots VALUES (?, ?, ?)",
        (sid, key, zlib.compress(_dumps(state).encode("utf-8"))),
    )
    return key


def _mark_world_edited(history: list) -> None:
    """God Mode changed the world after the newest message: deleting that message must not undo it."""
    if history and isinstance(history[-1], dict):
        history[-1]["world_edited_after"] = True


def _message_snapshot(conn, sid: str, message: dict):
    """The state from just before ``message``: its stored snapshot, else its ``stateBefore``."""
    key = message.get("snapshot_id") if isinstance(message, dict) else None
    if key:
        row = conn.execute(
            "SELECT payload FROM turn_snapshots WHERE session_id=? AND snapshot_id=?",
            (sid, key),
        ).fetchone()
        if row:
            return migrate_state(json.loads(zlib.decompress(row["payload"])))
    return migrate_state(copy.deepcopy(message.get("stateBefore") if isinstance(message, dict) else None))


def turn_snapshot(sid: str, message: dict, *, db_path: str | None = None):
    """Fetch pre-turn rewind snapshot from `turn_snapshots` with `stateBefore` fallback."""
    with _LOCK, _db(db_path) as conn:
        return _message_snapshot(conn, sid, message)


def commit_regenerated_turn(session_id, request_id, revision, index, commit, snapshot, trace_sid, *, db_path=None):
    """Atomically replace one assistant turn and its suffix after successful generation."""
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row, _, cached = _simulation_row(conn, session_id, request_id, revision)
        except ValueError as error:
            raise DeleteRevisionConflict("Phiên đã thay đổi. Hãy tải lại trước khi tạo lại.") from error
        if cached is not None:
            if cached.get("regenerated_index") != index:
                raise DeleteRevisionConflict("Mã yêu cầu đã dùng cho lượt khác.")
            return cached, None
        history = _loads(row["history_json"], [])
        if not isinstance(history, list) or not 0 <= index < len(history):
            raise ValueError("Không tìm thấy lượt cần tạo lại.")
        original, turn, new_state = history[index], commit.get("turn"), commit.get("state")
        if (not isinstance(original, dict) or not isinstance(turn, dict) or not isinstance(new_state, dict)
                or original.get("speaker") != turn.get("speaker") or not isinstance(turn.get("content"), str)
                or not turn["content"].strip()):
            raise ValueError("Không thể tạo lại đúng nhân vật hoặc nội dung rỗng.")
        cutoff = _invalidate_message_traces(conn, trace_sid, history, index)
        _invalidate_session_embeddings(
            conn,
            session_id,
            [entry.get("turn_id") for entry in history[index:] if isinstance(entry, dict)],
        )
        replacement = {k: copy.deepcopy(v) for k, v in turn.items() if not k.startswith("user_")}
        replacement["snapshot_id"] = original.get("snapshot_id") or _store_snapshot(conn, session_id, snapshot)
        if index and history[index - 1].get("speaker") == "user":
            for field in ("events", "witnesses", "channel_type", "channel_types", "delivery_state"):
                if "user_" + field in turn:
                    history[index - 1][field] = copy.deepcopy(turn["user_" + field])
        replacement["turn_id"] = turn.get("turn_id")
        replacement["stateBefore"] = copy.deepcopy(snapshot)
        updated_history = history[:index] + [replacement]
        # Preserve rewind points referenced by surviving messages or existing God Mode checkpoints.
        discarded = {m.get("snapshot_id") for m in history[index + 1:] if isinstance(m, dict) and m.get("snapshot_id")}
        if discarded:
            discarded.difference_update(m.get("snapshot_id") for m in updated_history if isinstance(m, dict))
            for cp in conn.execute("SELECT history_json FROM timeline_checkpoints WHERE session_id=?", (session_id,)):
                discarded.difference_update(
                    m.get("snapshot_id") for m in _loads(cp["history_json"], []) if isinstance(m, dict)
                )
            if discarded:
                conn.executemany(
                    "DELETE FROM turn_snapshots WHERE session_id=? AND snapshot_id=?",
                    [(session_id, key) for key in discarded],
                )
        updated_state = copy.deepcopy(new_state)
        updated_state["simulation_revision"] = revision + 1
        response = {**copy.deepcopy(commit), "state": updated_state, "turn": replacement,
                    "history": updated_history, "regenerated_index": index}
        conn.execute("UPDATE sessions SET state_json=?, history_json=?, turn_count=?, updated_at=? WHERE id=?",
                     (_dumps(updated_state), _dumps(updated_history), len(updated_history), time.time(), session_id))
        conn.execute("INSERT INTO simulation_commits(session_id, request_id, source_revision, response_json) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(session_id) DO UPDATE SET request_id=excluded.request_id, source_revision=excluded.source_revision, response_json=excluded.response_json",
                     (session_id, request_id, revision, _dumps(response)))
        return response, cutoff


def history_fingerprint(history: list, count: int) -> str:
    """Bind an async summary to its exact RP prefix, ignoring UI metadata."""
    import hashlib
    rows = []
    for m in history or []:
        if len(rows) >= count:
            break
        if not isinstance(m, dict) or m.get("in_context") is False or m.get("speaker") == "command":
            continue
        rows.append([m.get(k) for k in ("speaker", "content", "witnesses", "events")])
    return hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def merge_v3_consolidation(session_id: str, patch: dict, *, db_path: str | None = None) -> dict | None:
    """Merge scene consolidation & memory lifecycle cleanup into state without bumping simulation_revision."""
    if not isinstance(session_id, str) or not session_id.strip() or not isinstance(patch, dict):
        return None
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT mode, pack_json, state_json, history_json FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        current = _state(row["state_json"]) if row else {}
        if not row or row["mode"] not in SIMULATION_MODES or not isinstance(current, dict):
            return None
        pack = _loads(row["pack_json"], {})
        history = _loads(row["history_json"], [])
        cur_upto = max(0, int(current.get("summarized_upto") or 0))
        new_upto = max(0, int(patch.get("summarized_upto") or 0))
        if patch.get("prefix_hash") and patch["prefix_hash"] != history_fingerprint(history, new_upto):
            return None
        if new_upto < cur_upto:
            return current
        if new_upto > cur_upto or (not current.get("scene_capsules") and patch.get("scene_capsules")):
            current["scene_capsules"] = copy.deepcopy(patch.get("scene_capsules") or [])
            current["arc_summaries"] = copy.deepcopy(patch.get("arc_summaries") or [])
            current["summarized_upto"] = new_upto
        from rplab.epistemic import scenes as v3_scenes
        rp_len = len([
            m for m in (history or [])
            if isinstance(m, dict) and m.get("in_context") is not False and m.get("speaker") != "command"
        ])
        v3_scenes.expire_stale_memory(
            pack if isinstance(pack, dict) else {},
            current,
            current_turn=rp_len,
            closed_scene=bool(patch.get("closed_scene", new_upto > cur_upto)),
        )
        conn.execute(
            "UPDATE sessions SET state_json = ?, updated_at = ? WHERE id = ?",
            (_dumps(current), time.time(), session_id),
        )
        return current


def timeline_action(session_id, revision, action, *, label=None, checkpoint_id=None, changes=None, editor=None, trace_sid=None, db_path=None):
    """Perform one timeline operation against an existing session under a revision CAS."""
    if (not isinstance(session_id, str) or not session_id.strip() or isinstance(revision, bool)
            or not isinstance(revision, int) or revision < 0
            or action not in ("list", "checkpoint", "branch", "restore", "preview", "apply", "close_scene")):
        raise ValueError("Yêu cầu timeline không hợp lệ.")
    if label is not None and (not isinstance(label, str) or len(label) > 120):
        raise ValueError("Tên checkpoint hoặc nhánh không hợp lệ.")
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        state = _state(row["state_json"]) if row else {}
        if not row or row["mode"] not in SIMULATION_MODES or not isinstance(state, dict):
            raise DeleteSessionNotFound("Không tìm thấy phiên mô phỏng nhóm.")
        if state.get("simulation_revision") != revision:
            raise DeleteRevisionConflict("Phiên đã thay đổi. Hãy tải lại.")
        pack, history = _loads(row["pack_json"], {}), _loads(row["history_json"], [])
        if not isinstance(pack, dict) or not isinstance(history, list):
            raise ValueError("Dữ liệu phiên không hợp lệ.")

        def create_checkpoint(checkpoint_label):
            cid = uuid.uuid4().hex
            conn.execute("INSERT INTO timeline_checkpoints VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (cid, session_id, checkpoint_label, _dumps(pack), _dumps(state), _dumps(history), time.time()))
            return cid

        target = None
        if action in ("branch", "restore"):
            if not isinstance(checkpoint_id, str) or not checkpoint_id.strip():
                raise ValueError("Thiếu checkpoint.")
            target = conn.execute("SELECT * FROM timeline_checkpoints WHERE id = ? AND session_id = ?", (checkpoint_id, session_id)).fetchone()
            if not target:
                raise DeleteSessionNotFound("Không tìm thấy checkpoint trong phiên này.")
        result = {}
        if action == "checkpoint":
            create_checkpoint((label or "Checkpoint").strip() or "Checkpoint")
        elif action == "branch":
            branch_id = uuid.uuid4().hex
            branch_state = _state(target["state_json"])
            branch_state["simulation_revision"] = 0
            branch_history = _loads(target["history_json"], [])
            now = time.time()
            src_vault = conn.execute("SELECT vault_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
            conn.execute(
                "INSERT INTO sessions (id, mode, title, pack_json, state_json, history_json, turn_count, created_at, updated_at, vault_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (branch_id, row["mode"], (label or target["label"]).strip() or "Nhánh mới", target["pack_json"],
                 _dumps(branch_state), _dumps(branch_history), len(branch_history), now, now,
                 src_vault[0] if src_vault else None))
            conn.execute(
                "INSERT INTO turn_snapshots SELECT ?, snapshot_id, payload FROM turn_snapshots WHERE session_id=?",
                (branch_id, session_id),
            )
            result["branch_id"] = branch_id
        elif action in ("preview", "apply"):
            if not callable(editor) or not isinstance(changes, dict):
                raise ValueError("Thay đổi không hợp lệ.")
            new_state, diff = editor(pack, copy.deepcopy(state), changes)
            if not isinstance(new_state, dict) or not isinstance(diff, list):
                raise ValueError("Kết quả chỉnh trạng thái không hợp lệ.")
            result["diff"] = diff
            if action == "apply":
                create_checkpoint("Trước khi chỉnh")
                new_state["simulation_revision"] = revision + 1
                _mark_world_edited(history)
                conn.execute("UPDATE sessions SET state_json=?, history_json=?, updated_at=? WHERE id=?",
                             (_dumps(new_state), _dumps(history), time.time(), session_id))
                conn.execute("DELETE FROM simulation_commits WHERE session_id=?", (session_id,))
                result.update(state=new_state, history=history, pack=pack)
        elif action == "close_scene":
            from rplab.domains import presence as v3_presence
            from rplab.epistemic import scenes as v3_scenes
            create_checkpoint("Trước khi chốt cảnh")
            new_state = v3_presence.ensure_v3_state(pack, copy.deepcopy(state))
            rp_len = len([
                m for m in history
                if isinstance(m, dict) and m.get("in_context") is not False and m.get("speaker") != "command"
            ])
            cons = v3_scenes.consolidate_scene_deterministic(
                pack, new_state, history, end_index=rp_len, reason="manual_close_scene",
            )
            cons.pop("_segments", None)
            new_state["simulation_revision"] = revision + 1
            _mark_world_edited(history)
            conn.execute("UPDATE sessions SET state_json=?, history_json=?, updated_at=? WHERE id=?",
                         (_dumps(new_state), _dumps(history), time.time(), session_id))
            conn.execute("DELETE FROM simulation_commits WHERE session_id=?", (session_id,))
            result.update(state=new_state, history=history, pack=pack, consolidation=cons)
        elif action == "restore":
            create_checkpoint("Trước khi khôi phục")
            restored = _state(target["state_json"])
            restored_history = _loads(target["history_json"], [])
            restored_pack = _loads(target["pack_json"], {})
            restored["simulation_revision"] = revision + 1
            conn.execute("UPDATE sessions SET pack_json=?, state_json=?, history_json=?, turn_count=?, updated_at=? WHERE id=?",
                         (_dumps(restored_pack), _dumps(restored), _dumps(restored_history), len(restored_history), time.time(), session_id))
            conn.execute("DELETE FROM simulation_commits WHERE session_id=?", (session_id,))
            conn.execute("DELETE FROM traces WHERE session_id=?", (trace_sid,))
            conn.execute("INSERT INTO trace_invalidations(session_id, first_invalid_turn) VALUES (?, 0) "
                         "ON CONFLICT(session_id) DO UPDATE SET first_invalid_turn=0", (trace_sid,))
            result.update(state=restored, history=restored_history, pack=restored_pack, _invalidate_traces=True)
        result["checkpoints"] = [{"id": item["id"], "label": item["label"]} for item in conn.execute(
            "SELECT id,label FROM timeline_checkpoints WHERE session_id=? ORDER BY created_at, id", (session_id,)).fetchall()]
        return result


def inject_simulation_event(session_id: str, revision: int, location_id: str | None, text: str, *, db_path: str | None = None) -> dict[str, Any]:
    """Inject a witnessed environmental event into `location_id` (only local actors witness it)."""
    if (not isinstance(session_id, str) or not session_id.strip() or isinstance(revision, bool)
            or not isinstance(revision, int) or revision < 0 or not isinstance(text, str) or not text.strip()):
        raise ValueError("Phiên, revision hoặc nội dung biến cố không hợp lệ.")
    clean_text = text.strip()[:1200]
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        state = _state(row["state_json"]) if row else {}
        if not row or row["mode"] not in SIMULATION_MODES or not isinstance(state, dict):
            raise DeleteSessionNotFound("Không tìm thấy phiên mô phỏng nhóm.")
        if state.get("simulation_revision") != revision:
            raise DeleteRevisionConflict("Phiên đã thay đổi. Hãy tải lại.")
        pack = _loads(row["pack_json"], {})
        history = _loads(row["history_json"], [])
        if not isinstance(pack, dict) or not isinstance(history, list):
            raise ValueError("Dữ liệu phiên không hợp lệ.")

        from rplab.domains import living_world as v3_living, presence as v3_presence
        new_state = v3_presence.ensure_v3_state(pack, copy.deepcopy(state))
        locations = new_state.get("locations") or {}
        entities = new_state.get("entities") or {}
        target_loc = (location_id or "").strip() or (entities.get("user") or {}).get("location_id")
        if not target_loc or target_loc not in locations:
            raise ValueError(f"Địa điểm '{target_loc}' không tồn tại.")

        witnesses = v3_presence.present_entities_at(pack, new_state, target_loc)
        clock = copy.deepcopy(new_state.get("clock") or {})
        ev_obj = {
            "kind": "director_event",
            "actor_id": "nguoi_dan_truyen",
            "delivery_state": "public_room",
            "text": clean_text,
            "witnesses": list(witnesses),
            "observers": [],
            "location_id": target_loc,
            "clock": clock,
        }
        lw = v3_living.ensure_living_world(new_state)
        lw.setdefault("log", []).append(copy.deepcopy(ev_obj))
        if len(lw["log"]) > 60:
            lw["log"] = lw["log"][-60:]

        next_tid = max([int(m.get("turn_id") or 0) for m in history if isinstance(m, dict)] + [0]) + 1
        loc_name = str((locations.get(target_loc) or {}).get("name") or target_loc)
        hist_entry = {
            "turn_id": next_tid,
            "speaker": "nguoi_dan_truyen",
            "speaker_name": "Người dẫn chuyện",
            "content": clean_text,
            "delivery_state": "public_room",
            "channel_type": "in_person",
            "witnesses": list(witnesses),
            "observers": [],
            "events": [ev_obj],
            "director_event": {"location_id": target_loc, "location_name": loc_name},
            "stateBefore": copy.deepcopy(state),
        }
        history.append(hist_entry)
        q_state = new_state.setdefault("v3_turn_queue", {})
        if isinstance(q_state, dict):
            q_state["scene_location_id"] = target_loc
        new_state["simulation_revision"] = revision + 1
        conn.execute(
            "UPDATE sessions SET state_json=?, history_json=?, turn_count=?, updated_at=? WHERE id=?",
            (_dumps(new_state), _dumps(history), len(history), time.time(), session_id),
        )
        conn.execute("DELETE FROM simulation_commits WHERE session_id=?", (session_id,))
        return {"ok": True, "state": new_state, "history": history, "event": hist_entry}


def list_checkpoints(session_id: str, *, db_path: str | None = None) -> list[dict]:
    """List saved timeline checkpoints for a session belonging to the current vault."""
    if not session_id:
        return []
    with _LOCK, _db(db_path) as conn:
        row = conn.execute("SELECT vault_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if not row or not vault_ctx.owns(row["vault_id"]):
            return []
        rows = conn.execute(
            "SELECT id, label, created_at FROM timeline_checkpoints WHERE session_id = ? ORDER BY created_at, id",
            (session_id,),
        ).fetchall()
    return [{"id": r["id"], "label": r["label"], "created_at": r["created_at"]} for r in rows]


def delete_simulation_message(session_id, revision, index, trace_sid, *, db_path=None):
    """Delete one message and invalidate derived data in the same CAS transaction."""
    if (not isinstance(session_id, str) or not session_id.strip() or isinstance(revision, bool)
            or not isinstance(revision, int) or revision < 0 or isinstance(index, bool)
            or not isinstance(index, int) or index < 0):
        raise ValueError("Phiên, revision hoặc chỉ số tin không hợp lệ.")
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT mode, state_json, history_json FROM sessions WHERE id = ?", (session_id,)).fetchone()
        state = _state(row["state_json"]) if row else {}
        if not row or row["mode"] not in SIMULATION_MODES or not isinstance(state, dict):
            raise DeleteSessionNotFound("Không tìm thấy phiên mô phỏng nhóm.")
        if state.get("simulation_revision") != revision:
            raise DeleteRevisionConflict("Phiên đã thay đổi. Hãy tải lại trước khi xóa.")
        history = _loads(row["history_json"], [])
        if not isinstance(history, list) or index >= len(history):
            raise ValueError("Không tìm thấy tin tại vị trí này.")
        message = history[index]
        if not isinstance(message, dict):
            raise ValueError("Tin cần xóa không hợp lệ.")
        cutoff = _invalidate_message_traces(conn, trace_sid, history, index)
        _invalidate_session_embeddings(conn, session_id, [message.get("turn_id")])
        # The newest message can be undone: the world goes back to how it was before that message.
        # An older one only leaves the history, since the messages after it built on its effects.
        undoable = index == len(history) - 1 and not message.get("world_edited_after")
        restored = _message_snapshot(conn, session_id, message) if undoable else None
        if isinstance(restored, dict) and isinstance(restored.get("entities"), dict):
            state = restored
        else:
            restored = None
            last_user = next((i for i in range(len(history) - 1, -1, -1)
                              if isinstance(history[i], dict) and history[i].get("speaker") == "user"), len(history) - 1)
            if index >= last_user:
                state["owed"] = []
                state["requested_replies"] = []
        del history[index]
        state["simulation_revision"] = revision + 1
        conn.execute("UPDATE sessions SET state_json = ?, history_json = ?, turn_count = ?, updated_at = ? WHERE id = ?",
                     (_dumps(state), _dumps(history), len(history), time.time(), session_id))
        conn.execute("DELETE FROM simulation_commits WHERE session_id = ?", (session_id,))
        return {"state": state, "history": history, "state_restored": restored is not None, "_trace_cutoff": cutoff}


def legacy_trace_invalidated(session_id, turn_id, *, db_path=None):
    with _LOCK, _db(db_path) as conn:
        row = conn.execute("SELECT first_invalid_turn FROM trace_invalidations WHERE session_id = ?", (session_id,)).fetchone()
    return bool(row and turn_id >= row["first_invalid_turn"])


def commit_simulation_turn(session_id: str, request_id: str, revision: int,
                           commit: dict, user_input: str, *, db_path: str | None = None) -> dict:
    """Atomically save the turn and its response before publishing its commit event."""
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row, original_state, cached = _simulation_row(conn, session_id, request_id, revision)
        if cached is not None:
            return cached
        if not isinstance(commit, dict) or commit.get("type") != "commit":
            raise ValueError("Kết quả lượt mô phỏng không hợp lệ.")
        turn = commit.get("turn")
        new_state = commit.get("state")
        if (not isinstance(turn, dict) or not isinstance(turn.get("content"), str)
                or (not turn["content"].strip() and not (turn.get("reaction_action") == "silent" and turn.get("events") == []))
                or not isinstance(new_state, dict)):
            raise ValueError("Kết quả lượt mô phỏng không hợp lệ.")
        history = _loads(row["history_json"], [])
        if not isinstance(history, list):
            raise ValueError("Lịch sử phiên mô phỏng không hợp lệ.")
        response = copy.deepcopy(commit)
        turn = response["turn"]
        turn["snapshot_id"] = _store_snapshot(conn, session_id, original_state)
        response["state"]["simulation_revision"] = revision + 1
        if user_input:
            u_ch = turn.get("user_channel_type") or turn.get("channel_type")
            u_chs = turn.get("user_channel_types")
            u_ds = turn.get("user_delivery_state")
            history.append({
                "turn_id": turn.get("turn_id", len(history) + 2) - 1,
                "speaker": "user",
                "content": user_input,
                "channel_type": u_ch,
                **({"channel_types": copy.deepcopy(u_chs)} if isinstance(u_chs, list) and u_chs else {}),
                **({"delivery_state": u_ds} if u_ds else {}),
                "witnesses": copy.deepcopy(turn.get("user_witnesses") or []),
                "events": copy.deepcopy(turn.get("user_events") or []),
                **({"reply_to": copy.deepcopy(turn["user_reply_to"])} if turn.get("user_reply_to") else {}),
                "stateBefore": copy.deepcopy(original_state),
            })
        _user_meta_keys = (
            "user_witnesses",
            "user_events",
            "user_channel_type",
            "user_channel_types",
            "user_delivery_state",
            "user_reply_to",
        )
        assistant_turn = {k: copy.deepcopy(v) for k, v in turn.items() if k not in _user_meta_keys}
        assistant_turn["stateBefore"] = copy.deepcopy(original_state)
        history.append(assistant_turn)
        for old in history[:-18]:
            if isinstance(old, dict):
                old.pop("stateBefore", None)
        conn.execute(
            "UPDATE sessions SET state_json = ?, history_json = ?, turn_count = ?, updated_at = ? WHERE id = ?",
            (_dumps(response["state"]), _dumps(history), len(history), time.time(), session_id),
        )
        conn.execute(
            """INSERT INTO simulation_commits (session_id, request_id, source_revision, response_json)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(session_id) DO UPDATE SET
                 request_id=excluded.request_id, source_revision=excluded.source_revision,
                 response_json=excluded.response_json""",
            (session_id, request_id, revision, _dumps(response)),
        )
        return response


def rename_session(session_id: str, title: str, *, db_path: str | None = None) -> dict | None:
    """Rename an existing session; returns updated metadata or None if not found."""
    sid = (session_id or "").strip()
    clean_title = (title or "").strip()
    if not sid or not clean_title:
        return None
    now = time.time()
    with _LOCK, _db(db_path) as conn:
        cur = conn.execute(
            "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
            (clean_title, now, sid),
        )
        if cur.rowcount == 0:
            return None
    return {"ok": True, "id": sid, "title": clean_title, "updated_at": now}


def delete_session(session_id: str, *, db_path: str | None = None) -> bool:
    """Delete a session and its associated traces; returns True if a session existed."""
    sid = (session_id or "").strip()
    if not sid:
        return False
    with _LOCK, _db(db_path) as conn:
        conn.execute("DELETE FROM traces WHERE session_id = ?", (sid,))
        conn.execute("DELETE FROM embedding_cache WHERE scope = ?", (f"session:{sid}",))
        conn.execute("DELETE FROM memory_atoms WHERE session_id = ?", (sid,))
        conn.execute("DELETE FROM memory_atom_sources WHERE session_id = ?", (sid,))
        conn.execute("DELETE FROM message_reactions WHERE session_id = ?", (sid,))
        conn.execute("DELETE FROM trace_invalidations WHERE session_id = ?", (sid,))
        # turn_snapshots, timeline_checkpoints and simulation_commits go with the row (ON DELETE CASCADE).
        cur = conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
        return cur.rowcount > 0


def _stored_settings(conn, scope: str) -> tuple[dict, str] | None:
    row = conn.execute("SELECT data_json FROM settings WHERE scope = ?", (vault_ctx.scope_name(scope),)).fetchone()
    if not row:
        return None
    val = _loads(row["data_json"], {})
    return (val if isinstance(val, dict) else {}), row["data_json"]


def get_settings(scope: str, *, db_path: str | None = None) -> dict:
    """The settings saved for a scope, in the current shape: known options only, never an API key."""
    sc = (scope or "").strip()
    if not sc:
        return {}
    with _LOCK, _db(db_path) as conn:
        stored = _stored_settings(conn, sc)
    return {} if stored is None else rp_settings.migrate_settings(stored[0])[0]


def upgrade_settings(scope: str, store_secrets, *, db_path: str | None = None) -> bool:
    """Rewrite a row an older page saved in the current shape. True when it was rewritten.

    The API keys it held go to ``store_secrets({vault entry: key})`` first: only the open vault can
    encrypt them. A save that lands in between wins; the row is then upgraded on the next unlock.
    """
    sc = (scope or "").strip()
    with _LOCK, _db(db_path) as conn:
        stored = _stored_settings(conn, sc) if sc else None
    if stored is None or rp_settings.is_current(stored[0]):
        return False
    clean, secrets = rp_settings.migrate_settings(stored[0])
    if secrets:
        store_secrets(secrets)
    with _LOCK, _db(db_path) as conn:
        cur = conn.execute(
            "UPDATE settings SET data_json = ?, updated_at = ? WHERE scope = ? AND data_json = ?",
            (_dumps(clean), time.time(), vault_ctx.scope_name(sc), stored[1]),
        )
    return bool(cur.rowcount)


def save_settings(scope: str, data: dict, *, db_path: str | None = None) -> dict:
    """Persist the settings for a scope (known options only: API keys belong in the vault)."""
    sc = (scope or "").strip()
    if not sc:
        raise ValueError("scope is required")
    now = time.time()
    payload = rp_settings.migrate_settings(data)[0]
    with _LOCK, _db(db_path) as conn:
        conn.execute(
            """
            INSERT INTO settings (scope, data_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(scope) DO UPDATE SET
                data_json = excluded.data_json,
                updated_at = excluded.updated_at
            """,
            (vault_ctx.scope_name(sc), _dumps(payload), now),
        )
    return {"ok": True, "scope": sc, "updated_at": now}


def get_lorebooks(scope: str, *, db_path: str | None = None) -> list:
    """Load saved lorebooks list for a scope ('single' or 'group')."""
    sc = (scope or "").strip()
    if not sc:
        return []
    with _LOCK, _db(db_path) as conn:
        row = conn.execute("SELECT data_json FROM lorebooks WHERE scope = ?", (vault_ctx.scope_name(sc),)).fetchone()
    if not row:
        return []
    val = _loads(row["data_json"], [])
    return val if isinstance(val, list) else []


def save_lorebooks(scope: str, data: list, *, db_path: str | None = None) -> dict:
    """Persist lorebooks list for a scope."""
    sc = (scope or "").strip()
    if not sc:
        raise ValueError("scope is required")
    now = time.time()
    payload = data if isinstance(data, list) else []
    with _LOCK, _db(db_path) as conn:
        conn.execute(
            """
            INSERT INTO lorebooks (scope, data_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(scope) DO UPDATE SET
                data_json = excluded.data_json,
                updated_at = excluded.updated_at
            """,
            (vault_ctx.scope_name(sc), _dumps(payload), now),
        )
    return {"ok": True, "scope": sc, "updated_at": now}


def get_editor_world(world_id: str = "current", *, db_path: str | None = None) -> dict | None:
    """Load saved world draft from editor_worlds, or None if not saved yet."""
    wid = (world_id or "current").strip()
    with _LOCK, _db(db_path) as conn:
        row = conn.execute(
            "SELECT id, title, world_json, updated_at FROM editor_worlds WHERE id = ?",
            (vault_ctx.scope_name(wid),),
        ).fetchone()
    if not row:
        return None
    return {
        "id": wid,
        "title": row["title"],
        "world": _loads(row["world_json"], None),
        "updated_at": row["updated_at"],
    }


def save_editor_world(world_data: dict, world_id: str = "current", *, db_path: str | None = None) -> dict:
    """Save editor world-v2 JSON draft into SQLite."""
    wid = (world_id or "current").strip()
    payload = world_data if isinstance(world_data, dict) else {}
    title = str(((payload.get("meta") or payload.get("world") or {}).get("name") or payload.get("title") or "")).strip()
    now = time.time()
    with _LOCK, _db(db_path) as conn:
        conn.execute(
            """
            INSERT INTO editor_worlds (id, title, world_json, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                world_json = excluded.world_json,
                updated_at = excluded.updated_at
            """,
            (vault_ctx.scope_name(wid), title, _dumps(payload), now),
        )
    return {"ok": True, "id": wid, "title": title, "updated_at": now}


def save_trace(
    session_id: str,
    turn_id: int,
    trace_obj: dict,
    prefix_hash: str = "",
    *,
    db_path: str | None = None,
) -> dict:
    """Persist an X-Ray prompt trace record into SQLite."""
    sid = (session_id or "default").strip() or "default"
    tid = int(turn_id or 0)
    now = time.time()
    with _LOCK, _db(db_path) as conn:
        conn.execute(
            """
            INSERT INTO traces (session_id, turn_id, prefix_hash, trace_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(session_id, turn_id) DO UPDATE SET
                prefix_hash = excluded.prefix_hash,
                trace_json = excluded.trace_json,
                created_at = excluded.created_at
            """,
            (sid, tid, prefix_hash or "", _dumps(trace_obj), now),
        )
    return {"ok": True, "session_id": sid, "turn_id": tid}


def load_trace(session_id: str, turn_id: int, *, db_path: str | None = None) -> dict | None:
    """Load an X-Ray trace record from SQLite by session_id and turn_id."""
    sid = (session_id or "default").strip() or "default"
    tid = int(turn_id or 0)
    with _LOCK, _db(db_path) as conn:
        row = conn.execute(
            "SELECT trace_json FROM traces WHERE session_id = ? AND turn_id = ?",
            (sid, tid),
        ).fetchone()
    if not row:
        return None
    val = _loads(row["trace_json"], None)
    return val if isinstance(val, dict) else None


def get_last_prefix_hash(session_id: str, *, db_path: str | None = None) -> str:
    """Return the most recent prefix_hash recorded for session_id."""
    sid = (session_id or "default").strip() or "default"
    with _LOCK, _db(db_path) as conn:
        row = conn.execute(
            "SELECT prefix_hash FROM traces WHERE session_id = ? ORDER BY turn_id DESC LIMIT 1",
            (sid,),
        ).fetchone()
    return str(row["prefix_hash"]) if row and row["prefix_hash"] else ""


def get_cached_embeddings(
    model_id: str,
    scope: str,
    item_keys: list[str] | tuple[str, ...],
    *,
    db_path: str | None = None,
) -> dict[str, tuple[str, list[float]]]:
    """Fetch cached embedding vectors keyed by item_key -> (text_hash, vector)."""
    keys = [str(k) for k in (item_keys or []) if isinstance(k, str) and k]
    if not model_id or not scope or not keys:
        return {}
    out: dict[str, tuple[str, list[float]]] = {}
    with _LOCK, _db(db_path) as conn:
        for start in range(0, len(keys), 500):
            batch = keys[start:start + 500]
            placeholders = ",".join("?" for _ in batch)
            rows = conn.execute(
                f"SELECT item_key, text_hash, vector_json FROM embedding_cache "
                f"WHERE model_id = ? AND scope = ? AND item_key IN ({placeholders})",
                [model_id, scope, *batch],
            ).fetchall()
            for row in rows:
                vec = _loads(row["vector_json"], None)
                if isinstance(vec, list) and vec and all(isinstance(v, (int, float)) for v in vec):
                    out[row["item_key"]] = (row["text_hash"], [float(v) for v in vec])
    return out


def put_cached_embeddings(
    model_id: str,
    scope: str,
    entries: list[tuple[str, str, list[float]]] | tuple[tuple[str, str, list[float]], ...],
    *,
    db_path: str | None = None,
) -> int:
    """Upsert (item_key, text_hash, vector) rows into embedding_cache."""
    if not model_id or not scope or not entries:
        return 0
    now = time.time()
    rows = []
    for item_key, text_hash, vector in entries:
        if not item_key or not text_hash or not isinstance(vector, list) or not vector:
            continue
        rows.append((model_id, scope, str(item_key), str(text_hash), _dumps([float(v) for v in vector]), len(vector), now))
    if not rows:
        return 0
    with _LOCK, _db(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO embedding_cache (model_id, scope, item_key, text_hash, vector_json, dim, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(model_id, scope, item_key) DO UPDATE SET
                text_hash = excluded.text_hash,
                vector_json = excluded.vector_json,
                dim = excluded.dim,
                created_at = excluded.created_at
            """,
            rows,
        )
    return len(rows)


def delete_cached_embeddings(
    scope: str,
    *,
    key_prefix: str | None = None,
    model_id: str | None = None,
    db_path: str | None = None,
) -> int:
    """Delete cached embeddings for a scope (optionally filtered by key prefix or model_id)."""
    if not scope:
        return 0
    clauses = ["scope = ?"]
    params: list[Any] = [scope]
    if model_id:
        clauses.append("model_id = ?")
        params.append(model_id)
    if key_prefix:
        clauses.append("item_key LIKE ?")
        params.append(f"{key_prefix}%")
    with _LOCK, _db(db_path) as conn:
        cur = conn.execute(f"DELETE FROM embedding_cache WHERE {' AND '.join(clauses)}", params)
        return cur.rowcount


# ----------------------------------------------------------------------------- Memory atoms
def memory_atom_processed(session_id: str, *, db_path: str | None = None) -> set[tuple[Any, str]]:
    """Return ``{(turn_id, source_hash)}`` already atomized (including those that yielded nothing)."""
    sid = (session_id or "").strip()
    if not sid:
        return set()
    with _LOCK, _db(db_path) as conn:
        rows = conn.execute(
            "SELECT turn_id, source_hash FROM memory_atom_sources WHERE session_id = ?", (sid,),
        ).fetchall()
    return {(row["turn_id"], row["source_hash"]) for row in rows}


def save_memory_atoms(
    session_id: str,
    sources: list[tuple[Any, str]],
    atoms: list[dict],
    *,
    status: str = "done",
    cost: float = 0.0,
    db_path: str | None = None,
) -> int:
    """Mark ``sources`` processed and store their atoms atomically. Returns atoms written."""
    sid = (session_id or "").strip()
    if not sid or not sources:
        return 0
    now = time.time()
    counts: dict[tuple[Any, str], int] = {}
    for a in atoms or []:
        k = (a.get("turn_id"), a.get("source_hash"))
        counts[k] = counts.get(k, 0) + 1
    share = float(cost or 0.0) / max(1, len(sources))
    with _LOCK, _db(db_path) as conn:
        for turn_id, src_hash in sources:
            conn.execute(
                "DELETE FROM memory_atoms WHERE session_id = ? AND turn_id IS ? AND source_hash = ?",
                (sid, turn_id, src_hash),
            )
            conn.execute(
                "INSERT OR REPLACE INTO memory_atom_sources "
                "(session_id, turn_id, source_hash, status, atom_count, cost, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sid, turn_id, src_hash, status, counts.get((turn_id, src_hash), 0), share, now),
            )
        written = 0
        valid = set(sources)
        for a in atoms or []:
            if (a.get("turn_id"), a.get("source_hash")) not in valid:
                continue
            conn.execute(
                "INSERT INTO memory_atoms (session_id, turn_id, source_hash, atom_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (sid, a.get("turn_id"), a.get("source_hash"), _dumps(a), now),
            )
            written += 1
    return written


def load_memory_atoms(session_id: str, *, db_path: str | None = None) -> list[dict]:
    """Load every stored atom of a session (callers filter by live history)."""
    sid = (session_id or "").strip()
    if not sid:
        return []
    with _LOCK, _db(db_path) as conn:
        rows = conn.execute(
            "SELECT id, atom_json FROM memory_atoms WHERE session_id = ? ORDER BY id", (sid,),
        ).fetchall()
    out = []
    for row in rows:
        atom = _loads(row["atom_json"], None)
        if isinstance(atom, dict):
            atom["atom_id"] = row["id"]
            out.append(atom)
    return out


def set_pack_avatars(session_id: str, avatars: dict[str, str | None], *, db_path: str | None = None) -> dict:
    """Change only ``characters[id].meta.avatar`` in a session's pack (state and history are left alone).

    ``avatars`` maps a character id to an avatar URL, or to ``None`` to remove it. Unknown ids are skipped.
    Returns the updated pack.
    """
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT pack_json, vault_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise KeyError(session_id)
        if not vault_ctx.owns(row["vault_id"]):
            raise ValueError("Phiên này thuộc vault khác.")
        pack = _loads(row["pack_json"], {})
        chars = pack.get("characters") if isinstance(pack, dict) else None
        if not isinstance(chars, dict):
            return pack
        for cid, url in (avatars or {}).items():
            ch = chars.get(cid)
            if not isinstance(ch, dict):
                continue
            meta = ch.setdefault("meta", {})
            if url:
                meta["avatar"] = url
            else:
                meta.pop("avatar", None)
        conn.execute("UPDATE sessions SET pack_json=? WHERE id=?", (_dumps(pack), session_id))
        return pack


SPEND_COLUMNS = (
    "ts", "vault_id", "session_id", "route", "purpose", "model", "provider", "prompt_tokens",
    "cached_tokens", "completion_tokens", "reasoning_tokens", "cost", "ok", "gen_id",
)


def record_spend(row: dict, *, db_path: str | None = None) -> None:
    """Append one paid-call row (see ``rplab.providers.spend``)."""
    with _LOCK, _db(db_path) as conn:
        conn.execute(
            f"INSERT INTO spend_ledger ({', '.join(SPEND_COLUMNS)}) VALUES ({', '.join('?' * len(SPEND_COLUMNS))})",
            tuple(row.get(c) for c in SPEND_COLUMNS),
        )


def spend_summary(*, since: float, vault_id: str | None = None, owner: bool = True,
                  db_path: str | None = None) -> dict:
    """Totals since ``since`` grouped by purpose, model and route.

    ``owner`` sees rows without a vault too (the server's own .env key); another vault sees only its rows.
    """
    where, args = "ts >= ?", [since]
    if vault_id is not None:
        where += " AND (vault_id = ? OR vault_id IS NULL)" if owner else " AND vault_id = ?"
        args.append(vault_id)
    sums = ("COUNT(*) AS calls, COALESCE(SUM(cost), 0) AS cost, COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens, "
            "COALESCE(SUM(cached_tokens), 0) AS cached_tokens, COALESCE(SUM(completion_tokens), 0) AS completion_tokens, "
            "COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens, SUM(1 - ok) AS failed")
    with _LOCK, _db(db_path) as conn:
        def grouped(col: str) -> list[dict]:
            rows = conn.execute(
                f"SELECT {col} AS name, {sums} FROM spend_ledger WHERE {where} GROUP BY {col} ORDER BY cost DESC",
                args,
            ).fetchall()
            return [dict(r) for r in rows]

        total = dict(conn.execute(f"SELECT {sums} FROM spend_ledger WHERE {where}", args).fetchone())
        return {
            "since": since,
            "total": total,
            "by_purpose": grouped("purpose"),
            "by_model": grouped("model"),
            "by_route": grouped("route"),
        }


# --------------------------------------------------------------------------- Vault KV & Library


def get_vault_doc(key: str, default: Any = None, *, db_path: str | None = None) -> Any:
    """Load an arbitrary vault-scoped JSON document from ``vault_kv``."""
    k = (key or "").strip()
    if not k:
        return copy.deepcopy(default)
    with _LOCK, _db(db_path) as conn:
        row = conn.execute("SELECT data_json FROM vault_kv WHERE scope = ?", (vault_ctx.scope_name(k),)).fetchone()
    if not row:
        return copy.deepcopy(default)
    val = _loads(row["data_json"], default)
    return val if val is not None else copy.deepcopy(default)


def save_vault_doc(key: str, data: Any, *, db_path: str | None = None) -> dict:
    """Persist an arbitrary vault-scoped JSON document into ``vault_kv``."""
    k = (key or "").strip()
    if not k:
        raise ValueError("key is required")
    now = time.time()
    with _LOCK, _db(db_path) as conn:
        conn.execute(
            """
            INSERT INTO vault_kv (scope, data_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(scope) DO UPDATE SET
                data_json = excluded.data_json,
                updated_at = excluded.updated_at
            """,
            (vault_ctx.scope_name(k), _dumps(data), now),
        )
    return {"ok": True, "key": k, "updated_at": now}


def _library_meta_fields(kind: str, data: dict) -> tuple[str, str, str, str]:
    d = data if isinstance(data, dict) else {}
    if kind == "char":
        meta = d.get("meta") if isinstance(d.get("meta"), dict) else {}
        core = d.get("core") if isinstance(d.get("core"), dict) else {}
        slug_val = str(d.get("id") or "").strip()
        name = str(meta.get("name") or slug_val or "Nhân vật mới").strip()
        summary = str(core.get("one_liner") or "").strip()
        avatar = str(meta.get("avatar") or "").strip()
        return slug_val, name, summary, avatar
    meta = d.get("meta") if isinstance(d.get("meta"), dict) else {}
    op = d.get("opening") if isinstance(d.get("opening"), dict) else {}
    slug_val = str(d.get("id") or "").strip()
    name = str(meta.get("name") or d.get("title") or slug_val or "Thế giới mới").strip()
    genre = str(meta.get("genre") or "").strip()
    narr = str(op.get("narration") or "").strip()
    summary = genre or (narr[:120] + ("…" if len(narr) > 120 else ""))
    return slug_val, name, summary, ""


def _library_row_summary(row: sqlite3.Row) -> dict:
    data = _loads(row["data_json"], {})
    if not isinstance(data, dict):
        data = {}
    out = {
        "id": row["id"],
        "kind": row["kind"],
        "slug": row["slug"],
        "name": row["name"],
        "summary": row["summary"],
        "avatar": row["avatar"],
        "version": int(row["version"] or 1),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if row["kind"] == "char":
        meta = data.get("meta") or {}
        voice = data.get("voice") or {}
        raw_gr = data.get("greetings")
        gr_count = len([g for g in raw_gr if str(g).strip()]) if isinstance(raw_gr, list) else 0
        if not gr_count and (data.get("first_mes") or (data.get("mo_dau") or {}).get("loi_dan")):
            gr_count = 1
        out.update({
            "dialect": str(voice.get("dialect") or ""),
            "age": meta.get("age"),
            "gender": str(meta.get("gender") or ""),
            "greetings_count": gr_count,
        })
    else:
        meta = data.get("meta") or {}
        chars = data.get("characters") or {}
        cast = data.get("cast") or []
        locs = data.get("locations") or {}
        cast_avatars = []
        source_cards = {}
        for entry in cast:
            if not isinstance(entry, dict):
                continue
            cid = str(entry.get("char_id") or "")
            if not cid:
                continue
            ch = chars.get(cid) if isinstance(chars, dict) else None
            cmeta = (ch or {}).get("meta") or {}
            if len(cast_avatars) < 5:
                cast_avatars.append({
                    "id": cid,
                    "name": str(cmeta.get("name") or cid),
                    "avatar": str(cmeta.get("avatar") or ""),
                })
            if entry.get("source_card_id"):
                source_cards[cid] = {
                    "source_card_id": entry.get("source_card_id"),
                    "source_card_version": int(entry.get("source_card_version") or 1),
                }
        out.update({
            "genre": str(meta.get("genre") or ""),
            "cast_count": len(cast),
            "location_count": len(locs) if isinstance(locs, dict) else 0,
            "cast_avatars": cast_avatars,
            "source_cards": source_cards,
        })
    return out


def list_library(kind: str | None = None, *, limit: int = 200, db_path: str | None = None) -> list[dict]:
    """List library items (``char`` / ``world``) belonging to the current vault."""
    if kind is not None and kind not in ("char", "world"):
        raise ValueError("kind phải là 'char' hoặc 'world'")
    vclause, vargs = vault_ctx.session_owner_clause()
    with _LOCK, _db(db_path) as conn:
        if kind:
            rows = conn.execute(
                "SELECT id, kind, slug, name, summary, avatar, version, data_json, created_at, updated_at"
                f" FROM library_items WHERE kind = ?{vclause} ORDER BY updated_at DESC LIMIT ?",
                (kind, *vargs, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, kind, slug, name, summary, avatar, version, data_json, created_at, updated_at"
                f" FROM library_items WHERE 1=1{vclause} ORDER BY updated_at DESC LIMIT ?",
                (*vargs, int(limit)),
            ).fetchall()
    return [_library_row_summary(r) for r in rows]


def get_library_item(item_id: str, *, db_path: str | None = None) -> dict | None:
    """Load one library item if it exists and belongs to the current vault."""
    iid = (item_id or "").strip()
    if not iid:
        return None
    with _LOCK, _db(db_path) as conn:
        row = conn.execute("SELECT * FROM library_items WHERE id = ?", (iid,)).fetchone()
    if not row or not vault_ctx.owns(row["vault_id"]):
        return None
    data = _loads(row["data_json"], {})
    summary = _library_row_summary(row)
    summary["data"] = data if isinstance(data, dict) else {}
    return summary


def save_library_item(kind: str, data: dict, item_id: str | None = None, *, db_path: str | None = None) -> dict:
    """Create or update a library item, incrementing ``version`` on updates."""
    if kind not in ("char", "world"):
        raise ValueError("kind phải là 'char' hoặc 'world'")
    payload = copy.deepcopy(data) if isinstance(data, dict) else {}
    slug_val, name, summary, avatar = _library_meta_fields(kind, payload)
    now = time.time()
    iid = (item_id or "").strip()
    with _LOCK, _db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT vault_id, version, created_at, kind FROM library_items WHERE id = ?", (iid,)).fetchone() if iid else None
        if existing is not None:
            if not vault_ctx.owns(existing["vault_id"]):
                raise PermissionError("Tài nguyên thuộc vault khác.")
            if existing["kind"] != kind:
                raise ValueError("Không thể đổi loại tài nguyên.")
            version = int(existing["version"] or 1) + 1
            created_at = float(existing["created_at"] or now)
            conn.execute(
                """
                UPDATE library_items
                SET slug = ?, name = ?, summary = ?, avatar = ?, version = ?, data_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (slug_val, name, summary, avatar, version, _dumps(payload), now, iid),
            )
        else:
            iid = iid or f"{kind}_{uuid.uuid4().hex[:10]}"
            vault_id = vault_ctx.stamp_id()
            conn.execute(
                """
                INSERT INTO library_items
                    (id, kind, vault_id, slug, name, summary, avatar, version, data_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (iid, kind, vault_id, slug_val, name, summary, avatar, _dumps(payload), now, now),
            )
        row = conn.execute("SELECT * FROM library_items WHERE id = ?", (iid,)).fetchone()
    out = _library_row_summary(row)
    out["data"] = payload
    return out


def delete_library_item(item_id: str, *, db_path: str | None = None) -> bool:
    """Delete one library item owned by the current vault."""
    iid = (item_id or "").strip()
    if not iid:
        return False
    with _LOCK, _db(db_path) as conn:
        row = conn.execute("SELECT vault_id FROM library_items WHERE id = ?", (iid,)).fetchone()
        if not row:
            return False
        if not vault_ctx.owns(row["vault_id"]):
            raise PermissionError("Tài nguyên thuộc vault khác.")
        cur = conn.execute("DELETE FROM library_items WHERE id = ?", (iid,))
        return bool(cur.rowcount)


def ensure_library_migrated(*, db_path: str | None = None) -> None:
    """One-time lazy migration of the legacy ``editor_worlds('current')`` draft into ``library_items``."""
    meta = get_vault_doc("library_meta", {}, db_path=db_path)
    if isinstance(meta, dict) and meta.get("migrated_editor_draft"):
        return
    draft = get_editor_world("current", db_path=db_path)
    world = (draft or {}).get("world") if isinstance(draft, dict) else None
    if isinstance(world, dict) and not list_library("world", limit=1, db_path=db_path):
        has_content = bool(
            (world.get("cast") or [])
            or (world.get("locations") or {})
            or str((world.get("meta") or {}).get("name") or "").strip() not in ("", "Thế giới mới")
        )
        if has_content:
            save_library_item("world", world, db_path=db_path)
    next_meta = dict(meta) if isinstance(meta, dict) else {}
    next_meta["migrated_editor_draft"] = True
    save_vault_doc("library_meta", next_meta, db_path=db_path)
