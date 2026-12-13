"""Grey ambient bubble: silent reactions of NPCs who heard the player but were not spoken to.

The player says "Tôi về nha Ngân, Ánh!" in a room of five: Ngân and Ánh answer, and the other
three hearers are folded into one grey line ("*Hiển và Bình liếc qua, mặt khinh khỉnh…*").

- ``pick_ambient_reactors`` chooses who (hearers not selected or queued to speak) and how
  (an ``AMBIENT_REACTION_POOL`` entry matching their appraisal stance and intensity);
- ``writer_instruction`` asks the writer for that line in the SAME call, tagged ``[XUNG QUANH]``;
- ``split_ambient`` cuts the tagged line off the reply; ``fallback_text`` fills it from the pool
  when the writer forgot it.
"""

from __future__ import annotations

import hashlib
import re

from rplab.domains.ambient_pool import AMBIENT_REACTION_POOL

TAG = "[XUNG QUANH]"
MAX_REACTORS = 3
# Roles that heard the line without being its addressee.
_AMBIENT_ROLES = ("bystander_witness", "intended_audience", "collective_member")
_TAG_LINE_RE = re.compile(r"^[\s*_>-]*\[\s*xung\s+quanh\s*\][\s:*_-]*", re.I | re.M)


def _stable_index(seed: str, n: int) -> int:
    return int(hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8], 16) % max(1, n)


def choose_reaction(stance: str, intensity: int, seed: str) -> str:
    """Pool key whose stances include ``stance``, closest in intensity; stable per seed."""
    matches = [k for k, v in AMBIENT_REACTION_POOL.items() if stance in v["stances"]]
    if not matches:
        matches = [k for k, v in AMBIENT_REACTION_POOL.items() if "neutral" in v["stances"]]
    best = min(abs(AMBIENT_REACTION_POOL[k]["intensity"] - intensity) for k in matches)
    closest = [k for k in matches if abs(AMBIENT_REACTION_POOL[k]["intensity"] - intensity) == best]
    return closest[_stable_index(seed, len(closest))]


def pick_ambient_reactors(
    pack: dict,
    reaction: dict,
    appraisals: dict,
    speaker: str | None,
    *,
    turn_seed: str,
    in_person: bool,
) -> list[dict]:
    """Hearers of the player's line who are neither speaking now nor queued to speak next."""
    if not in_person:
        return []
    chars = pack.get("characters") or {}
    queued = {q.get("id") for q in reaction.get("queue") or [] if isinstance(q, dict)}
    out: list[dict] = []
    for row in reaction.get("candidates_debug") or []:
        cid = row.get("id")
        if cid not in chars or cid == speaker or cid in queued:
            continue
        if row.get("status") not in ("skipped", "deferred_audience") or row.get("role") not in _AMBIENT_ROLES:
            continue
        ap = appraisals.get(cid) or {}
        stance = str(ap.get("stance") or "neutral")
        try:
            intensity = int(ap.get("intensity", 1))
        except (TypeError, ValueError):
            intensity = 1
        key = choose_reaction(stance, intensity, f"{turn_seed}:{cid}")
        out.append({
            "id": cid,
            "name": str(((chars.get(cid) or {}).get("meta") or {}).get("name") or cid),
            "stance": stance,
            "reaction": key,
            "label": AMBIENT_REACTION_POOL[key]["label"],
            "hint": AMBIENT_REACTION_POOL[key]["description"],
        })
        if len(out) >= MAX_REACTORS:
            break
    return out


def writer_instruction(reactors: list[dict]) -> list[str]:
    if not reactors:
        return []
    who = "; ".join(f"{r['name']} — {r['label'].lower()}" for r in reactors)
    return [
        f"- Những người nghe thấy nhưng không được gọi: {who}.",
        f"- Sau phần của nhân vật lượt này, xuống dòng và viết đúng MỘT dòng bắt đầu bằng {TAG}: "
        "1–2 câu dẫn truyện in nghiêng (*...*) gộp phản ứng KHÔNG LỜI của những người trên "
        "(ánh mắt, nét mặt, cử chỉ nhỏ). Không cho họ nói, không đổi diễn biến, không lặp lại phần trên.",
    ]


def split_ambient(text: str) -> tuple[str, str]:
    """Return ``(reply, ambient_line)``; the ambient line is everything from the tag on."""
    raw = str(text or "")
    m = _TAG_LINE_RE.search(raw)
    if not m:
        return raw.strip(), ""
    reply = raw[: m.start()].rstrip()
    ambient = raw[m.end():].strip()
    if ambient and not ambient.startswith("*"):
        ambient = f"*{ambient.strip('*').strip()}*"
    return reply, ambient


def fallback_text(reactors: list[dict], seed: str) -> str:
    """One pool example per reaction, names merged when several share a reaction."""
    groups: dict[str, list[str]] = {}
    for r in reactors:
        groups.setdefault(r["reaction"], []).append(r["name"])
    parts: list[str] = []
    for key, names in groups.items():
        examples = AMBIENT_REACTION_POOL[key]["examples"]
        ten = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " và " + names[-1]
        parts.append(examples[_stable_index(f"{seed}:{key}", len(examples))].replace("{ten}", ten).strip("* "))
    return f"*{' '.join(parts)}*" if parts else ""
