"""Numbered segments of the player's message, so Logic points at text instead of copying it.

Logic used to copy the player's words verbatim into ``events[].text`` and every ``evidence_quote``.
That cost output tokens, failed whenever a model with weak Vietnamese changed a diacritic, and
forced the model to *write* NSFW text back out (which is where safety-tuned models refuse).
Now the engine numbers the message (s1, s2, …), Logic answers with ids, and the engine expands
the ids back into exact substrings before validation, so everything downstream is unchanged.
"""

from __future__ import annotations

import re
from typing import Any

# Block boundaries: *narration* and "dialogue" blocks, then sentence ends inside long blocks.
_BLOCK_RE = re.compile(r'\*[^*]+\*|"[^"]*"|“[^”]*”|[^*"“]+')
_SENT_RE = re.compile(r"[^.!?…\n]+[.!?…]*\s*|\n+")
MAX_SEGMENT_CHARS = 220


def split(text: str) -> list[dict]:
    """Partition ``text`` into ``[{"id", "start", "end", "text"}]``; text == text[start:end]."""
    text = str(text or "")
    pieces: list[tuple[int, int]] = []
    for block in _BLOCK_RE.finditer(text):
        b0, b1 = block.span()
        inner = text[b0:b1]
        if len(inner) <= MAX_SEGMENT_CHARS:
            pieces.append((b0, b1))
            continue
        for sent in _SENT_RE.finditer(inner):
            s0, s1 = sent.span()
            if s1 > s0:
                pieces.append((b0 + s0, b0 + s1))
    segs: list[dict] = []
    for start, end in pieces:
        # trim surrounding whitespace but keep offsets exact
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if end <= start:
            continue
        if segs and not text[start:end].strip(" \t\r\n,;—–-:"):
            continue
        segs.append({"id": f"s{len(segs) + 1}", "start": start, "end": end, "text": text[start:end]})
    return segs


def for_payload(segs: list[dict]) -> list[dict]:
    return [{"id": s["id"], "text": s["text"]} for s in segs]


def _ids(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [v.strip() for v in value if isinstance(v, str) and v.strip()]


def span_text(text: str, segs: list[dict], ids: Any) -> str | None:
    """Exact substring covering a contiguous run of segment ids, or None when not contiguous."""
    by_id = {s["id"]: i for i, s in enumerate(segs)}
    idx = sorted({by_id[i] for i in _ids(ids) if i in by_id})
    if not idx or idx != list(range(idx[0], idx[-1] + 1)):
        return None
    return text[segs[idx[0]]["start"]:segs[idx[-1]]["end"]]


def expand(proposal: dict, text: str, segs: list[dict]) -> dict:
    """Fill ``text`` / ``evidence_quote`` from segment ids (``segments`` / ``evidence_segments``).

    Fields that already carry text are left alone, so older prompts and tests keep working.
    """
    if not isinstance(proposal, dict) or not segs:
        return proposal
    events = proposal.get("events")
    if isinstance(events, list):
        for ev in events:
            if isinstance(ev, dict) and not str(ev.get("text") or "").strip():
                span = span_text(text, segs, ev.get("segments"))
                if span:
                    ev["text"] = span
    for key in ("location_updates", "claims", "plans", "commitments"):
        for item in proposal.get(key) or []:
            if isinstance(item, dict) and not str(item.get("evidence_quote") or "").strip():
                span = span_text(text, segs, item.get("evidence_segments"))
                if span:
                    item["evidence_quote"] = span.strip(" *\"“”")
                    if key == "plans" and not str(item.get("text") or "").strip():
                        item["text"] = item["evidence_quote"]
    return proposal
