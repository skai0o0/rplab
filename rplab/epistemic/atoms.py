"""Memory atoms: the smallest structured unit of long-term memory.

After a turn is committed, a background Logic-LLM pass breaks each *witness unit*
(one delivered event: a public line, a whisper, a DM bubble...) into atoms:
who did what to whom, kind, emotional valence, importance and an evidence quote.
The engine validates every field against ``MEMORY_ATOM_POOL`` (the quantitative
bank), never trusts witnesses from the model (they are copied from the unit), and
decays atoms in game time so retrieval favours what still matters.

This module is pure: no I/O. Storage lives in ``rplab.storage.db`` and the job
runner in ``rplab.pipeline.memory_atoms``.
"""

from __future__ import annotations

import copy
import hashlib
import re
import unicodedata
from typing import Any

from rplab.epistemic import scenes

# kind -> label, importance [min, max], valence [min, max], half-life in game hours
MEMORY_ATOM_POOL: dict[str, dict[str, Any]] = {
    "promise":        {"label": "Lời hứa, hẹn ước, cam kết",                          "importance": (3, 5), "valence": (-1, 2),  "half_life_h": 24 * 14},
    "secret":         {"label": "Bí mật hoặc tâm sự riêng được tiết lộ",               "importance": (3, 5), "valence": (-2, 2),  "half_life_h": 24 * 60},
    "conflict":       {"label": "Cãi vã, va chạm, chỉ trích, bất đồng",                "importance": (2, 5), "valence": (-3, -1), "half_life_h": 24 * 7},
    "insult":         {"label": "Xúc phạm, chế giễu, làm bẽ mặt",                      "importance": (2, 5), "valence": (-3, -1), "half_life_h": 24 * 10},
    "betrayal":       {"label": "Phản bội, nói dối bị lộ, thất hứa",                   "importance": (4, 5), "valence": (-3, -2), "half_life_h": 24 * 60},
    "kindness":       {"label": "Giúp đỡ, quan tâm, bênh vực",                         "importance": (2, 4), "valence": (1, 3),   "half_life_h": 24 * 10},
    "gift":           {"label": "Tặng quà, mời/đãi, chia sẻ đồ",                       "importance": (2, 4), "valence": (1, 3),   "half_life_h": 24 * 14},
    "affection":      {"label": "Bày tỏ tình cảm, thân mật, tán tỉnh",                 "importance": (2, 5), "valence": (1, 3),   "half_life_h": 24 * 21},
    "apology":        {"label": "Xin lỗi, làm lành",                                   "importance": (2, 4), "valence": (0, 2),   "half_life_h": 24 * 7},
    "embarrassment":  {"label": "Tình huống xấu hổ, lỡ lời, bị bắt gặp",               "importance": (1, 4), "valence": (-2, 0),  "half_life_h": 24 * 5},
    "plan":           {"label": "Kế hoạch hoặc ý định sắp làm",                        "importance": (1, 4), "valence": (-1, 1),  "half_life_h": 24 * 3},
    "personal_fact":  {"label": "Thông tin về bản thân ai đó (sở thích, hoàn cảnh, quá khứ)", "importance": (2, 4), "valence": (-1, 1), "half_life_h": 24 * 90},
    "world_fact":     {"label": "Sự thật về thế giới, địa điểm, sự kiện chung",        "importance": (1, 3), "valence": (-1, 1),  "half_life_h": 24 * 30},
    "event":          {"label": "Sự việc đáng nhớ khác",                                "importance": (1, 3), "valence": (-2, 2),  "half_life_h": 24 * 3},
}
DEFAULT_KIND = "event"
MAX_ATOMS_PER_UNIT = 3
MAX_ATOMS_PER_JOB = 10
MIN_DECAY = 0.35

ATOMIZE_SYSTEM_PROMPT = """Bạn là bộ tách ký ức cho một engine mô phỏng nhập vai.
Nhận các "unit" (mỗi unit là một lời nói/hành động đã được một nhóm người chứng kiến) và tách thành các MẨU KÝ ỨC nhỏ nhất đáng nhớ lâu dài.

Quy tắc:
- Chỉ ghi điều THỰC SỰ xảy ra trong unit. Không suy diễn, không bịa, không ghi lời chào hỏi xã giao vô nghĩa.
- Ghi nhận trung tính mọi nội dung kể cả nhạy cảm/18+; không kiểm duyệt, không bình luận, không từ chối.
- Mỗi unit tối đa 3 mẩu; unit không có gì đáng nhớ thì bỏ qua.
- "kind" phải thuộc danh sách kinds. "actor"/"target" là id trong cast (target có thể null).
- "summary": một câu tiếng Việt ngắn (≤ 25 từ) ở ngôi thứ ba, dùng tên riêng, nêu rõ ai - làm gì - với ai.
- "valence": cảm xúc của sự việc với target (-3 rất tiêu cực .. 3 rất tích cực). "importance": 1 (vặt) .. 5 (khắc cốt ghi tâm).
- "evidence": trích nguyên văn một đoạn ngắn (3-15 từ) từ text của unit làm bằng chứng.
- "tags": 1-4 từ khóa tiếng Việt để tìm lại.

Chỉ trả về JSON: {"atoms": [{"unit": <số>, "kind": "...", "actor": "...", "target": "..."|null, "summary": "...", "valence": 0, "importance": 1, "evidence": "...", "tags": ["..."]}]}"""


