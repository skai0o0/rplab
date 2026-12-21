"""Relationship graph rules, deterministic shifts, and memory validation."""

import re

def bond_words(edge):
    """Relationship strength in words: a writer given "98/100" quotes it or weighs it at random."""
    if not isinstance(edge, dict):
        return "chưa có quan hệ rõ"
    level, trust, friction = int(edge.get("level", 50)), int(edge.get("trust", 50)), int(edge.get("friction", 0))
    parts = [
        "rất thân" if level >= 85 else "thân" if level >= 65 else "quen biết" if level >= 45
        else "xa cách" if level >= 25 else "không ưa"
    ]
    if trust >= 80:
        parts.append("rất tin")
    elif trust <= 35:
        parts.append("không tin lắm")
    if friction >= 60:
        parts.append("đang căng thẳng")
    elif friction >= 35:
        parts.append("có va chạm")
    return ", ".join(parts)


def relationship_evidence(pack, src_id, tgt_id):
    """Return public, explicitly attributed evidence for a directed pair."""
    if src_id == tgt_id:
        return []
    pair = {src_id, tgt_id}
    evidence = []
    for collection, text_key in (("initial_facts", "text"), ("lore", "content")):
        for item in pack.get(collection) or []:
            if not isinstance(item, dict) or item.get("status") in ("secret", "superseded"):
                continue
            if collection == "lore" and item.get("activation") not in (None, "constant"):
                continue
            entities = item.get("entities")
            known_by = item.get("known_by", ["all"])
            if not isinstance(entities, list) or not isinstance(known_by, list):
                continue
            if not pair.issubset(entities) or "all" not in known_by:
                continue
            content = str(item.get(text_key) or "").strip()
            if content:
                evidence.append({"id": str(item.get("id") or ""), "text": content, "source": collection})
    return evidence


def relationship_can_shift(pack, state, src_id, tgt_id):
    """Permit inferred affinity shifts while respecting authored and locked edges."""
    if src_id == tgt_id:
        return False
    world_edge = (((pack.get("relationships") or {}).get("edges") or {}).get(src_id) or {}).get(tgt_id)
    if isinstance(world_edge, dict) and not world_edge.get("is_fallback") and world_edge.get("source") != "llm":
        return False
    edge = (((state.get("relationships") or {}).get("edges") or {}).get(src_id) or {}).get(tgt_id)
    if not isinstance(edge, dict) or edge.get("lock"):
        return False
    return edge.get("source") not in ("world", "lore", "manual", "observed")



RELATIONSHIP_SHIFTS = {
    "unchanged": "Không thay đổi rõ rệt",
    "warmer": "Thân thiết hơn, cởi mở hoặc cảm kích rõ rệt",
    "colder": "Xa cách hơn, hụt hẫng hoặc mất thiện cảm rõ rệt",
    "tense": "Căng thẳng, khó chịu tức thời",
}


