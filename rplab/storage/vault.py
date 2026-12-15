"""Vault keys: one key opens one person's space (V4 Phase 4).

- The server stores only a slow scrypt hash of each vault key, never the key.
- API keys a person saves are encrypted with AES-GCM under a key derived from their vault key,
  so while nobody has that vault open the server cannot read them.
- The owner's vault maps to the data that existed before vaults (``vault_id`` NULL / unprefixed
  scopes) and may fall back to the server's ``.env`` keys; other vaults never see those keys.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
import uuid
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from rplab.storage import db
from rplab.storage.vault_ctx import current, env_override, scope_name, session_owner_clause, use  # noqa: F401

MIN_KEY_LEN = 16
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}
SECRET_NAMES = ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "VERTEX_API_KEY", "VENICE_API_KEY")

# ---- storage ---------------------------------------------------------------------------
def init(db_path: str | None = None) -> None:
    with db._db(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS vaults (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                is_owner INTEGER NOT NULL DEFAULT 0,
                key_salt TEXT NOT NULL,
                key_hash TEXT NOT NULL,
                enc_salt TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS vault_secrets (
                vault_id TEXT NOT NULL,
                name TEXT NOT NULL,
                nonce TEXT NOT NULL,
                ciphertext TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (vault_id, name)
            );
            """
        )


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _unb64(s: str) -> bytes:
    return base64.b64decode(s.encode())


def _scrypt(key: str, salt: bytes) -> bytes:
    return hashlib.scrypt(key.encode("utf-8"), salt=salt, maxmem=64 * 1024 * 1024, **SCRYPT)


def generate_key() -> str:
    return secrets.token_urlsafe(18)  # 24 chars


def create_vault(name: str, key: str | None = None, *, owner: bool = False, db_path: str | None = None) -> tuple[str, str]:
    """Create a vault; returns ``(vault_id, key)``. A missing key is generated."""
    init(db_path)
    key = key or generate_key()
    if len(key) < MIN_KEY_LEN:
        raise ValueError(f"Khóa vault cần ít nhất {MIN_KEY_LEN} ký tự.")
    if find_vault(key, db_path=db_path):
        raise ValueError("Khóa này đã được dùng cho một vault khác.")
    vid = "v_" + uuid.uuid4().hex[:10]
    ksalt, esalt = os.urandom(16), os.urandom(16)
    with db._db(db_path) as conn:
        if owner and conn.execute("SELECT 1 FROM vaults WHERE is_owner = 1").fetchone():
            raise ValueError("Đã có vault chủ dự án.")
        conn.execute(
            "INSERT INTO vaults VALUES (?, ?, ?, ?, ?, ?, ?)",
            (vid, name.strip()[:60] or "Vault", 1 if owner else 0, _b64(ksalt), _b64(_scrypt(key, ksalt)), _b64(esalt), time.time()),
        )
    return vid, key


def rekey_vault(vault_id: str, new_key: str | None = None, *, db_path: str | None = None) -> str:
    """Owner-side reset: new key, sessions kept, saved API keys dropped (they cannot be decrypted)."""
    init(db_path)
    new_key = new_key or generate_key()
    if len(new_key) < MIN_KEY_LEN:
        raise ValueError(f"Khóa vault cần ít nhất {MIN_KEY_LEN} ký tự.")
    ksalt, esalt = os.urandom(16), os.urandom(16)
    with db._db(db_path) as conn:
        cur = conn.execute(
            "UPDATE vaults SET key_salt = ?, key_hash = ?, enc_salt = ? WHERE id = ?",
            (_b64(ksalt), _b64(_scrypt(new_key, ksalt)), _b64(esalt), vault_id),
        )
        if not cur.rowcount:
            raise ValueError(f"Không có vault {vault_id}.")
        conn.execute("DELETE FROM vault_secrets WHERE vault_id = ?", (vault_id,))
    return new_key


def list_vaults(*, db_path: str | None = None) -> list[dict]:
    init(db_path)
    with db._db(db_path) as conn:
        rows = conn.execute("SELECT id, name, is_owner, created_at FROM vaults ORDER BY created_at").fetchall()
    return [{"id": r[0], "name": r[1], "owner": bool(r[2]), "created_at": r[3]} for r in rows]


def find_vault(key: str, *, db_path: str | None = None) -> dict | None:
    """Return the vault opened by ``key`` (constant-time compare against every stored hash)."""
    if not key or len(key) < MIN_KEY_LEN:
        return None
    init(db_path)
    with db._db(db_path) as conn:
        rows = conn.execute("SELECT id, name, is_owner, key_salt, key_hash, enc_salt FROM vaults").fetchall()
    hit = None
    for vid, name, is_owner, ksalt, khash, esalt in rows:
        if hmac.compare_digest(_scrypt(key, _unb64(ksalt)), _unb64(khash)) and hit is None:
            hit = {"id": vid, "name": name, "owner": bool(is_owner), "enc_key": _scrypt(key, _unb64(esalt))}
    return hit


def set_secret(vault: dict, name: str, value: str, *, db_path: str | None = None) -> None:
    if name not in SECRET_NAMES:
        raise ValueError(f"Không hỗ trợ khóa {name}.")
    init(db_path)
    with db._db(db_path) as conn:
        if not value:
            conn.execute("DELETE FROM vault_secrets WHERE vault_id = ? AND name = ?", (vault["id"], name))
            return
        nonce = os.urandom(12)
        ct = AESGCM(vault["enc_key"]).encrypt(nonce, value.encode("utf-8"), f"{vault['id']}:{name}".encode())
        conn.execute(
            "INSERT OR REPLACE INTO vault_secrets VALUES (?, ?, ?, ?, ?)",
            (vault["id"], name, _b64(nonce), _b64(ct), time.time()),
        )


def load_secrets(vault: dict, *, db_path: str | None = None) -> dict[str, str]:
    init(db_path)
    with db._db(db_path) as conn:
        rows = conn.execute("SELECT name, nonce, ciphertext FROM vault_secrets WHERE vault_id = ?", (vault["id"],)).fetchall()
    out: dict[str, str] = {}
    for name, nonce, ct in rows:
        try:
            out[name] = AESGCM(vault["enc_key"]).decrypt(_unb64(nonce), _unb64(ct), f"{vault['id']}:{name}".encode()).decode()
        except Exception:
            continue  # wrong key after a reset: the person simply enters the API key again
    return out


def session_vault(session_id: str, *, db_path: str | None = None) -> tuple[bool, str | None]:
    """``(exists, vault_id)`` for a session id."""
    with db._db(db_path) as conn:
        row = conn.execute("SELECT vault_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return (row is not None, row[0] if row else None)


def may_access_session(session_id: str, *, db_path: str | None = None) -> bool:
    """True when the current vault owns ``session_id`` (or it does not exist yet)."""
    ctx = current()
    if ctx is None or not session_id:
        return True
    exists, vid = session_vault(session_id, db_path=db_path)
    if not exists:
        return True
    if ctx.get("owner"):
        return vid in (None, ctx["id"])
    return vid == ctx["id"]


def public_info(ctx: dict | None) -> dict[str, Any]:
    if not ctx:
        return {"open": False}
    return {"open": True, "id": ctx["id"], "name": ctx["name"], "owner": bool(ctx.get("owner")),
            "keys": {n: bool((ctx.get("keys") or {}).get(n)) for n in SECRET_NAMES}}