def source_hash(msg: dict) -> str:
    """Stable fingerprint of a history message; atoms die when their source is edited or regenerated."""
    raw = f"{msg.get('speaker') or ''}\x1f{msg.get('content') or ''}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def message_units(msg: dict, *, fallback_clock: dict | None = None) -> list[dict]:
    """Split one history message into witness units (one per delivered, non-inner-thought event)."""
    if not isinstance(msg, dict) or msg.get("in_context") is False:
        return []
    speaker = msg.get("speaker")
    units: list[dict] = []
    events = msg.get("events")
    if isinstance(events, list) and events:
        for idx, ev in enumerate(events):
            if not isinstance(ev, dict) or ev.get("delivery_state") == "inner_thought":
                continue
            text = str(ev.get("text") or "").strip()
            wits = [w for w in (ev.get("witnesses") or []) if isinstance(w, str)]
            if text and wits:
                units.append({
                    "event_idx": idx,
                    "speaker": ev.get("actor_id") or speaker,
                    "text": text,
                    "witnesses": list(dict.fromkeys(wits)),
                    "delivery_state": ev.get("delivery_state"),
                    "clock": copy.deepcopy(ev.get("clock") or msg.get("clock") or fallback_clock or {}),
                    "location_id": ev.get("location_id") or msg.get("location_id"),
                })
    else:
        text = str(msg.get("content") or "").strip()
        wits = [w for w in (msg.get("witnesses") or []) if isinstance(w, str)]
        if text and wits:
            units.append({
                "event_idx": 0,
                "speaker": speaker,
                "text": text,
                "witnesses": list(dict.fromkeys(wits)),
                "delivery_state": msg.get("delivery_state"),
                "clock": copy.deepcopy(msg.get("clock") or fallback_clock or {}),
                "location_id": msg.get("location_id"),
            })
    for u in units:
        u["turn_id"] = msg.get("turn_id")
        u["source_hash"] = source_hash(msg)
    return units


def _cast_names(pack: dict) -> dict[str, str]:
    user = pack.get("user")
    names = {"user": str((user.get("name") if isinstance(user, dict) else user) or "Người chơi")}
    for cid, c in (pack.get("characters") or {}).items():
        names[cid] = str(((c or {}).get("meta") or {}).get("name") or cid)
    return names


def build_atomize_payload(pack: dict, units: list[dict], context: list[dict] | None = None) -> dict:
    names = _cast_names(pack)
    return {
        "cast": names,
        "kinds": {k: v["label"] for k, v in MEMORY_ATOM_POOL.items()},
        "context_before": [
            {"speaker": names.get(m.get("speaker"), m.get("speaker") or "?"), "text": str(m.get("content") or "")[:300]}
            for m in (context or [])
        ],
        "units": [
            {
                "unit": i,
                "speaker": u["speaker"],
                "speaker_name": names.get(u["speaker"], u["speaker"] or "?"),
                "heard_by": [names.get(w, w) for w in u["witnesses"]],
                "text": u["text"][:900],
            }
            for i, u in enumerate(units)
        ],
    }


def _norm_words(text: object) -> str:
    s = unicodedata.normalize("NFC", str(text or "")).casefold()
    return " ".join(re.findall(r"\w+", s))


def _evidence_ok(evidence: str, passage: str) -> bool:
    ev = _norm_words(evidence)
    return len(ev.split()) >= 2 and f" {ev} " in f" {_norm_words(passage)} "


def _clamp_int(value: object, low: int, high: int, default: int) -> int:
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        n = default
    return max(low, min(high, n))


