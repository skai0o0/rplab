"""The scene as the speaker lives it: who is around, what she makes of each of them, what drives her now.

The writer used to get rules and a generic reasoning checklist, then had to guess what the character
sees, what she thinks of the people next to her and what is pushing her. Those guesses are where
replies go flat or illogical. The engine already knows most of it: who is present (witness rules),
each relationship in the character's own words (``edges[speaker][other]["tag"]``) and strength, what
each person just did that she saw, and the Decision round's appraisal (stance, drive, intensity).

``pov_block`` puts it in one Zone 4 block, from the speaker's side, $0. No numbers reach the writer:
strength becomes words, and the relationship tag is the character's own phrase.
"""

from __future__ import annotations

import re
from typing import Any

from rplab.domains.constants import MOODS
from rplab.domains.relationships import bond_words
from rplab.epistemic import appraisal, scenes
from rplab.epistemic import projection as epistemic
from rplab.world import baseline

MAX_PEOPLE = 6
RECENT = 8
DOING_MINUTES = 60  # the off-screen pulse runs once a story hour: older than that, it is over
_ACTION_RE = re.compile(r"\*([^*]+)\*")
_SPEECH_RE = re.compile(r"[\"“]([^\"”]+)[\"”]")


def _name(pack: dict, cid: str) -> str:
    """Short name as friends say it (last two words): Nguyễn Võ Minh Thư -> Minh Thư."""
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    full = str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid).split()
    return " ".join(full[-2:])


def _clip_words(text: str, n: int) -> str:
    words = " ".join(str(text or "").split()).split(" ")
    return " ".join(words[:n]) + ("…" if len(words) > n else "")


def _doing(content: str) -> str:
    """The first action of a message (else the start of what was said), short."""
    text = str(content or "")
    act = _ACTION_RE.findall(text)
    if act:
        first = re.split(r"(?<=[.!?…])\s", act[0].strip(), maxsplit=1)[0]
        return _clip_words(first, 22)
    said = _SPEECH_RE.findall(text)
    if said:
        return "nói: \"" + _clip_words(said[0], 14) + "\""
    return _clip_words(text.strip("() "), 18)


def _was_doing(state: dict, history: list[dict], speaker: str) -> str:
    """What she was at before this scene, as long as it is the last thing known of her: she is still at
    that place, it was within the hour, and she has not said or done anything since."""
    doing = ((state.get("offscreen") or {}).get("doing") or {}).get(speaker) or {}
    here = ((state.get("entities") or {}).get(speaker) or {}).get("location_id")
    age = scenes.clock_diff_minutes(doing.get("clock"), state.get("clock"))
    if not doing.get("text") or (doing.get("location_id") or here) != here or (age or 0) > DOING_MINUTES:
        return ""
    own = next((m for m in reversed(history or []) if m.get("speaker") == speaker), None)
    since = scenes.clock_diff_minutes(doing.get("clock"), scenes.turn_clock(own, None)) if own else None
    return "" if since is not None and since > 0 else str(doing["text"])


def pov_block(pack: dict, state: dict, history: list[dict], decision: dict, *, speaker: str, around: list[str]) -> str:
    """Zone 4 block from ``speaker``'s side. ``around`` = the people she is with (room or channel)."""
    chars = pack.get("characters") or {}
    if speaker not in chars:
        return ""
    name = _name(pack, speaker)
    edges = (((state.get("relationships") or {}).get("edges") or {}).get(speaker) or {})
    # The newest message is the trigger the writer answers right below; not repeated here.
    seen = epistemic.project_history(list(history or [])[-RECENT:-1], [speaker], perspective="witness")
    last_by: dict[str, str] = {}
    for m in seen:
        who = m.get("speaker")
        # Only other characters: the player's messages are the conversation itself, written in first person.
        if who and who not in (speaker, "user") and m.get("content"):
            last_by[who] = m["content"]

    toward = decision.get("reaction_toward")
    people = [c for c in dict.fromkeys(([toward] if toward in around else []) + list(around)) if c != speaker and (c == "user" or c in chars)]
    lines = [f"[GÓC NHÌN CỦA {name.upper()} NGAY LÚC NÀY — sự thật trong thế giới, để diễn chứ không đọc lại]"]
    if people:
        lines.append(f"- Những người {name} đang ở cùng, và {name} nghĩ gì về họ:")
        for cid in people[:MAX_PEOPLE]:
            edge = edges.get(cid) if isinstance(edges.get(cid), dict) else None
            tag = str((edge or {}).get("tag") or "").strip()
            row = f"  • {_name(pack, cid)}: {bond_words(edge)}" + (f" — \"{tag}\"" if tag else "")
            if last_by.get(cid):
                row += f". Vừa rồi: {_doing(last_by[cid])}"
            lines.append(row)

    doing = _was_doing(state, history, speaker)
    if doing:
        lines.append(f"- Trước lúc này {name} đang: {doing}")
    # Someone who was in the room all along but has not said a word yet: the writer sees two or three
    # messages and nothing of hers, and either greets like a newcomer or picks a topic out of nowhere.
    if any(m.get("content") for m in seen) and not any(m.get("speaker") == speaker for m in history):
        lines.append(
            f"- {name} có mặt từ lúc những tin trên diễn ra nhưng chưa lên tiếng: "
            f"đây là lần đầu {name} góp lời, đi ra từ việc {name} đang làm và điều vừa xảy ra trước mắt, không chào như người mới tới."
        )
    ent = (state.get("entities") or {}).get(speaker) or {}
    mood = ent.get("mood") or "normal"
    if mood != "normal":
        lines.append(f"- Trong lòng đang: {MOODS.get(mood, mood).lower()}.")
    b_note = baseline.self_note(pack, state, speaker)
    if b_note:
        lines.append(f"- {b_note}")
    ap = decision.get("_v3_appraisal")
    if isinstance(ap, dict) and ap.get("id") == speaker:
        lines.extend(appraisal.writer_lines(ap, _name(pack, ap.get("toward"))))
    if len(lines) == 1:
        return ""
    lines.append(
        f"Diễn từ chỗ đứng đó: điều {name} thấy, điều {name} muốn, điều {name} không nói ra. "
        "Quan hệ với từng người quyết định cách nhìn, cách nói, ai được để ý; không kể lại những dòng trên thành lời."
    )
    return "\n".join(lines)
