"""Per-NPC reaction profiles ("luồng suy nghĩ nhỏ") for the Stage 2 decision call.

The engine decomposes one turn into a small, witness-scoped profile for every NPC who
heard it: role in the exchange, directed relationship toward the actor, recalled
memories, beliefs, agenda and values. Each profile exposes a short list of *hooks*
(possible motives). The single Stage 2 Decision call then answers, per NPC:

- ``react__{cid}``     (noul)   chance the NPC reacts openly right now
- ``stance__{cid}``    (choice) dominant emotional stance toward the actor
- ``drive__{cid}``     (choice) which hook drives that reaction
- ``intensity__{cid}`` (score)  0..3 how strongly it shows

An NPC whose own beat came right before the player's turn carries *momentum*: what it
started (walking somewhere, doing what it agreed to) keeps going while the player only
watches. That NPC gets a ``momentum`` hook and is never muted to silence, so a passive
player turn moves the scene forward instead of freezing it. Words addressed to it end the
momentum: it answers them.

An NPC that goes on from its own beat (the player pressed "Tiếp diễn") is appraised toward
the last thing it heard from someone else, not toward itself.

No extra LLM request is spent: the questions ride along with the existing director
call. Without a Decision answer the engine falls back to a deterministic baseline, so
the writer always receives a concrete inner state for the chosen speaker.
"""

from __future__ import annotations

from typing import Any

from rplab.epistemic import atoms as atom_lib, memory, scenes
from rplab.epistemic import projection as epistemic
from rplab.epistemic.embeddings import HybridRetriever
from rplab.text import names

STANCE_POOL: dict[str, str] = {
    "warm": "Ấm áp, quý mến, muốn gần gũi",
    "playful": "Trêu chọc, đùa giỡn, tinh nghịch",
    "caring": "Lo lắng, quan tâm, muốn che chở",
    "neutral": "Bình thản, trung lập, xã giao",
    "curious": "Tò mò, muốn hỏi thêm",
    "flustered": "Bối rối, ngượng ngùng",
    "guarded": "Dè chừng, giữ khoảng cách, không tin hẳn",
    "irritated": "Khó chịu, bực bội",
    "hurt": "Tổn thương, tủi thân, thất vọng",
    "hostile": "Thù địch, muốn công kích hoặc hạ bệ",
}

# What a character settles about what was just asked or proposed of them, before the writer writes, so
# the engine knows it too: a director's script stops planning on someone who did not go along.
POSITION_POOL: dict[str, str] = {
    "accept": "Thuận theo: đồng ý, làm hoặc nhận điều vừa được yêu cầu, đề nghị",
    "conditional": "Ra điều kiện hoặc mặc cả trước, chờ người kia đáp rồi mới làm",
    "hesitate": "Lưỡng lự, xin hoãn, chưa trả lời dứt khoát",
    "refuse": "Từ chối hoặc phản đối",
    "own_way": "Gạt đi, làm theo ý mình hoặc lái sang chuyện khác",
    "none": "Không ai đòi hỏi hay đề nghị gì ở nhân vật lúc này",
}
POSITION_WORDS: dict[str, str] = {
    "accept": "đồng ý",
    "conditional": "ra điều kiện trước, chờ được đáp rồi mới làm",
    "hesitate": "lưỡng lự, chưa nhận lời",
    "refuse": "từ chối",
    "own_way": "gạt đi, làm theo ý mình",
}
HOLDS_BACK = ("conditional", "hesitate", "refuse", "own_way")

INTENSITY_POOL: dict[str, str] = {
    "0": "Rất nhẹ, gần như giấu kín",
    "1": "Nhẹ, thoáng lộ qua cử chỉ/giọng",
    "2": "Rõ ràng, thể hiện ra mặt",
    "3": "Mạnh, bùng lên khó kiềm",
}

ROLE_LABELS = {
    "addressed": "được nói tới trực tiếp",
    "witness": "nghe thấy",
    "observer": "chỉ thấy cử chỉ, không nghe rõ",
}

_ROLE_WEIGHT = {"addressed": 0.5, "witness": 0.2, "observer": 0.05}
_MOMENTUM_WEIGHT = 0.3
_MIN_CHOICE_CONF = 0.35
DEFAULT_MAX_NPCS = 4
DEFAULT_MEMORY_HOOKS = 2
GATE_THRESHOLD = 0.5


def _name(pack: dict, cid: str | None) -> str:
    if cid == "user":
        u = pack.get("user")
        return str((u.get("name") if isinstance(u, dict) else u) or "Người chơi")
    c = (pack.get("characters") or {}).get(cid) or {}
    return str((c.get("meta") or {}).get("name") or cid or "")