def validate_atoms(pack: dict, raw: object, units: list[dict]) -> list[dict]:
    """Validate model output against the pool; witnesses/clock/source always come from the unit."""
    items = raw.get("atoms") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    names = _cast_names(pack)
    per_unit: dict[int, int] = {}
    out: list[dict] = []
    for a in items:
        if not isinstance(a, dict):
            continue
        try:
            ui = int(a.get("unit"))
        except (TypeError, ValueError):
            continue
        if not (0 <= ui < len(units)) or per_unit.get(ui, 0) >= MAX_ATOMS_PER_UNIT:
            continue
        unit = units[ui]
        summary = " ".join(str(a.get("summary") or "").split())[:220]
        if len(summary) < 4:
            continue
        kind = a.get("kind") if a.get("kind") in MEMORY_ATOM_POOL else DEFAULT_KIND
        spec = MEMORY_ATOM_POOL[kind]
        actor = a.get("actor") if a.get("actor") in names else unit["speaker"]
        target = a.get("target") if a.get("target") in names and a.get("target") != actor else None
        imin, imax = spec["importance"]
        vmin, vmax = spec["valence"]
        importance = _clamp_int(a.get("importance"), imin, imax, imin)
        valence = _clamp_int(a.get("valence"), vmin, vmax, max(vmin, min(vmax, 0)))
        evidence = " ".join(str(a.get("evidence") or "").split())[:200]
        if not _evidence_ok(evidence, unit["text"]):
            # Unsupported by the source text: keep the atom but never let it weigh much.
            evidence = ""
            importance = imin
        tags = [
            " ".join(str(t).split())[:30] for t in (a.get("tags") or [])
            if isinstance(t, str) and str(t).strip()
        ][:4] if isinstance(a.get("tags"), list) else []
        per_unit[ui] = per_unit.get(ui, 0) + 1
        out.append({
            "turn_id": unit["turn_id"],
            "source_hash": unit["source_hash"],
            "event_idx": unit["event_idx"],
            "kind": kind,
            "actor": actor,
            "target": target,
            "summary": summary,
            "valence": valence,
            "importance": importance,
            "evidence": evidence,
            "tags": tags,
            "witnesses": list(unit["witnesses"]),
            "delivery_state": unit.get("delivery_state"),
            "clock": copy.deepcopy(unit.get("clock") or {}),
            "location_id": unit.get("location_id"),
        })
        if len(out) >= MAX_ATOMS_PER_JOB:
            break
    return out


def atom_weight(atom: dict, now_clock: dict | None) -> float:
    """Ranking multiplier: importance boost × game-time decay (never below MIN_DECAY)."""
    spec = MEMORY_ATOM_POOL.get(atom.get("kind"), MEMORY_ATOM_POOL[DEFAULT_KIND])
    importance = int(atom.get("importance") or 1)
    decay = 1.0
    age_min = scenes.clock_diff_minutes(atom.get("clock") or None, now_clock) if atom.get("clock") and now_clock else None
    if age_min is not None and age_min > 0:
        half_life = float(spec["half_life_h"]) * (0.5 + importance / 4)
        decay = max(MIN_DECAY, 0.5 ** ((age_min / 60) / half_life))
    return round((0.85 + 0.08 * importance) * decay, 4)


def atom_search_text(atom: dict) -> str:
    text = atom.get("summary") or ""
    if atom.get("evidence"):
        text += f' — "{atom["evidence"]}"'
    if atom.get("tags"):
        text += f" [{', '.join(atom['tags'])}]"
    return text


def is_from_future(item: dict, now_clock: dict | None) -> bool:
    """True when ``item['clock']`` is later than ``now_clock`` (both known)."""
    if not item.get("clock") or not now_clock:
        return False
    diff = scenes.clock_diff_minutes(item.get("clock"), now_clock)
    return diff is not None and diff < 0


def atoms_to_search_items(atoms: list[dict], now_clock: dict | None = None) -> list[dict]:
    items = []
    for a in atoms or []:
        if not isinstance(a, dict) or not a.get("summary") or not isinstance(a.get("witnesses"), list):
            continue
        if is_from_future(a, now_clock):
            continue  # causality: nobody remembers what has not happened yet (e.g. after a clock edit)
        items.append({
            "tier": "memory_atom",
            "cache_key": f"atom:{a.get('atom_id') or a['source_hash']}:{a.get('event_idx', 0)}:{_norm_words(a['summary'])[:40]}",
            "turn_id": a.get("turn_id"),
            "actor_id": a.get("actor"),
            "target_id": a.get("target"),
            "kind": a.get("kind"),
            "valence": a.get("valence"),
            "importance": a.get("importance"),
            "delivery_state": a.get("delivery_state"),
            "text": atom_search_text(a),
            "summary": a.get("summary"),
            "witnesses": list(a["witnesses"]),
            "clock": copy.deepcopy(a.get("clock") or {}),
            "_weight": atom_weight(a, now_clock),
        })
    return items


def filter_valid_atoms(atoms: list[dict], history: list[dict]) -> list[dict]:
    """Keep only atoms whose source message still exists unchanged in ``history``."""
    live = {
        (m.get("turn_id"), source_hash(m)) for m in history or []
        if isinstance(m, dict) and m.get("in_context") is not False
    }
    return [a for a in atoms or [] if (a.get("turn_id"), a.get("source_hash")) in live]


def kind_label(kind: str | None) -> str:
    return str((MEMORY_ATOM_POOL.get(kind or "") or {}).get("label") or "")
