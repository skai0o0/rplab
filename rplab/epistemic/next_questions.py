"""Logic-authored questions about the next situation, answered by Decision (V4 Phase 2 item 6).

The Logic model reasons over the player's message and proposes up to ``MAX_QUESTIONS`` questions
of a fixed kind (the quantitative bank below): who has a reason to react, what is about to happen,
which condition just changed, what hidden motive drives someone. The engine validates them (kind,
subject, option count and length), merges them into the R2 Decision call next to the per-NPC
appraisal questions, then turns the answers into a few writer lines.
"""

from __future__ import annotations

import re
from typing import Any

MAX_QUESTIONS = 3
MIN_CONFIDENCE = 0.35
MIN_REACT_PROB = 0.55

# kind -> (Decision question type, needs a character subject, description for the Logic prompt)
NEXT_QUESTION_POOL: dict[str, dict[str, Any]] = {
    "who_reacts": {"type": "noul", "needs_char": True, "label": "ai có lý do phản ứng"},
    "what_next": {"type": "choice", "needs_char": False, "label": "điều gì sắp xảy ra tiếp"},
    "condition_change": {"type": "choice", "needs_char": False, "label": "điều kiện vừa đổi kéo theo hệ quả gì"},
    "hidden_motive": {"type": "choice", "needs_char": True, "label": "động cơ ngầm của một nhân vật"},
}

PROMPT_RULE = (
    "; về next_questions: suy luận sâu từ điều kiện trong tin người chơi rồi đặt tối đa 3 câu hỏi giúp quyết định "
    "tình huống kế tiếp, mỗi câu thuộc 1 loại: who_reacts (about=<char_id> có mặt, câu hỏi xác suất người đó phản ứng ngay, "
    "không cần options), what_next (about='scene', 2-4 options là các diễn biến khả dĩ ngay sau đó), condition_change "
    "(about='scene', 2-4 options là hệ quả của điều kiện vừa thay đổi như ai vừa đến/đi, giờ giấc, đồ vật, bí mật bị lộ), "
    "hidden_motive (about=<char_id> có mặt, 2-4 options là động cơ ngầm khả dĩ); options ngắn gọn, khác nhau rõ ràng, "
    "không bịa nhân vật vắng mặt; nếu tin nhắn bình thường không có gì đáng hỏi thì để next_questions rỗng"
)
SCHEMA_FIELD = (
    ',"next_questions":[{"kind":"who_reacts|what_next|condition_change|hidden_motive",'
    '"about":"<char_id>|scene","question":"<câu hỏi ngắn>","options":["<lựa chọn>","<lựa chọn>"]}]'
)

_WS_RE = re.compile(r"\s+")


def _clean(text: Any, limit: int) -> str:
    out = _WS_RE.sub(" ", str(text or "")).strip()
    return out[:limit].rstrip()


def validate(raw: Any, witnesses: list[str] | set[str]) -> list[dict]:
    """Keep only well-formed questions about present witnesses (or the scene)."""
    if not isinstance(raw, list):
        return []
    allowed = set(witnesses or [])
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if len(out) >= MAX_QUESTIONS:
            break
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip()
        spec = NEXT_QUESTION_POOL.get(kind)
        if not spec:
            continue
        about = str(item.get("about") or "scene").strip()
        if spec["needs_char"]:
            if about not in allowed:
                continue
        else:
            about = "scene"
        question = _clean(item.get("question"), 200)
        if len(question) < 8 or question.casefold() in seen:
            continue
        options: list[str] = []
        if spec["type"] == "choice":
            for opt in item.get("options") or []:
                o = _clean(opt, 120)
                if o and o.casefold() not in {x.casefold() for x in options}:
                    options.append(o)
            options = options[:4]
            if len(options) < 2:
                continue
        seen.add(question.casefold())
        out.append({"kind": kind, "about": about, "question": question, "options": options})
    return out


def build_decision_questions(questions: list[dict], name_of) -> dict[str, dict]:
    """Namespaced Decision questions (``next__<i>``) that merge into the R2 appraisal call."""
    q: dict[str, dict] = {}
    for i, item in enumerate(questions):
        spec = NEXT_QUESTION_POOL[item["kind"]]
        subject = name_of(item["about"]) if item["about"] != "scene" else "cảnh hiện tại"
        instructions = f"[{spec['label']} · {subject}] {item['question']}"
        if spec["type"] == "noul":
            q[f"next__{i}"] = {"type": "noul", "instructions": instructions}
        else:
            q[f"next__{i}"] = {
                "type": "choice",
                "criteria": {f"o{j + 1}": opt for j, opt in enumerate(item["options"])},
                "instructions": instructions,
            }
    return q


def resolve(questions: list[dict], answers: dict | None) -> list[dict]:
    """Attach Decision answers; unanswered questions stay with ``answer=None``."""
    answers = answers if isinstance(answers, dict) else {}
    out: list[dict] = []
    for i, item in enumerate(questions):
        a = answers.get(f"next__{i}") or {}
        res = dict(item, answer=None)
        if item["kind"] == "who_reacts" and isinstance(a.get("noul"), (int, float)):
            res["answer"] = {"probability": round(float(a["noul"]), 3)}
        elif isinstance(a.get("choice"), str) and a["choice"].startswith("o"):
            try:
                idx = int(a["choice"][1:]) - 1
            except ValueError:
                idx = -1
            if 0 <= idx < len(item["options"]):
                res["answer"] = {"option": item["options"][idx], "confidence": round(float(a.get("confidence") or 0), 3)}
        out.append(res)
    return out


def writer_lines(resolved: list[dict], speaker: str, name_of) -> list[str]:
    """Lines for the speaking NPC's writer prompt. Another NPC's hidden motive never leaks in."""
    lines: list[str] = []
    for item in resolved or []:
        ans = item.get("answer") or {}
        if not ans:
            continue
        kind, about = item["kind"], item["about"]
        if kind in ("what_next", "condition_change") and ans.get("confidence", 0) >= MIN_CONFIDENCE:
            lines.append(f"- Diễn biến khả dĩ ({item['question']}): {ans['option']}.")
        elif kind == "hidden_motive" and about == speaker and ans.get("confidence", 0) >= MIN_CONFIDENCE:
            lines.append(f"- Động cơ ngầm của {name_of(speaker)} lúc này: {ans['option']} (không nói thẳng ra).")
        elif kind == "who_reacts" and about != speaker and ans.get("probability", 0) >= MIN_REACT_PROB:
            lines.append(f"- {name_of(about)} nhiều khả năng sẽ phản ứng ngay sau đó; chừa chỗ, đừng viết hộ.")
    if lines:
        lines.insert(0, "- Hướng tình huống kế tiếp (Logic đặt câu hỏi, Decision chọn):")
    return lines
