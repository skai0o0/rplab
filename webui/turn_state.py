"""Relationship decisions and state updates for a completed response."""

try:
    from . import rpformat
except ImportError:
    import rpformat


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
            if rpformat.relationship_can_shift(pack, state, src, tgt):
                pairs.append((src, tgt))

    def display_name(cid):
        if cid == "user":
            return (pack.get("user") or {}).get("name") or "Người chơi"
        return ((chars.get(cid) or {}).get("meta") or {}).get("name") or cid

    checks = {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    for src, tgt in pairs:
        edge = ((edges.get(src) or {}).get(tgt) or {})
        evidence = rpformat.relationship_evidence(pack, src, tgt)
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


def apply_relationship_shifts(state, checks, answers, confidence):
    """Apply confident affinity changes to existing edges and return applied effects."""
    if not isinstance(answers, dict):
        return {}
    effects = {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    for key, (src, tgt, _) in checks.items():
        answer = answers.get(key)
        edge = (edges.get(src) or {}).get(tgt)
        if not isinstance(answer, dict) or not isinstance(edge, dict):
            continue
        choice = answer.get("choice")
        if choice not in ("warmer", "colder"):
            continue
        try:
            score = float(answer.get("confidence", 0))
            level = int(edge.get("level", 50))
        except (TypeError, ValueError, OverflowError):
            continue
        if not confidence <= score <= 1:
            continue
        edge["level"] = max(0, min(100, level + (5 if choice == "warmer" else -5)))
        effects[key] = {"source": src, "target": tgt, "choice": choice, "level": edge["level"]}
    return effects
