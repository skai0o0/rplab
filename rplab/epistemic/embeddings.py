"""OpenRouter multilingual (VI+EN) embeddings client, SQLite 3-tier cache, and hybrid RAG."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.request
from collections import OrderedDict
from contextlib import closing
from typing import Any, Callable

from rplab.pipeline import request_budget as rb
from rplab.providers import spend
from rplab.domains.pools import (
    ACTION_DURATION_POOL,
    INTERACTION_STATE_POOL,
    RESPONDER_TRIGGER_POOL,
    catalog_hash,
    pool_documents,
)

OPENROUTER_EMBEDDINGS_URL = "https://openrouter.ai/api/v1/embeddings"
DEFAULT_EMBED_MODEL = "qwen/qwen3-embedding-8b"
RECOMMENDED_EMBED_MODELS: tuple[str, ...] = (
    "qwen/qwen3-embedding-8b",
    "baai/bge-m3",
    "openai/text-embedding-3-small",
    "google/gemini-embedding-001",
    "google/gemini-embedding-2",
    "nvidia/nemotron-3.5-embed-8b:free",
)

_WORDS_RE = re.compile(r"[^\W_]+", re.UNICODE)
_STOP_WORDS = frozenset(
    "a ai anh ay ban bay biet cho chi co da dang day di duoc em gi ha hay "
    "khong khi la lam luc minh mot nay nao nhe nhi nhu nhung oi roi sao se "
    "toi truoc va vay voi vua the and are for from have how not that this was with".split()
)


def normalize_vi_en(text: str) -> str:
    """Normalize Vietnamese accents + đ and English case for hybrid keyword matching."""
    raw = str(text or "")[:4096].casefold().replace("đ", "d")
    decomposed = unicodedata.normalize("NFKD", raw)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def tokenize_vi_en(text: str) -> set[str]:
    norm = normalize_vi_en(text)
    return {w for w in _WORDS_RE.findall(norm)[:256] if len(w) >= 2 and w not in _STOP_WORDS}


def keyword_score(query: str, document: str) -> float:
    """Compute bounded [0, 1] overlap score between query and document (VI+EN accent-insensitive)."""
    q_tokens = tokenize_vi_en(query)
    if not q_tokens:
        return 0.0
    d_tokens = tokenize_vi_en(document)
    if not d_tokens:
        return 0.0
    overlap = len(q_tokens & d_tokens)
    if overlap == 0:
        return 0.0
    return overlap / math.sqrt(len(q_tokens) * len(d_tokens))


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if not math.isfinite(norm) or norm <= 1e-12:
        return vec
    return [v / norm for v in vec]


def cosine_similarity(vec_a: list[float] | None, vec_b: list[float] | None) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(float(a) * float(b) for a, b in zip(vec_a, vec_b))
    na = math.sqrt(sum(float(a) * float(a) for a in vec_a))
    nb = math.sqrt(sum(float(b) * float(b) for b in vec_b))
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    return max(-1.0, min(1.0, dot / (na * nb)))


def _text_hash(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()[:24]


QUERY_MEMO_SIZE = 256
_QUERY_MEMO: "OrderedDict[tuple[str, str], list[float]]" = OrderedDict()
_QUERY_MEMO_LOCK = threading.Lock()


def _memo_get(model: str, text: str) -> list[float] | None:
    q = str(text or "").strip()[:8000]
    if not q:
        return None
    key = (str(model or ""), q)
    with _QUERY_MEMO_LOCK:
        hit = _QUERY_MEMO.get(key)
        if hit is not None:
            _QUERY_MEMO.move_to_end(key)
        return hit


def _memo_put(model: str, text: str, vec: list[float] | None) -> None:
    q = str(text or "").strip()[:8000]
    if not q or not vec:
        return
    key = (str(model or ""), q)
    with _QUERY_MEMO_LOCK:
        _QUERY_MEMO[key] = vec
        _QUERY_MEMO.move_to_end(key)
        while len(_QUERY_MEMO) > QUERY_MEMO_SIZE:
            _QUERY_MEMO.popitem(last=False)


def _default_post(url: str, headers: dict[str, str], body: dict[str, Any], timeout: int) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class OpenRouterEmbedder:
    """OpenRouter /api/v1/embeddings client with SQLite 3-tier vector cache."""

    def __init__(
        self,
        api_key: str = "",
        model: str = DEFAULT_EMBED_MODEL,
        *,
        db_path: str | None = None,
        timeout: int = 20,
        post_fn: Callable[[str, dict[str, str], dict[str, Any], int], dict[str, Any]] | None = None,
    ):
        self.api_key = (api_key or "").strip()
        self.model = (model or DEFAULT_EMBED_MODEL).strip() or DEFAULT_EMBED_MODEL
        self.db_path = os.path.abspath(db_path) if db_path else None
        self.timeout = int(timeout)
        self._post_fn = post_fn or _default_post
        self.total_calls: int = 0
        self.total_tokens: int = 0
        self.total_cost: float = 0.0
        self.total_ms: float = 0.0
        self.cache_hits: int = 0
        self.cache_misses: int = 0
        self.last_error: str | None = None
        self._hash_cache: dict[str, list[float]] = {}
        if self.db_path:
            self._init_cache_table()

    def usage_summary(self) -> dict[str, Any]:
        """Return cumulative embedding telemetry recorded by this embedder instance."""
        return {
            "model": self.model,
            "calls": self.total_calls,
            "tokens": self.total_tokens,
            "cost": round(self.total_cost, 7),
            "ms": round(self.total_ms, 1),
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "last_error": self.last_error,
        }

    def _connect(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_cache_table(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS embedding_cache (
                    model_id TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    item_key TEXT NOT NULL,
                    text_hash TEXT NOT NULL,
                    vector_json TEXT NOT NULL,
                    dim INTEGER NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (model_id, scope, item_key)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_embedding_scope ON embedding_cache(model_id, scope)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_embedding_model_hash ON embedding_cache(model_id, text_hash)"
            )

    def embed_texts(self, texts: list[str]) -> list[list[float]] | None:
        """Batch-embed raw texts via OpenRouter; returns None cleanly if unavailable/error."""
        cleaned = [str(t or "").strip()[:8000] for t in (texts or [])]
        if not cleaned or any(not t for t in cleaned):
            return None
        if not self.api_key and self._post_fn is _default_post:
            return None

        t0 = time.monotonic()
        try:
            res = self._post_fn(
                OPENROUTER_EMBEDDINGS_URL,
                {"Authorization": f"Bearer {self.api_key}", "X-Title": "RP Lab V3"},
                {"model": self.model, "input": cleaned},
                self.timeout,
            )
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
            return None

        data = res.get("data") if isinstance(res, dict) else None
        if not isinstance(data, list) or len(data) != len(cleaned):
            return None

        # OpenRouter returns items with 'index' and 'embedding'
        ordered = sorted(
            (row for row in data if isinstance(row, dict) and isinstance(row.get("embedding"), list)),
            key=lambda row: int(row.get("index", 0)),
        )
        if len(ordered) != len(cleaned):
            return None

        vectors: list[list[float]] = []
        for row in ordered:
            raw_vec = row["embedding"]
            if not raw_vec or not all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in raw_vec):
                return None
            vectors.append(_l2_normalize([float(v) for v in raw_vec]))

        usage = res.get("usage") if isinstance(res, dict) else {}
        elapsed_ms = (time.monotonic() - t0) * 1000
        tokens = int((usage or {}).get("total_tokens") or (usage or {}).get("prompt_tokens") or 0)
        cost = float((usage or {}).get("cost") or 0.0)
        self.total_calls += 1
        self.total_tokens += tokens
        self.total_cost += cost
        self.total_ms += elapsed_ms
        spend.record(usage, model=getattr(self, "model", None), kind="embed")
        rb.record_embedding_usage(
            tokens=tokens or None,
            cost=cost or None,
            elapsed_ms=elapsed_ms,
        )
        return vectors

    def lookup_by_text(self, text: str) -> list[float] | None:
        """Return a cached vector for ``text`` under this model from memo, instance cache, or SQLite."""
        q = str(text or "").strip()
        if not q:
            return None
        use_memo = getattr(self, "_post_fn", None) is _default_post
        if use_memo:
            hit = _memo_get(self.model, q)
            if hit is not None:
                return hit
        thash = _text_hash(q)
        if thash in self._hash_cache:
            return self._hash_cache[thash]
        if self.db_path:
            with closing(self._connect()) as conn:
                row = conn.execute(
                    "SELECT vector_json FROM embedding_cache WHERE model_id = ? AND text_hash = ? LIMIT 1",
                    (self.model, thash),
                ).fetchone()
            if row:
                try:
                    raw_vec = json.loads(row["vector_json"])
                except Exception:
                    raw_vec = None
                if isinstance(raw_vec, list) and raw_vec:
                    vec = [float(v) for v in raw_vec]
                    self._hash_cache[thash] = vec
                    if use_memo:
                        _memo_put(self.model, q, vec)
                    return vec
        return None

    def embed_queries(self, queries: list[str]) -> dict[str, list[float]]:
        """Resolve distinct query strings via memo/cache first, batch-embedding only misses."""
        out: dict[str, list[float]] = {}
        missing: list[str] = []
        for raw in queries or ():
            q = raw.strip() if isinstance(raw, str) else ""
            if not q or q in out:
                continue
            cached = self.lookup_by_text(q)
            if cached is not None:
                out[q] = cached
            else:
                missing.append(q)
        if missing:
            vecs = self.embed_texts(missing)
            if vecs:
                use_memo = getattr(self, "_post_fn", None) is _default_post
                for q, vec in zip(missing, vecs):
                    out[q] = vec
                    self._hash_cache[_text_hash(q)] = vec
                    if use_memo:
                        _memo_put(self.model, q, vec)
        return out

    def embed_cached(self, scope: str, items: list[tuple[str, str]]) -> dict[str, list[float]]:
        """Lookup (item_key, text) in SQLite/memo/hash cache, batch-embed misses, and persist."""
        if not scope or not items:
            return {}
        normalized_items: list[tuple[str, str, str]] = [
            (str(key), str(text or "").strip(), _text_hash(str(text or "").strip()))
            for key, text in items
            if key and str(text or "").strip()
        ]
        if not normalized_items:
            return {}

        use_memo = getattr(self, "_post_fn", None) is _default_post
        result: dict[str, list[float]] = {}
        raw_misses: list[tuple[str, str, str]] = []

        if self.db_path:
            keys = [k for k, _, _ in normalized_items]
            cached_rows: dict[str, tuple[str, list[float]]] = {}
            with closing(self._connect()) as conn:
                for start in range(0, len(keys), 400):
                    batch = keys[start:start + 400]
                    placeholders = ",".join("?" for _ in batch)
                    rows = conn.execute(
                        f"SELECT item_key, text_hash, vector_json FROM embedding_cache "
                        f"WHERE model_id = ? AND scope = ? AND item_key IN ({placeholders})",
                        [self.model, scope, *batch],
                    ).fetchall()
                    for row in rows:
                        try:
                            vec = json.loads(row["vector_json"])
                        except Exception:
                            vec = None
                        if isinstance(vec, list) and vec:
                            cached_rows[row["item_key"]] = (row["text_hash"], [float(v) for v in vec])
            for key, text, thash in normalized_items:
                hit = cached_rows.get(key)
                if hit and hit[0] == thash:
                    result[key] = hit[1]
                    self._hash_cache[thash] = hit[1]
                    if use_memo:
                        _memo_put(self.model, text, hit[1])
                else:
                    raw_misses.append((key, text, thash))
        else:
            raw_misses = normalized_items

        # Reuse vectors already cached by text_hash across scopes/keys or in-process query memo.
        now = time.time()
        to_store: list[tuple[str, str, str, str, str, int, float]] = []
        if raw_misses and self.db_path:
            missing_hashes = sorted({th for _, _, th in raw_misses if th not in self._hash_cache})
            if missing_hashes:
                with closing(self._connect()) as conn:
                    for start in range(0, len(missing_hashes), 400):
                        hbatch = missing_hashes[start:start + 400]
                        placeholders = ",".join("?" for _ in hbatch)
                        rows = conn.execute(
                            f"SELECT text_hash, vector_json FROM embedding_cache "
                            f"WHERE model_id = ? AND text_hash IN ({placeholders})",
                            [self.model, *hbatch],
                        ).fetchall()
                        for row in rows:
                            th = row["text_hash"]
                            if th in self._hash_cache:
                                continue
                            try:
                                vec = json.loads(row["vector_json"])
                            except Exception:
                                vec = None
                            if isinstance(vec, list) and vec:
                                self._hash_cache[th] = [float(v) for v in vec]

        misses: list[tuple[str, str, str]] = []
        for key, text, thash in raw_misses:
            reused = self._hash_cache.get(thash) or (_memo_get(self.model, text) if use_memo else None)
            if reused is not None:
                result[key] = reused
                self._hash_cache[thash] = reused
                if use_memo:
                    _memo_put(self.model, text, reused)
                if self.db_path:
                    to_store.append((self.model, scope, key, thash, json.dumps(reused), len(reused), now))
            else:
                misses.append((key, text, thash))

        self.cache_hits += len(result)
        self.cache_misses += len(misses)

        if misses:
            unique_misses: list[tuple[str, str]] = []
            seen_th: set[str] = set()
            for _, text, thash in misses:
                if thash not in seen_th:
                    seen_th.add(thash)
                    unique_misses.append((thash, text))
            vecs = self.embed_texts([t for _, t in unique_misses])
            if vecs:
                vec_by_th = {th: vec for (th, _), vec in zip(unique_misses, vecs)}
                for key, text, thash in misses:
                    vec = vec_by_th.get(thash)
                    if vec is None:
                        continue
                    result[key] = vec
                    self._hash_cache[thash] = vec
                    if use_memo:
                        _memo_put(self.model, text, vec)
                    to_store.append((self.model, scope, key, thash, json.dumps(vec), len(vec), now))
        if self.db_path and to_store:
            with closing(self._connect()) as conn, conn:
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
                    to_store,
                )
        return result

    def invalidate_scope(self, scope: str, *, key_prefix: str | None = None) -> int:
        if not self.db_path or not scope:
            return 0
        with closing(self._connect()) as conn, conn:
            if key_prefix:
                cur = conn.execute(
                    "DELETE FROM embedding_cache WHERE scope = ? AND item_key LIKE ?",
                    (scope, f"{key_prefix}%"),
                )
            else:
                cur = conn.execute("DELETE FROM embedding_cache WHERE scope = ?", (scope,))
            return cur.rowcount


class HybridRetriever:
    """Unified RAG over State Pools and strict witness-filtered Episodic/Belief Memory."""

    @staticmethod
    def score_pool(
        pool_name: str,
        query: str,
        embedder: OpenRouterEmbedder | None,
        query_vec: list[float] | None,
    ) -> list[tuple[float, str]]:
        """Score every item of a static pool against the player's message, best first.

        0.7 x cosine similarity with the item's document + 0.3 x keyword overlap (keyword only without vectors).
        """
        docs = pool_documents(pool_name)
        vectors: dict[str, list[float]] = {}
        if embedder is not None:
            vectors = embedder.embed_cached(f"pool:{pool_name}:{catalog_hash(pool_name)}", docs)
            if query_vec is None and vectors:
                query_vec = HybridRetriever.embed_query(query, embedder)
        scored: list[tuple[float, str]] = []
        for item_id, doc in docs:
            kw = keyword_score(query, doc)
            if query_vec and item_id in vectors:
                score = 0.7 * max(0.0, cosine_similarity(query_vec, vectors[item_id])) + 0.3 * kw
            else:
                score = kw
            scored.append((score, item_id))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return scored

    @staticmethod
    def embed_query(query: str, embedder: OpenRouterEmbedder | None) -> list[float] | None:
        """One embedding per (model, text) per process or cached item: a turn asks for the same query
        several times (Logic, then the writer's memory recall; every scripted step re-asks the same fallback
        query; chain steps query replies just committed with their vector), avoiding redundant 1.5-3.5s HTTP calls."""
        if embedder is None or not isinstance(query, str) or not query.strip():
            return None
        q = query.strip()
        if hasattr(embedder, "embed_queries"):
            return embedder.embed_queries([q]).get(q)
        memo = getattr(embedder, "_post_fn", None) is _default_post
        if memo:
            hit = _memo_get(str(getattr(embedder, "model", "")), q)
            if hit is not None:
                return hit
        vecs = embedder.embed_texts([q])
        if not vecs:
            return None
        if memo:
            _memo_put(str(getattr(embedder, "model", "")), q, vecs[0])
        return vecs[0]

    @staticmethod
    def retrieve_states(
        query: str,
        active_state_id: str,
        channel_type: str = "in_person",
        *,
        top_k: int = 5,
        embedder: OpenRouterEmbedder | None = None,
        query_vec: list[float] | None = None,
        pin_state_ids: list[str] | tuple[str, ...] | None = None,
    ) -> list[dict]:
        """Return active_state + default_state + pinned cue states + Top-K states from INTERACTION_STATE_POOL."""
        default_id = (
            "public_room" if channel_type == "in_person"
            else ("remote_dm" if channel_type == "dm_text" else "remote_group")
        )
        pinned: list[str] = []
        for sid in (active_state_id, default_id, *(pin_state_ids or ())):
            if sid in INTERACTION_STATE_POOL and sid not in pinned:
                pinned.append(sid)

        scored = [
            row for row in HybridRetriever.score_pool("interaction_states", query, embedder, query_vec)
            if row[1] not in pinned
        ]

        limit = max(len(pinned), int(top_k))
        selected = list(pinned)
        for _, sid in scored:
            if len(selected) >= limit:
                break
            selected.append(sid)
        return [dict(INTERACTION_STATE_POOL[sid]) for sid in selected]

    @staticmethod
    def retrieve_durations(
        query: str,
        *,
        top_k: int = 4,
        embedder: OpenRouterEmbedder | None = None,
        query_vec: list[float] | None = None,
    ) -> list[dict]:
        """Return Top-K candidate action duration groups from ACTION_DURATION_POOL."""
        scored = HybridRetriever.score_pool("action_durations", query, embedder, query_vec)
        chosen = [gid for _, gid in scored[:max(1, int(top_k))]]
        if "dialogue_turn" not in chosen:
            chosen = chosen[:-1] + ["dialogue_turn"] if len(chosen) >= top_k else chosen + ["dialogue_turn"]
        return [dict(ACTION_DURATION_POOL[gid]) for gid in chosen]

    @staticmethod
    def retrieve_responder_triggers(
        query: str,
        active_state_id: str = "public_room",
        *,
        top_k: int = 4,
        embedder: OpenRouterEmbedder | None = None,
        query_vec: list[float] | None = None,
        pin_trigger_ids: list[str] | tuple[str, ...] | None = None,
    ) -> list[dict]:
        """Return Top-K candidate responder trigger patterns from RESPONDER_TRIGGER_POOL."""
        pinned: list[str] = []
        if active_state_id in ("private_whisper", "remote_dm", "voice_call", "intimate_secluded"):
            pinned.append("sticky_private_turn")
        for tid in pin_trigger_ids or ():
            if tid in RESPONDER_TRIGGER_POOL and tid not in pinned:
                pinned.append(tid)

        scored = [
            row for row in HybridRetriever.score_pool("responder_triggers", query, embedder, query_vec)
            if row[1] not in pinned
        ]

        limit = max(len(pinned) + 1, int(top_k))
        selected = list(pinned)
        for _, tid in scored:
            if len(selected) >= limit:
                break
            selected.append(tid)
        if "direct_address_single" not in selected:
            if len(selected) >= limit:
                selected[-1] = "direct_address_single"
            else:
                selected.append("direct_address_single")
        return [dict(RESPONDER_TRIGGER_POOL[tid]) for tid in selected]

    @staticmethod
    def retrieve_memories(
        query: str,
        memory_items: list[dict],
        viewers: list[str] | tuple[str, ...],
        *,
        session_id: str = "",
        top_k: int = 5,
        embedder: OpenRouterEmbedder | None = None,
        query_vec: list[float] | None = None,
        exclude_turn_ids: set[Any] | None = None,
        min_score: float = 0.0,
        min_vector_score: float = 0.0,
    ) -> list[dict]:
        """Strict Filter-Before-Rank retrieval over episodic events, claims, or facts.

        NEVER ranks or embeds items outside `viewers`'s witness intersection.
        When `exclude_turn_ids` is set, episodic events and claims already inside the Zone 3
        sliding window are skipped to prevent echo-chamber repetition.
        """
        viewer_set = {v for v in (viewers or []) if isinstance(v, str) and v}
        if not viewer_set:
            return []

        excluded = exclude_turn_ids or set()
        # 1. STRICT FILTER BEFORE EMBEDDING OR RANKING
        authorized: list[tuple[str, dict, str]] = []
        for idx, item in enumerate(memory_items or []):
            if not isinstance(item, dict):
                continue
            if excluded and item.get("tier") in ("episodic_event", "structured_claim", "memory_atom") and item.get("turn_id") in excluded:
                continue
            text = str(item.get("text") or item.get("content") or "").strip()
            if not text:
                continue
            witnesses = item.get("witnesses") if "witnesses" in item else item.get("known_by")
            if not isinstance(witnesses, list) or not all(isinstance(w, str) for w in witnesses):
                continue
            if "all" not in witnesses and not viewer_set.issubset(set(witnesses)):
                continue
            key = str(item.get("cache_key") or f"item:{idx}")
            authorized.append((key, item, text))

        if not authorized:
            return []

        vectors: dict[str, list[float]] = {}
        if embedder is not None and session_id:
            vectors = embedder.embed_cached(
                f"session:{session_id}",
                [(key, text) for key, _, text in authorized],
            )
            if query_vec is None and vectors:
                query_vec = HybridRetriever.embed_query(query, embedder)

        ranked: list[tuple[float, int, dict]] = []
        for idx, (key, item, text) in enumerate(authorized):
            kw = keyword_score(query, text)
            cos = cosine_similarity(query_vec, vectors.get(key)) if (query_vec and key in vectors) else 0.0
            if query_vec and key in vectors:
                score = 0.72 * max(0.0, cos) + 0.28 * kw
                reason = "hybrid" if kw > 0 else "semantic"
                if min_vector_score > 0 and score < min_vector_score:
                    continue
            else:
                score = kw
                reason = "keyword" if kw > 0 else "recent"
                if min_score > 0 and score < min_score:
                    continue
            # Thresholds gate on raw relevance; importance/decay only reorders what already qualifies.
            try:
                score *= float(item.get("_weight", 1.0) or 1.0)
            except (TypeError, ValueError):
                pass
            enriched = {**item, "_retrieval_score": round(score, 4), "_retrieval_reason": reason}
            ranked.append((score, idx, enriched))

        ranked.sort(key=lambda row: (-row[0], -row[1]))
        return [row[2] for row in ranked[:max(1, int(top_k))]]