def relationship_checks(pack, state, speaker_ids, participants, *, render_prompt=None):
    """Build eligible directed-pair questions for the latest writer response."""
    chars = pack.get("characters") or {}
    sources = list(dict.fromkeys(cid for cid in speaker_ids if cid in chars and cid in participants))
    targets = list(dict.fromkeys(cid for cid in participants if cid == "user" or cid in chars))
    pairs = []
    for src in sources:
        for tgt in targets:
            if src == tgt or (len(sources) > 1 and tgt != "user"):
                continue
            if relationship_can_shift(pack, state, src, tgt):
                pairs.append((src, tgt))

    def display_name(cid):
        if cid == "user":
            return (pack.get("user") or {}).get("name") or "Người chơi"
        return ((chars.get(cid) or {}).get("meta") or {}).get("name") or cid

    checks = {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    for src, tgt in pairs:
        edge = ((edges.get(src) or {}).get(tgt) or {})
        evidence = relationship_evidence(pack, src, tgt)
        evidence_text = "\n".join(
            f"- [{item['source']}:{item['id']}] {item['text']}" for item in evidence
        ) or "Chưa có dữ kiện công khai cho cặp này."
        source_name, target_name = f"{display_name(src)} ({src})", f"{display_name(tgt)} ({tgt})"
        prompt = render_prompt(source_name, target_name) if render_prompt else f"Quan hệ giữa {source_name} và {target_name} có thay đổi rõ rệt không?"
        instructions = (
            f"{prompt}\nXét mức thân thiết theo hướng {source_name} → {target_name} trong riêng câu trả lời mới nhất. "
            "Chọn unchanged khi không có tương tác trực tiếp hoặc bằng chứng chưa rõ. "
            "Tense chỉ là căng thẳng nhất thời. Dựa trên quan hệ và dữ kiện sẵn có, không suy diễn.\n"
            f"Quan hệ hiện tại: {edge.get('tag') or 'chưa xác định'}; mức {edge.get('level', 'chưa xác định')}.\n"
            f"Dữ kiện công khai:\n{evidence_text}"
        )
        key = "rel_shift" if len(pairs) == 1 and tgt == "user" else f"rel_shift__{src}__{tgt}"
        checks[key] = (src, tgt, {"type": "choice", "criteria": RELATIONSHIP_SHIFTS, "instructions": instructions})
    return checks


def apply_relationship_shifts(state, checks, answers, confidence, *, probability=None):
    """Apply confident affinity changes to existing edges and return applied effects."""
    if not isinstance(answers, dict):
        return {}
    effects = {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    for key, (src, tgt, _) in checks.items():
        answer = answers.get(key)
        edge = (edges.get(src) or {}).get(tgt)
        if not isinstance(answer, dict) or not isinstance(edge, dict) or edge.get("lock") or edge.get("source") in ("world", "lore", "manual", "observed"):
            continue
        choice = answer.get("choice")
        if choice not in ("warmer", "colder"):
            continue
        try:
            score = float(answer.get("confidence", 0))
            level = int(edge.get("level", 50))
        except (TypeError, ValueError, OverflowError):
            continue
        probs = answer.get("probabilities")
        try:
            p = float(probs.get(choice, 0)) if isinstance(probs, dict) else 0
        except (TypeError, ValueError, OverflowError):
            p = 0
        if not (confidence <= score <= 1 or (probability is not None and probability <= p <= 1)):
            continue
        edge["level"] = max(0, min(100, level + (5 if choice == "warmer" else -5)))
        effects[key] = {"source": src, "target": tgt, "choice": choice, "level": edge["level"]}
    return effects


_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u206f]")


def _plain(value, limit):
    if not isinstance(value, str):
        return None
    value = " ".join(_CONTROL.sub(" ", value).split()).strip()
    return value if len(value) <= limit and not any(ch in value for ch in "<>") else None


def _words(value):
    return " ".join(re.findall(r"\w+", value.casefold()))


def _contains_evidence(value, passage):
    normalized = _words(value) if isinstance(value, str) and len(value) <= 240 else ""
    return len(normalized.split()) >= 3 and f" {normalized} " in f" {_words(passage)} "


def apply_character_updates(state, candidates, obj, passage):
    """Accept only supported IDs, field types and evidence quoted from this response."""
    rows = obj.get("updates") if isinstance(obj, dict) else None
    if not isinstance(rows, list):
        return {}
    applied, seen = {}, set()
    for row in rows:
        cid = row.get("id") if isinstance(row, dict) else None
        if not isinstance(cid, str) or cid in seen or cid not in candidates or cid not in state["entities"]:
            continue
        seen.add(cid)
        changed = {}
        ent = state["entities"][cid]
        outfit = row.get("outfit")
        outfits = candidates[cid].get("outfits") or {}
        if (isinstance(outfit, str) and outfit in outfits and outfit != ent.get("outfit")
                and _contains_evidence(row.get("outfit_evidence"), passage)):
            changed["outfit"] = outfit
        activity = _plain(row.get("activity"), 120)
        if activity is not None and activity != ent.get("activity") and _contains_evidence(row.get("activity_evidence"), passage):
            changed["activity"] = activity
        if changed:
            ent.update(changed)
            applied[cid] = changed
    return applied


def validated_memory(obj, passage, facts, valid_ids):
    if not isinstance(obj, dict) or not _contains_evidence(obj.get("evidence"), passage):
        return None
    text = _plain(obj.get("text"), 240)
    if not text or not _words(text) or len(text.split()) > 30:
        return None
    if any(_words(str(f.get("text") or "")) == _words(text) for f in facts):
        return None

    def valid_list(key, transform):
        source = obj.get(key)
        if not isinstance(source, list):
            return []
        return list(dict.fromkeys(item for value in source[:20] if (item := transform(value))))

    entities = valid_list("entities", lambda v: v if isinstance(v, str) and v in valid_ids else None)
    keywords = valid_list("keywords", lambda v: _plain(v, 50))[:12]
    supersedes = set(valid_list("supersedes_ids", lambda v: _plain(v, 80)))
    return text, entities, keywords, supersedes