def _clip(text: object, limit: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _tail(text: object, limit: int) -> str:
    """End of a beat: where the NPC's action was heading when the turn stopped."""
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else "…" + s[-(limit - 1):].lstrip()


def pending_beat(history: list[dict], cid: str) -> str:
    """``cid``'s own beat between the previous player turn and the current trigger, if any.

    ``history[-1]`` is the triggering turn. Only a beat that directly preceded it counts:
    once the player has had a turn in between and the NPC let it pass, the momentum is gone.
    """
    for m in reversed((history or [])[:-1]):
        if not isinstance(m, dict):
            continue
        if m.get("speaker") == "user":
            return ""
        if m.get("speaker") == cid and str(m.get("content") or "").strip():
            return str(m["content"])
    return ""


def _roles_from_events(stage1: dict, chars: dict, frame: dict) -> dict[str, str]:
    roles: dict[str, str] = {}
    rank = {"observer": 0, "witness": 1, "addressed": 2}

    def _set(cid: str, role: str) -> None:
        if cid in chars and rank[role] > rank.get(roles.get(cid, ""), -1):
            roles[cid] = role

    for ev in stage1.get("events") or []:
        if not isinstance(ev, dict) or ev.get("delivery_state") == "inner_thought":
            continue
        for cid in ev.get("observers") or []:
            _set(cid, "observer")
        for cid in ev.get("witnesses") or []:
            _set(cid, "witness")
        for cid in ev.get("target_ids") or []:
            _set(cid, "addressed")
    # A sticky private frame (whisper, DM, call) makes its partner the addressee.
    if frame.get("sticky"):
        partners = [c for c in frame.get("participants") or [] if c in chars]
        if len(partners) == 1:
            _set(partners[0], "addressed")
    return roles


def _only_hearer(cid: str, msg: dict | None, stage1: dict, chars: dict) -> bool:
    """Whether ``cid`` is the one character who heard the message."""
    events = (msg or {}).get("events") or stage1.get("events") or []
    return {
        w for ev in events if isinstance(ev, dict) and ev.get("delivery_state") != "inner_thought"
        for w in ev.get("witnesses") or [] if w in chars
    } == {cid}


def _baseline_stance(edge: dict, mood: str) -> str:
    level = int(edge.get("level", 50))
    trust = int(edge.get("trust", 50))
    friction = int(edge.get("friction", 0))
    if friction >= 60:
        return "hostile" if trust < 35 else ("hurt" if level >= 65 else "irritated")
    if mood == "angry":
        return "irritated"
    if mood == "sad":
        return "hurt" if level >= 60 else "guarded"
    if mood == "anxious":
        return "guarded" if trust < 50 else "caring"
    if friction >= 35:
        return "hurt" if level >= 65 else "guarded"
    if trust < 30:
        return "guarded"
    if level >= 70:
        return "warm"
    if mood == "happy":
        return "playful" if level >= 55 else "warm"
    return "neutral"


def _relationship_hook(pack: dict, toward: str, edge: dict) -> dict:
    """``text`` is for the Decision model; ``told`` for the Writer, whose POV block already describes the bond."""
    tag = str(edge.get("tag") or "").strip()
    nums = f"thân {edge.get('level', 50)}, tin {edge.get('trust', 50)}, căng {edge.get('friction', 0)}"
    told = f"Quan hệ với {_name(pack, toward)}"
    return {"id": "rel", "kind": "relationship", "text": f"{told}: " + (f"{tag} ({nums})" if tag else nums), "told": told}


def _memory_candidate(pack: dict, idx: int, m: dict, now_clock: dict | None) -> dict:
    hhmm = scenes.format_clock_hhmm(m.get("clock"))
    age = scenes.format_relative_age(m.get("clock"), now_clock) if m.get("clock") and now_clock else ""
    when = ", ".join(x for x in (hhmm, age) if x)
    is_atom = m.get("tier") == "memory_atom"
    said = memory.with_names(pack, _clip((m.get("summary") if is_atom else "") or m.get("text"), 140))
    kind = atom_lib.kind_label(m.get("kind")).split(",")[0].lower() if is_atom else ""
    weight = [f"cảm xúc {int(m.get('valence') or 0):+d}", f"quan trọng {m.get('importance')}/5"] if is_atom else []

    def line(*meta):
        meta = "; ".join(x for x in meta if x)
        return "Ký ức" + (f" ({meta})" if meta else "") + f": {said}"

    return {
        "key": f"c{idx}",
        "text": line(kind, *weight, when),
        "told": line(kind, when),
        "turn_id": m.get("turn_id"),
        "tier": m.get("tier"),
        "kind": m.get("kind"),
        "valence": m.get("valence"),
        "score": m.get("_retrieval_score"),
    }


def _told(hook: dict) -> str:
    """A hook as the Writer reads it."""
    return hook.get("told") or hook.get("text", "")


def _finalize_profile(profile: dict, selected: list[dict]) -> None:
    """(Re)build hooks, salience and baseline from the chosen memory candidates."""
    mem_hooks = [
        {"id": f"mem{i}", "kind": "memory", "text": c["text"], "told": c.get("told"), "turn_id": c.get("turn_id"), "valence": c.get("valence")}
        for i, c in enumerate(selected)
    ]
    profile["hooks"] = [profile["_situation"], *mem_hooks, *profile["_other_hooks"]]
    rel, role, goal = profile["relationship"], profile["role"], profile["goal"]
    level, friction = rel["level"], rel["friction"]
    salience = _ROLE_WEIGHT.get(role, 0.2)
    salience += abs(level - 50) / 100 * 0.3 + friction / 100 * 0.3
    salience += 0.1 * len(mem_hooks[:2])
    if profile.get("momentum"):
        salience += _MOMENTUM_WEIGHT
    if goal == "engage":
        salience += 0.1
    elif goal in ("avoid", "observe"):
        salience -= 0.1
    salience = round(max(0.0, min(1.0, salience)), 3)
    if profile.get("momentum") and role != "addressed":
        base_drive = "momentum"
    elif mem_hooks and role != "observer":
        base_drive = "mem0"
    elif profile["_strong_rel"] and (friction >= 30 or abs(level - 50) >= 25):
        base_drive = "rel"
    else:
        base_drive = "situation"
    profile["salience"] = salience
    profile["baseline"] = {
        "stance": _baseline_stance(rel, profile["mood"]),
        "react": salience,
        "intensity": 2 if (friction >= 60 or level >= 85) else (1 if profile["_strong_rel"] or mem_hooks else 0),
        "drive": base_drive,
    }


def public_profile(profile: dict) -> dict:
    """Trace-friendly copy (drops engine-private fields)."""
    return {k: v for k, v in profile.items() if not k.startswith("_") and k != "baseline"}


def build_reaction_profiles(
    pack: dict,
    state: dict,
    history: list[dict],
    stage1: dict,
    viewers: list[str],
    *,
    toward: str | None = None,
    session_id: str = "",
    embedder: Any = None,
    query_vec: list[float] | None = None,
    max_npcs: int = DEFAULT_MAX_NPCS,
    atoms: list[dict] | None = None,
    mem_candidates: int = 2,
) -> list[dict]:
    """Build one witness-scoped reaction profile per NPC viewer, highest salience first."""
    chars = pack.get("characters") or {}
    viewers = [c for c in dict.fromkeys(viewers or []) if c in chars]
    if not viewers or max_npcs <= 0:
        return []
    frame = stage1.get("active_frame") or state.get("interaction_frame") or {}
    roles = _roles_from_events(stage1, chars, frame)
    last = history[-1] if history else None
    going_on = isinstance(last, dict) and viewers == [last.get("speaker")]
    waiting = going_on and epistemic.unanswered_line(history) is not None
    if going_on:
        last = epistemic.last_heard(history, viewers[0])
    actor = toward or (last.get("speaker") if isinstance(last, dict) else None) or "user"
    if actor not in chars and actor != "user":
        actor = "user"

    entities = state.get("entities") or {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    recent_turn_ids = {m.get("turn_id") for m in (history or [])[-6:] if isinstance(m, dict) and m.get("turn_id") is not None}
    try:
        items = [
            it for it in memory.collect_searchable_items(pack, state, history, atoms=atoms)
            if not (it.get("tier") == "world_fact" and (it.get("secret") or it.get("status") == "resolved"))
        ]
    except Exception:
        items = []
    now_clock = state.get("clock") if isinstance(state.get("clock"), dict) else None
    actor_name = _name(pack, actor).casefold()

    active_viewers = [cid for cid in viewers if cid != actor]
    viewer_heard: dict[str, str] = {}
    if isinstance(last, dict):
        for cid in active_viewers:
            proj = epistemic.project_history([last], [cid], perspective="witness")
            viewer_heard[cid] = str(proj[0].get("content") or "") if proj else ""

    pre_query_vecs: dict[str, list[float]] = {}
    if embedder is not None and session_id and items and any(viewer_heard.values()):
        authorized_union: list[tuple[str, str]] = []
        seen_keys: set[str] = set()
        viewer_set_all = set(active_viewers)
        for idx, it in enumerate(items):
            if not isinstance(it, dict):
                continue
            if recent_turn_ids and it.get("tier") in ("episodic_event", "structured_claim", "memory_atom") and it.get("turn_id") in recent_turn_ids:
                continue
            text = str(it.get("text") or it.get("content") or "").strip()
            if not text:
                continue
            witnesses = it.get("witnesses") if "witnesses" in it else it.get("known_by")
            if not isinstance(witnesses, list) or not all(isinstance(w, str) for w in witnesses):
                continue
            wset = set(witnesses)
            if "all" not in wset and not (viewer_set_all & wset):
                continue
            ck = str(it.get("cache_key") or f"item:{idx}")
            if ck in seen_keys:
                continue
            seen_keys.add(ck)
            authorized_union.append((ck, text))
        if authorized_union:
            try:
                pre_vecs = embedder.embed_cached(f"session:{session_id}", authorized_union)
            except Exception:
                pre_vecs = {}
            if pre_vecs:
                need_q: list[str] = []
                for h in viewer_heard.values():
                    if not h or h in pre_query_vecs:
                        continue
                    if query_vec is not None and isinstance(last, dict) and h == last.get("content"):
                        pre_query_vecs[h] = query_vec
                    elif h not in need_q:
                        need_q.append(h)
                if need_q:
                    try:
                        if hasattr(embedder, "embed_queries"):
                            pre_query_vecs.update(embedder.embed_queries(need_q))
                        else:
                            for q_txt in need_q:
                                qv = HybridRetriever.embed_query(q_txt, embedder)
                                if qv is not None:
                                    pre_query_vecs[q_txt] = qv
                    except Exception:
                        pass

    profiles: list[dict] = []
    for cid in viewers:
        if cid == actor:
            continue
        role = roles.get(cid, "witness")
        ent = entities.get(cid) or {}
        edge = ((edges.get(cid) or {}).get(actor) or {}) if isinstance(edges.get(cid), dict) else {}
        mood = str(ent.get("mood") or "normal")
        goal = str(ent.get("reaction_goal") or "auto")

        # What this NPC actually perceived of the triggering message (never the hidden span).
        heard = viewer_heard.get(cid, "")
        if actor == "user" and role == "witness" and names.QUOTED_RE.search(heard) and _only_hearer(cid, last, stage1, chars):
            role = "addressed"  # said out loud with no one else to hear it
        q_vec = pre_query_vecs.get(heard) or (query_vec if heard and isinstance(last, dict) and heard == last.get("content") else None)

        situation = {
            "id": "situation",
            "kind": "situation",
            "text": "Phản ứng thẳng vào điều vừa nghe/thấy" + (f": {_clip(heard, 90)}" if heard else ""),
        }
        mem_hits: list[dict] = []
        if heard and items:
            try:
                mem_hits = HybridRetriever.retrieve_memories(
                    heard, items, [cid],
                    session_id=session_id, top_k=max(DEFAULT_MEMORY_HOOKS, int(mem_candidates)),
                    embedder=embedder, query_vec=q_vec,
                    exclude_turn_ids=recent_turn_ids, min_score=0.18, min_vector_score=0.45,
                )
            except Exception:
                mem_hits = []
        candidates = [_memory_candidate(pack, i, m, now_clock) for i, m in enumerate(mem_hits)]

        level, trust, friction = int(edge.get("level", 50)), int(edge.get("trust", 50)), int(edge.get("friction", 0))
        strong_rel = abs(level - 50) >= 20 or friction >= 30 or trust <= 30 or bool(edge.get("tag"))
        other_hooks: list[dict] = []
        if strong_rel:
            other_hooks.append(_relationship_hook(pack, actor, edge))
        try:
            beliefs = memory.resolve_beliefs_for_viewer(pack, state, cid)
        except Exception:
            beliefs = []
        about_actor = [
            b for b in beliefs
            if str(b.get("subject") or "").casefold() in (actor, actor_name)
            or str(b.get("subject") or "").casefold().startswith(actor_name)
        ]
        for i, b in enumerate(about_actor[:1]):
            other_hooks.append({
                "id": f"belief{i}",
                "kind": "belief",
                "text": memory.with_names(
                    pack, f"Tin rằng {b.get('subject')} {b.get('predicate')}: {_clip(b.get('value'), 90)} ({b.get('certainty')})"
                ),
            })
        try:
            agenda = [a for a in memory.active_agenda_for_viewers(state, [cid]) if memory.plan_concerns(a, cid)]
        except Exception:
            agenda = []
        if agenda:
            other_hooks.append({"id": "agenda", "kind": "agenda", "text": f"Đang bận tâm/lịch hẹn: {_clip(memory.with_names(pack, agenda[0].get('text')), 110)}"})
        if going_on:
            beat = "" if waiting else str(history[-1].get("content") or "")
        elif actor == "user" and not (role == "addressed" and names.has_words(heard)):
            beat = pending_beat(history, cid)
        else:
            beat = ""
        if beat:
            other_hooks.insert(0, {
                "id": "momentum",
                "kind": "momentum",
                "text": f"Đang dở việc của chính mình từ lượt trước: {_tail(beat, 160)}",
            })
        if goal not in ("auto", ""):
            other_hooks.append({"id": "goal", "kind": "goal", "text": f"Mục tiêu hiện tại: {goal}"})
        core = (chars.get(cid) or {}).get("core") or {}
        if core.get("values"):
            other_hooks.append({"id": "values", "kind": "values", "text": f"Giá trị sống: {_clip(core.get('values'), 110)}"})

        profile = {
            "id": cid,
            "name": _name(pack, cid),
            "role": role,
            "toward": actor,
            "toward_name": _name(pack, actor),
            "relationship": {"level": level, "trust": trust, "friction": friction, "tag": str(edge.get("tag") or "")},
            "mood": mood,
            "goal": goal,
            "heard": _clip(heard, 200),
            "memory_candidates": candidates,
            "memory_gate": "retrieval",
            "_situation": situation,
            "_other_hooks": other_hooks,
            "_strong_rel": strong_rel,
            "momentum": bool(beat),
        }
        _finalize_profile(profile, candidates[:DEFAULT_MEMORY_HOOKS])
        profiles.append(profile)

    # Addressees are never cut by the cap; the rest compete on salience.
    profiles.sort(key=lambda p: (p["role"] != "addressed", -p["salience"], viewers.index(p["id"])))
    return profiles[:max_npcs]


def render_profiles_for_decision(profiles: list[dict]) -> str:
    """Compact text block for the Decision state (one paragraph per NPC)."""
    blocks = []
    for p in profiles:
        rel = p["relationship"]
        lines = [
            f"{p['name']} [id: {p['id']}] — {ROLE_LABELS.get(p['role'], p['role'])}; "
            f"tâm trạng: {p['mood']}; với {p['toward_name']}: thân {rel['level']}, tin {rel['trust']}, căng {rel['friction']}"
            + (f" ({rel['tag']})" if rel.get("tag") else ""),
        ]
        for h in p["hooks"]:
            lines.append(f"  · [{h['id']}] {h['text']}")
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def build_appraisal_questions(profiles: list[dict], *, answering: tuple[str, ...] | list[str] = ()) -> dict[str, dict]:
    """Per-NPC Decision questions; keys are namespaced so they merge into the director call.

    Someone spoken to, or a scripted step answering someone (``answering``), also settles a position."""
    q: dict[str, dict] = {}
    for p in profiles:
        cid, name, who = p["id"], p["name"], p["toward_name"]
        q[f"react__{cid}"] = {
            "type": "noul",
            "instructions": (
                f"Dựa vào hồ sơ nội tâm của {name}, xác suất {name} muốn phản ứng ra mặt (nói hoặc hành động) "
                f"ngay lúc này với điều {who} vừa làm/nói, hoặc tiếp tục việc mình đang làm dở. "
                f"Người chỉ nghe loáng thoáng hoặc không liên quan thì thấp."
            ),
        }
        q[f"stance__{cid}"] = {
            "type": "choice",
            "criteria": dict(STANCE_POOL),
            "instructions": (
                f"Thái độ cảm xúc chủ đạo của {name} đối với {who} ngay lúc này, xét quan hệ, ký ức và tâm trạng "
                f"trong hồ sơ. Cân nhắc cả cảm xúc che giấu bên trong."
            ),
        }
        if len(p["hooks"]) >= 2:
            q[f"drive__{cid}"] = {
                "type": "choice",
                "criteria": {h["id"]: _clip(h["text"], 160) for h in p["hooks"]},
                "instructions": f"Động lực bên trong nào chi phối phản ứng của {name} mạnh nhất lúc này?",
            }
        q[f"intensity__{cid}"] = {
            "type": "score",
            "criteria": dict(INTENSITY_POOL),
            "instructions": f"Mức độ {name} để lộ cảm xúc đó ra ngoài (0 = giấu kín, 3 = bùng lên).",
        }
        if p["role"] == "addressed" or cid in answering:
            q[f"position__{cid}"] = {
                "type": "choice",
                "criteria": dict(POSITION_POOL),
                "instructions": (
                    f"{name} chốt thế nào với điều {who} vừa yêu cầu, đề nghị hay rủ? Xét tính cách, mục tiêu riêng, "
                    f"quan hệ và ký ức trong hồ sơ: đồng ý hay không đều phải có lý do từ hồ sơ, không mặc định chiều theo {who}. "
                    f"Nếu {who} chỉ hỏi chuyện hay kể chuyện, không đòi gì ở {name}, chọn none."
                ),
            }
    return q


def resolve_appraisals(profiles: list[dict], answers: dict | None) -> dict[str, dict]:
    """Merge Decision answers over the deterministic baseline. Returns ``{cid: appraisal}``."""
    answers = answers if isinstance(answers, dict) else {}
    out: dict[str, dict] = {}
    for p in profiles:
        cid, base = p["id"], p["baseline"]
        hook_ids = {h["id"]: h for h in p["hooks"]}
        used_decision = False

        react = base["react"]
        r_ans = answers.get(f"react__{cid}") or {}
        if isinstance(r_ans.get("noul"), (int, float)):
            react = float(r_ans["noul"])
            used_decision = True

        stance, stance_conf = base["stance"], None
        s_ans = answers.get(f"stance__{cid}") or {}
        if s_ans.get("choice") in STANCE_POOL and float(s_ans.get("confidence") or 0.0) >= _MIN_CHOICE_CONF:
            stance, stance_conf = s_ans["choice"], float(s_ans.get("confidence") or 0.0)
            used_decision = True

        drive = base["drive"] if base["drive"] in hook_ids else "situation"
        d_ans = answers.get(f"drive__{cid}") or {}
        if d_ans.get("choice") in hook_ids and float(d_ans.get("confidence") or 0.0) >= _MIN_CHOICE_CONF:
            drive = d_ans["choice"]
            used_decision = True

        intensity = base["intensity"]
        i_ans = answers.get(f"intensity__{cid}") or {}
        if isinstance(i_ans.get("score"), (int, float)):
            intensity = int(round(max(0.0, min(3.0, float(i_ans["score"])))))
            used_decision = True

        # No answer, a shaky one, or nothing asked: no position, the writer decides as before.
        position, position_conf = None, None
        p_ans = answers.get(f"position__{cid}") or {}
        if p_ans.get("choice") in POSITION_WORDS and float(p_ans.get("confidence") or 0.0) >= _MIN_CHOICE_CONF:
            position, position_conf = p_ans["choice"], float(p_ans.get("confidence") or 0.0)
            used_decision = True

        out[cid] = {
            "id": cid,
            "role": p["role"],
            "momentum": bool(p.get("momentum")),
            "toward": p["toward"],
            "react": round(max(0.0, min(1.0, react)), 3),
            "stance": stance,
            "stance_label": STANCE_POOL[stance],
            "stance_confidence": stance_conf,
            "drive": drive,
            "drive_kind": hook_ids.get(drive, {}).get("kind", "situation"),
            "drive_text": _told(hook_ids.get(drive) or {}),
            "intensity": intensity,
            "intensity_label": INTENSITY_POOL[str(intensity)],
            "position": position,
            "position_label": POSITION_WORDS.get(position or ""),
            "position_confidence": position_conf,
            "source": "decision" if used_decision else "engine",
        }
    return out


def reaction_suggestions(appraisals: dict[str, dict], *, silent_below: float = 0.3) -> dict[str, str]:
    """Map appraisals to responder actions (reply / ask / silent)."""
    out: dict[str, str] = {}
    for cid, a in appraisals.items():
        # An NPC mid-action keeps acting while the player only watches: silence would freeze the scene.
        if a["react"] < silent_below and a["role"] != "addressed" and not a.get("momentum"):
            out[cid] = "silent"
        elif a["stance"] == "curious":
            out[cid] = "ask"
        else:
            out[cid] = "reply"
    return out


def blend_speaker_probs(directed_probs: dict[str, float], appraisals: dict[str, dict]) -> dict[str, float]:
    """Blend Decision-sourced react probabilities into the director's speaker probabilities."""
    decided = {cid: a["react"] for cid, a in appraisals.items() if str(a.get("source") or "").startswith("decision")}
    if not decided:
        return dict(directed_probs or {})
    if not directed_probs:
        return decided
    out = dict(directed_probs)
    for cid, react in decided.items():
        out[cid] = round(0.5 * float(out.get(cid, 0.0)) + 0.5 * react, 4)
    return out


def position_line(appraisal: dict | None, speaker_name: str, toward_name: str) -> str:
    """The settled position, for the very end of the Writer prompt, right after the message it answers.

    A small model follows the end of its prompt. On the self-hosted Gemma 26B a refusal written among the
    stance lines was followed 0 times in 3 (she agreed); written here, 2 times in 3, the third put it off.
    """
    if not isinstance(appraisal, dict) or not appraisal.get("position_label"):
        return ""
    return (
        f"{speaker_name} đã chốt với điều {toward_name} vừa nói (ẩn, không nói ra là đã chốt): "
        f"{appraisal['position_label']}. Lời và hành động lượt này đi đúng như vậy."
    )


def writer_lines(appraisal: dict | None, toward_name: str) -> list[str]:
    """Lines for the speaker's [TÂM LÝ & QUAN HỆ] block; hidden direction, never quoted aloud."""
    if not isinstance(appraisal, dict):
        return []
    lines = [
        f"- Nội tâm lượt này (ẩn, chỉ để diễn): thái độ với {toward_name} — {appraisal['stance_label'].lower()}; "
        f"mức thể hiện: {appraisal['intensity_label'].lower()}."
    ]
    if appraisal.get("drive_kind") != "situation" and appraisal.get("drive_text"):
        lines.append(f"- Điều đang chi phối phản ứng: {appraisal['drive_text']}")
    if appraisal.get("momentum"):
        lines.append(
            "- Nhân vật đang dở hành động từ lượt trước: nếu người chơi không cắt ngang thì viết tiếp diễn biến "
            "của chính hành động đó (lời thoại là tuỳ chọn), không đứng yên chờ và không lặp lại đoạn đã viết."
        )
    return lines


# ----------------------------------------------------------------------------- R1 · memory gate
def needs_memory_gate(profiles: list[dict], keep: int = DEFAULT_MEMORY_HOOKS) -> bool:
    """R1 is only worth a request when retrieval found more candidates than we can keep."""
    return any(len(p.get("memory_candidates") or []) > keep for p in profiles)


def build_memory_gate_request(profiles: list[dict], keep: int = DEFAULT_MEMORY_HOOKS) -> tuple[dict, dict]:
    """Decision state + one ``noul`` question per (NPC, memory candidate)."""
    state_lines, questions = [], {}
    for p in profiles:
        cands = p.get("memory_candidates") or []
        if len(cands) <= keep:
            continue
        state_lines.append(
            f"{p['name']} [id: {p['id']}] vừa {ROLE_LABELS.get(p['role'], 'nghe')} từ {p['toward_name']}: "
            f"\"{_clip(p.get('heard'), 160)}\""
        )
        for c in cands:
            questions[f"gate__{p['id']}__{c['key']}"] = {
                "type": "noul",
                "instructions": (
                    f"Ngay lúc này {p['name']} có nhớ tới, hoặc bị chi phối bởi ký ức sau không? {c['text']} "
                    f"Chỉ cao khi ký ức thật sự liên quan đến điều vừa nghe/thấy hoặc đến {p['toward_name']}."
                ),
            }
    return {"canh_hien_tai": "\n".join(state_lines)}, questions


def apply_memory_gate(
    profiles: list[dict],
    answers: dict | None,
    *,
    keep: int = DEFAULT_MEMORY_HOOKS,
    threshold: float = GATE_THRESHOLD,
) -> None:
    """Keep the candidates the Decision model judged relevant (may keep none); untouched without answers."""
    answers = answers if isinstance(answers, dict) else {}
    for p in profiles:
        cands = p.get("memory_candidates") or []
        scored = []
        for c in cands:
            ans = answers.get(f"gate__{p['id']}__{c['key']}") or {}
            if isinstance(ans.get("noul"), (int, float)):
                c["gate"] = round(float(ans["noul"]), 3)
                scored.append(c)
        if not scored or len(scored) < len(cands):
            continue  # partial/missing answers: keep the retrieval order
        chosen = sorted((c for c in scored if c["gate"] >= threshold), key=lambda c: -c["gate"])[:keep]
        p["memory_gate"] = "decision"
        _finalize_profile(p, chosen)


# ----------------------------------------------------------------------------- R3 · escalation
_NEGATIVE = {"hostile", "irritated", "hurt", "guarded"}
_POSITIVE = {"warm", "playful", "caring", "flustered"}
ESCALATE_CONF = 0.5
MAX_ESCALATIONS = 2


def find_uncertain(profiles: list[dict], appraisals: dict[str, dict], *, conf_threshold: float = ESCALATE_CONF) -> list[dict]:
    """NPCs whose R2 answer is shaky or contradicts the relationship with no memory to explain it."""
    out = []
    for p in profiles:
        a = appraisals.get(p["id"])
        if not a or a.get("source") != "decision":
            continue  # never escalate when R2 gave nothing: the provider is likely failing
        rel = p["relationship"]
        neg_memory = any(h.get("kind") == "memory" and (h.get("valence") or 0) < 0 for h in p["hooks"])
        pos_memory = any(h.get("kind") == "memory" and (h.get("valence") or 0) > 0 for h in p["hooks"])
        reason = None
        if a["stance"] in _NEGATIVE and rel["level"] >= 70 and rel["friction"] < 30 and not neg_memory and p["mood"] != "angry":
            reason = "stance_contradicts_bond"
        elif a["stance"] in _POSITIVE and rel["friction"] >= 60 and not pos_memory:
            reason = "stance_contradicts_grudge"
        elif a.get("stance_confidence") is None or a["stance_confidence"] < conf_threshold:
            reason = "low_confidence"
        if reason:
            out.append({"id": p["id"], "reason": reason, "salience": p["salience"]})
    out.sort(key=lambda x: (x["reason"] == "low_confidence", -x["salience"]))
    return out[:MAX_ESCALATIONS]


_REASON_NOTES = {
    "stance_contradicts_bond": "Lượt trước chọn thái độ tiêu cực dù quan hệ rất thân và không có ký ức xấu nào giải thích.",
    "stance_contradicts_grudge": "Lượt trước chọn thái độ tích cực dù đang có căng thẳng lớn và không có ký ức tốt nào giải thích.",
    "low_confidence": "Lượt trước không chắc chắn về thái độ của nhân vật này.",
}


def build_escalation_request(profiles: list[dict], appraisals: dict[str, dict], uncertain: list[dict]) -> tuple[dict, dict]:
    by_id = {p["id"]: p for p in profiles}
    targets = [by_id[u["id"]] for u in uncertain if u["id"] in by_id]
    notes = []
    for u in uncertain:
        a = appraisals[u["id"]]
        conf = a.get("stance_confidence")
        notes.append(
            f"{by_id[u['id']]['name']}: {_REASON_NOTES[u['reason']]} "
            f"(đã chọn: {a['stance']}" + (f", độ tin {conf:.2f}" if isinstance(conf, (int, float)) else "") + ")"
        )
    state = {"ho_so_noi_tam": render_profiles_for_decision(targets), "can_xem_lai": "\n".join(notes)}
    questions: dict[str, dict] = {}
    for p in targets:
        cid, name, who = p["id"], p["name"], p["toward_name"]
        questions[f"stance__{cid}"] = {
            "type": "choice",
            "criteria": dict(STANCE_POOL),
            "instructions": (
                f"Xem lại kỹ hồ sơ: thái độ thật của {name} đối với {who} lúc này là gì? "
                f"Giữ lựa chọn cũ nếu hồ sơ có lý do rõ ràng, nếu không hãy chọn thái độ khớp với quan hệ và ký ức."
            ),
        }
        if len(p["hooks"]) >= 2:
            questions[f"drive__{cid}"] = {
                "type": "choice",
                "criteria": {h["id"]: _clip(h["text"], 160) for h in p["hooks"]},
                "instructions": f"Động lực bên trong nào chi phối phản ứng của {name} mạnh nhất lúc này?",
            }
    return state, questions


def merge_escalation(
    profiles: list[dict], appraisals: dict[str, dict], uncertain: list[dict], answers: dict | None,
) -> list[str]:
    """Adopt R3 answers that are more confident than R2's. Returns ids that changed."""
    answers = answers if isinstance(answers, dict) else {}
    by_id = {p["id"]: p for p in profiles}
    changed = []
    for u in uncertain:
        cid, a, p = u["id"], appraisals.get(u["id"]), by_id.get(u["id"])
        if not a or not p:
            continue
        a["escalated"] = u["reason"]
        s_ans = answers.get(f"stance__{cid}") or {}
        new_conf = float(s_ans.get("confidence") or 0.0)
        old_conf = a.get("stance_confidence") or 0.0
        if s_ans.get("choice") in STANCE_POOL and new_conf >= _MIN_CHOICE_CONF and (
            new_conf > old_conf or u["reason"] != "low_confidence"
        ):
            if s_ans["choice"] != a["stance"]:
                changed.append(cid)
            a.update(stance=s_ans["choice"], stance_label=STANCE_POOL[s_ans["choice"]], stance_confidence=new_conf)
            a["source"] = "decision_r3"
        hook_ids = {h["id"]: h for h in p["hooks"]}
        d_ans = answers.get(f"drive__{cid}") or {}
        if d_ans.get("choice") in hook_ids and float(d_ans.get("confidence") or 0.0) >= _MIN_CHOICE_CONF:
            h = hook_ids[d_ans["choice"]]
            a.update(drive=h["id"], drive_kind=h["kind"], drive_text=_told(h))
    return changed
