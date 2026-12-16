"""Character names and quoted speech, shared by every stage of the engine."""

from __future__ import annotations

import re

# Spoken words in straight or curly quotes (double or single).
QUOTED_RE = re.compile(r'“[^”]*”|"[^"]*"|‘[^’]*’|\'[^\']*\'')


def strip_quotes(text: str) -> str:
    """Narration only: every quoted span replaced by a space."""
    return QUOTED_RE.sub(" ", str(text or ""))


def char_aliases(pack: dict, cid: str) -> list[str]:
    """Every name a character answers to: id, full name, given name (last word) and aliases."""
    char = (pack.get("characters") or {}).get(cid) or {}
    meta = char.get("meta") or {}
    name = str(meta.get("name") or "").strip()
    parts = [p for p in name.split() if len(p) >= 2]
    aliases = [cid, name]
    if parts:
        aliases.append(parts[-1])
    for al in meta.get("aliases") or []:
        if isinstance(al, str) and len(al.strip()) >= 2:
            aliases.append(al.strip())
    return list(dict.fromkeys(a for a in aliases if a))


def person_aliases(pack: dict, pid: str) -> list[str]:
    """Every name someone in the scene answers to, the player ("user") included."""
    if pid != "user":
        return char_aliases(pack, pid)
    user = pack.get("user") or {}
    name = str(user.get("name") or "").strip()
    parts = [p for p in name.split() if len(p) >= 2]
    aliases = [name, *parts[-1:], *(str(a).strip() for a in user.get("aliases") or [] if isinstance(a, str))]
    return list(dict.fromkeys(a for a in aliases if len(a) >= 2))


def alias_position(pack: dict, text: str, cid: str) -> int | None:
    """Offset of the first whole-word mention of ``cid`` in ``text``, or None."""
    best: int | None = None
    for alias in char_aliases(pack, cid):
        m = re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", text, re.I)
        if m and (best is None or m.start() < best):
            best = m.start()
    return best


def find_names(pack: dict, text: str, allowed_ids: list[str] | set[str]) -> list[str]:
    """Unique character ids mentioned in ``text``, ordered by first appearance."""
    hits = [(pos, cid) for cid in allowed_ids if (pos := alias_position(pack, text, cid)) is not None]
    hits.sort(key=lambda item: item[0])
    return list(dict.fromkeys(cid for _, cid in hits))
