"""Send each OpenRouter JSON call to the endpoint that is cheapest for *our* kind of call.

OpenRouter's default routing ranks a model's endpoints by an "effective price" built from the
typical input/output mix of everyone who calls that model, plus speed and reliability. Our
calls have their own shapes. Logic thinks for ~3,000 tokens and answers ~560, so most of its
bill is output, while the memory atomizer is mostly input. Left to the default, 114 of 115
DeepSeek Logic calls on the VPS (2026-12-15/16) went to an endpoint charging $0.50 per million
output tokens. The same model, with the same fp4 weights and the same speed, was served at
$0.10 per million output elsewhere.

This module reads the model's endpoint list from OpenRouter (prices plus p50 latency and
throughput over the last 30 minutes, cached in memory). It prices one typical call of the
given purpose on each endpoint and drops endpoints slower than the median for that call.
It returns the cheapest few as ``provider.order``. Fallbacks stay on, so if those endpoints
are down or excluded by the account's privacy settings, OpenRouter still picks the next one.

The endpoint list is refreshed in a background thread, so a turn never waits on it. With no
list yet, or no speed figures, the call keeps OpenRouter's default routing.
"""

from __future__ import annotations

import json
import os
import statistics
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

ENDPOINTS_URL = "https://openrouter.ai/api/v1/models/{model}/endpoints"
TTL_S = 30 * 60          # speed figures are p50 over the last 30 minutes
RETRY_S = 5 * 60         # after a failed refresh
MIN_UPTIME = 95.0        # percent, last 30 minutes
ORDER_LIMIT = 3


@dataclass(frozen=True)
class Profile:
    """One typical call: prompt tokens, share of them served from cache, answer and thinking tokens."""

    prompt: int
    cached_share: float
    out: int
    think: int = 0


# Averages per purpose from the VPS spend ledger, 2026-12-15/16 (DeepSeek V4.1 Flash 1214).
PROFILES: dict[str, Profile] = {
    "logic": Profile(prompt=8400, cached_share=0.39, out=560, think=3050),
    "memory_atoms": Profile(prompt=2100, cached_share=0.40, out=250),
    "offscreen": Profile(prompt=3500, cached_share=0.13, out=590),
    "scene_summary": Profile(prompt=650, cached_share=0.04, out=170),
}
DEFAULT_PROFILE = Profile(prompt=3000, cached_share=0.20, out=400)

_cache: dict[str, tuple[float, list[dict] | None]] = {}
_refreshing: set[str] = set()
_lock = threading.Lock()


def enabled() -> bool:
    return (os.environ.get("RPLAB_OR_ROUTING") or "on").strip().lower() not in ("off", "0", "false", "no")


def _price(pricing: dict, key: str) -> float:
    try:
        return float(pricing.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def call_cost(endpoint: dict, profile: Profile, *, reasoning: bool) -> float:
    """USD for one typical call on this endpoint. A missing cache price means no cache discount."""
    p = endpoint.get("pricing") or {}
    prompt, completion = _price(p, "prompt"), _price(p, "completion")
    cache_read = _price(p, "input_cache_read") or prompt
    cached = profile.prompt * profile.cached_share
    out = profile.out + (profile.think if reasoning else 0)
    return (profile.prompt - cached) * prompt + cached * cache_read + out * completion + _price(p, "request")


def call_seconds(endpoint: dict, profile: Profile, *, reasoning: bool) -> float | None:
    """p50 time to first token plus p50 writing time for one typical call; None when unknown."""
    lat = (endpoint.get("latency_last_30m") or {}).get("p50")
    thr = (endpoint.get("throughput_last_30m") or {}).get("p50")
    if not isinstance(lat, (int, float)) or not isinstance(thr, (int, float)) or thr <= 0:
        return None
    return lat / 1000 + (profile.out + (profile.think if reasoning else 0)) / thr


def rank(endpoints: list[dict], profile: Profile, *, reasoning: bool, json_mode: bool,
         max_tokens: int = 0, limit: int = ORDER_LIMIT) -> list[dict]:
    """Endpoints able to serve the call, no slower than the median, cheapest first."""
    rows = []
    for e in endpoints or []:
        params = set(e.get("supported_parameters") or ())
        uptime = e.get("uptime_last_30m")
        if not e.get("tag") or (e.get("status") or 0) < 0 or e.get("service_tier") == "flex":
            continue
        if isinstance(uptime, (int, float)) and uptime < MIN_UPTIME:
            continue
        if (json_mode and "response_format" not in params) or (reasoning and "reasoning" not in params):
            continue
        if max_tokens and (e.get("max_completion_tokens") or max_tokens) < max_tokens:
            continue
        seconds = call_seconds(e, profile, reasoning=reasoning)
        if seconds is None:
            continue
        rows.append({"tag": e["tag"], "cost": call_cost(e, profile, reasoning=reasoning), "seconds": seconds})
    if len(rows) < 2:
        return []
    median = statistics.median(r["seconds"] for r in rows)
    fast = sorted((r for r in rows if r["seconds"] <= median), key=lambda r: (r["cost"], r["seconds"]))
    return fast[:limit]


def _fetch(model: str, api_key: str | None) -> list[dict]:
    url = ENDPOINTS_URL.format(model=urllib.parse.quote(model, safe="/:"))
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}  # speed figures need a key
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=15) as resp:
        return list((json.loads(resp.read()).get("data") or {}).get("endpoints") or [])


def _refresh(model: str, api_key: str | None) -> None:
    try:
        endpoints = _fetch(model, api_key)
        with _lock:
            _cache[model] = (time.time(), endpoints)
    except Exception:
        with _lock:
            old = _cache.get(model)
            # keep serving the old list, but try again in RETRY_S rather than TTL_S
            _cache[model] = (time.time() - TTL_S + RETRY_S, old[1] if old else None)
    finally:
        with _lock:
            _refreshing.discard(model)


def endpoints_for(model: str, api_key: str | None) -> list[dict] | None:
    """The cached endpoint list (possibly stale); starts a background refresh when due."""
    with _lock:
        hit = _cache.get(model)
        due = hit is None or time.time() - hit[0] > TTL_S
        if due and model not in _refreshing:
            _refreshing.add(model)
            threading.Thread(target=_refresh, args=(model, api_key), daemon=True).start()
    return hit[1] if hit else None


def provider_prefs(model: str, api_key: str | None, *, purpose: str | None, reasoning: bool,
                   json_mode: bool, max_tokens: int = 0) -> dict | None:
    """``provider`` block for an OpenRouter request, or None to keep OpenRouter's own routing."""
    if not enabled() or not model:
        return None
    endpoints = endpoints_for(model, api_key)
    if not endpoints:
        return None
    picked = rank(endpoints, PROFILES.get(purpose or "", DEFAULT_PROFILE),
                  reasoning=reasoning, json_mode=json_mode, max_tokens=max_tokens)
    if not picked:
        return None
    return {"order": [r["tag"] for r in picked], "allow_fallbacks": True}
