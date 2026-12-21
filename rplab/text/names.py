"""Character names and quoted speech, shared by every stage of the engine."""

from __future__ import annotations

import re

# Spoken words in straight or curly quotes (double or single).
QUOTED_RE = re.compile(r'“[^”]*”|"[^"]*"|‘[^’]*’|\'[^\']*\'')
# A stage direction: *what someone does*.
NARRATED_RE = re.compile(r"\*[^*]+\*")
# Display blocks that are neither speech nor a message: a private thought, a sound in the scene.
_SILENT_BLOCK_RE = re.compile(r"\[(?:Nghĩ|Âm thanh)\s*:[^\]]*\]", re.I)


def strip_quotes(text: str) -> str:
    """Narration only: every quoted span replaced by a space."""
    return QUOTED_RE.sub(" ", str(text or ""))


def strip_narration(text: str) -> str:
    """Words only: every *stage direction* replaced by a space."""
    return NARRATED_RE.sub(" ", str(text or ""))


def has_words(text: str) -> bool:
    """Whether a message says or writes something, not only shows an action: a quote (one inside a
    stage direction counts), a phone line, or plain text outside the asterisks."""
    raw = _SILENT_BLOCK_RE.sub(" ", str(text or ""))
    return bool(QUOTED_RE.search(raw) or re.search(r"\w", strip_narration(raw)))


def char_aliases(pack: dict, cid: str) -> list[str]:
    """Every name a character answers to: id, full name, the last two words (the name the engine itself
    shows on chips and in the writer's task lines: Lê Thảo Vy -> Thảo Vy), given name (last word) and
    aliases. The longer ones come first, so "Nhắn cho Minh Hiển:" finds Minh Hiển, not a stray "Hiển"."""
    char = (pack.get("characters") or {}).get(cid) or {}
    meta = char.get("meta") or {}
    name = str(meta.get("name") or "").strip()
    parts = [p for p in name.split() if len(p) >= 2]
    aliases = [cid, name]
    if len(parts) > 2:
        aliases.append(" ".join(parts[-2:]))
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
