"""Shorten text where it reads naturally."""

from __future__ import annotations

import re


def clip_sentences(text: object, limit: int) -> str:
    """Shorten to whole sentences; a single long sentence ends at a word, marked with an ellipsis."""
    s = " ".join(str(text or "").split())
    if len(s) <= limit:
        return s
    head = s[:limit]
    ends = [m.end() for m in re.finditer(r"[.!?…][\"”*)]*(?=\s)", head)]
    if ends and ends[-1] >= limit // 2:
        return head[:ends[-1]]
    return head.rsplit(" ", 1)[0].rstrip(" ,;:–-") + "…"
