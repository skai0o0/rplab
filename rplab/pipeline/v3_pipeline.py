"""Dual-Stage V3 Pipeline: Stage 1 (User-scoped) -> Stage 2 (Witness-scoped) -> Micro-Context Writer."""

from __future__ import annotations

import contextvars
import copy
import threading
from typing import Any, Callable

from rplab.domains.constants import SCENE_VIBES, VIBE_TO_TENSION
from rplab.domains import hooks as hooks_lib, living_world, location_tracker, pools, presence, spatial, time_engine
from rplab.epistemic import appraisal, atoms as atom_lib, continuity, memory, scenes
from rplab.epistemic.embeddings import DEFAULT_EMBED_MODEL, HybridRetriever, OpenRouterEmbedder
from rplab.epistemic import projection as epistemic
from . import camera, decision_rounds, director as scene_director, memory_atoms, request_budget as rb, stage1_logic, thread
from . import pov as pov_lib
from .compiler import match_keywords, topic_keywords
from . import stage2_responder as responder
from rplab.text import names
from rplab.text import vi_lexicon as lex
from rplab.text.clip import clip_sentences
from rplab.schemas import llm_io
from rplab.epistemic import ambient, causality, next_questions
from rplab.world import commitments, laws

NARRATOR = "nguoi_dan_truyen"
SCENE_SPEAKER = "toan_canh"
AUTONOMOUS_STEP_MIN = 3


def _name(pack: dict, cid: str | None) -> str:
    if not cid:
        return "Người dẫn chuyện"
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    if cid == NARRATOR:
        return "Người dẫn chuyện"
    if cid == SCENE_SPEAKER:
        return "Toàn cảnh"
    return str((((pack.get("characters") or {}).get(cid) or {}).get("meta") or {}).get("name") or cid)


def _visible_entry(entry: dict, viewers: list[str] | tuple[str, ...]) -> bool:
    known = entry.get("known_by")
    if known is None:
        return entry.get("visibility") != "private" and entry.get("status") != "secret"
    if not isinstance(known, list):
        return False
    return "all" in known or bool(viewers and set(viewers).issubset(set(known)))


def _was_at_opening(pack: dict, viewers: list[str] | tuple[str, ...]) -> bool:
    """Whether the opening narration is the viewers' own memory: each of them stood where the story
    began, and it tells no secret they do not know (two of its keywords: one can be a common word)."""
    opening = pack.get("opening") if isinstance(pack.get("opening"), dict) else {}
    place, text = opening.get("user_start_location"), opening.get("narration")
    cast = {c.get("char_id"): c for c in pack.get("cast") or [] if isinstance(c, dict)}
    for viewer in viewers or ():
        if viewer == "user":
            continue
        if viewer not in cast or (cast[viewer].get("start_location") or place) != place:
            return False
        for cid, entry in cast.items():
            for secret in entry.get("secrets") or []:
                topic = topic_keywords(pack, secret.get("keywords"))
                told = sum(match_keywords([k], text) is not None for k in topic)
                if viewer not in (secret.get("known_by") or [cid]) and told >= max(1, min(2, len(topic))):
                    return False
    return bool(viewers)


def scoped_pack(pack: dict, viewers: list[str] | tuple[str, ...]) -> dict:
    """Return a copy of `pack` stripped of private goals, hidden lore, and an opening the viewers did not see."""
    result = copy.deepcopy(pack)
    vset = set(viewers or ())
    for entry in result.get("cast") or []:
        if isinstance(entry, dict) and (len(vset) != 1 or entry.get("char_id") not in vset):
            entry.pop("goal", None)
    result["lore"] = [entry for entry in (result.get("lore") or []) if _visible_entry(entry, list(vset))]
    opening = result.get("opening")
    if isinstance(opening, dict):
        if not _was_at_opening(pack, viewers):
            opening["narration"] = ""
    elif opening:
        result["opening"] = ""
    return result


def scoped_lorebooks(books: list[dict], viewers: list[str] | tuple[str, ...]) -> list[dict]:
    """Filter lorebook entries strictly to those authorized for all `viewers`."""
    result = copy.deepcopy(books or [])
    for book in result:
        if not isinstance(book, dict):
            continue
        book["entries"] = [
            entry for entry in (book.get("entries") or [])
            if isinstance(entry, dict)
            and ("known_by" in entry or entry.get("visibility") == "public")
            and _visible_entry(entry, viewers)
        ]
    return result


def scoped_state_for_viewers(pack: dict, state: dict, viewers: list[str] | tuple[str, ...]) -> dict:
    """Project `state` strictly to facts, claims, agenda, and logs visible to all `viewers`."""
    snapshot = copy.deepcopy(state)
    vset = {v for v in (viewers or []) if isinstance(v, str) and v}

    for cid, entity in (snapshot.get("entities") or {}).items():
        if not isinstance(entity, dict):
            continue
        if len(vset) != 1 or cid not in vset:
            entity.pop("reaction_goal", None)
        if cid != "user" and cid not in vset:
            entity.pop("activity", None)
            if entity.get("transit"):
                entity["transit"] = {"active": True}

    snapshot["story_arc"] = ""
    snapshot["recent_scenes"] = []
    snapshot["summarized_upto"] = int(snapshot.get("summarized_upto") or 0)
    snapshot["scene_capsules"] = [
        cap for cap in (snapshot.get("scene_capsules") or [])
        if isinstance(cap, dict)
        and ("all" in (cap.get("witnesses") or []) or (vset and vset.issubset(set(cap.get("witnesses") or []))))
    ]
    snapshot["arc_summaries"] = [
        arc for arc in (snapshot.get("arc_summaries") or [])
        if isinstance(arc, dict)
        and ("all" in (arc.get("witnesses") or []) or (vset and vset.issubset(set(arc.get("witnesses") or []))))
    ]

    snapshot["hard_memory"] = [
        fact for fact in (snapshot.get("hard_memory") or [])
        if isinstance(fact, dict)
        and ("all" in (fact.get("known_by") or []) or (vset and vset.issubset(set(fact.get("known_by") or []))))
    ]
    snapshot["claims"] = [
        cl for cl in (snapshot.get("claims") or [])
        if isinstance(cl, dict)
        and ("all" in (cl.get("witnesses") or []) or (vset and vset.issubset(set(cl.get("witnesses") or []))))
    ]
    snapshot["agenda"] = memory.active_agenda_for_viewers(snapshot, list(vset))
    if "commitments" in snapshot:
        snapshot["commitments"] = [c for c in commitments.items(snapshot) if vset and all(commitments.knows(c, v) for v in vset)]

    lw = snapshot.get("living_world")
    if isinstance(lw, dict):
        lw["queue"] = []
        lw["log"] = [
            ev for ev in (lw.get("log") or [])
            if isinstance(ev, dict) and vset and vset.issubset(set(ev.get("witnesses") or []))
        ][-15:]

    eff = continuity.resolve_effective_delivery(snapshot)
    user_loc = ((snapshot.get("entities") or {}).get("user") or {}).get("location_id")
    entities_map = snapshot.get("entities") or {}
    all_colocated = bool(user_loc and vset and all(
        v == "user" or (entities_map.get(v) or {}).get("location_id") == user_loc
        for v in vset
    ))
    if eff["channel_type"] != "in_person" and not all_colocated:
        snapshot["_v3_remote_projection"] = True
        snapshot["locations"] = {}
        for entity in (snapshot.get("entities") or {}).values():
            if isinstance(entity, dict):
                entity["location_id"] = None
                entity.pop("transit", None)
                entity.pop("at_door", None)
    return snapshot


def sync_in_person_channel(pack: dict, state: dict) -> dict:
    """A face-to-face channel holds the player and everyone now standing with them."""
    entities = state.get("entities") or {}
    user_loc = (entities.get("user") or {}).get("location_id")
    present = presence.co_located_npcs(pack, state, user_loc)
    ch = state.setdefault("active_channel", {"channel_type": "in_person", "participants": ["user"] + present})
    if ch.get("channel_type", "in_person") == "in_person":
        ch["participants"] = ["user"] + present
    return state


def make_embedder(key: str, options: dict | None, *, db_path: str | None = None) -> OpenRouterEmbedder | None:
    opts = options or {}
    if opts.get("rag_embedding_enabled") is False:
        return None
    embed_model = (opts.get("embed_model") or "").strip() or DEFAULT_EMBED_MODEL
    return OpenRouterEmbedder(api_key=(key or "").strip(), model=embed_model, db_path=db_path)


_BACKGROUND: list[threading.Thread] = []


def _in_background(job: Callable[[], Any]) -> None:
    """Run ``job`` on a daemon thread with this turn's context (spend ledger purpose, session)."""
    ctx = contextvars.copy_context()

    def run() -> None:
        try:
            ctx.run(job)
        except Exception:
            pass

    t = threading.Thread(target=run, daemon=True)
    _BACKGROUND[:] = [x for x in _BACKGROUND if x.is_alive()] + [t]
    t.start()


def join_background(timeout: float = 10.0) -> None:
    """Wait for background jobs (tests: before deleting the database they write to)."""
    for t in list(_BACKGROUND):
        t.join(timeout)


def _clean_witness_log_text(text: object) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    for tag in ("stage1_entity_move", "stage1_move_to", "decision_location_pool"):
        s = s.replace(f" ({tag})", "").replace(f", {tag}", "").replace(tag, "")
    return " ".join(s.split()).strip()


MEMORY_CHARS = 320  # one recalled memory in the Writer prompt, cut at a sentence end
MAX_MEMORIES = 3
NOTABLE_MINUTES = 5  # shorter than this, the passing of time is not worth a line


def build_v3_context_sections(
    pack: dict,
    state: dict,
    history: list[dict],
    decision: dict,
    *,
    session_id: str = "",
    embedder: OpenRouterEmbedder | None = None,
    query_vec: list[float] | None = None,
    exclude_turn_ids: set[Any] | None = None,
    atoms: list[dict] | None = None,
) -> dict[str, Any]:
    """Build speaker-centric V3 context sections without duplicating V2 state/tail blocks."""
    speaker = decision.get("speaker")
    chars = pack.get("characters") or {}
    viewers = [speaker] if speaker in chars else ["user"]
    frame = copy.deepcopy(
        ((decision.get("v3_meta") or {}).get("active_frame"))
        or continuity.get_active_frame(pack, state)
    )
    eff_frame = dict(frame)
    if history and history[-1].get("speaker") == "user":
        u_ds = history[-1].get("delivery_state")
        if u_ds in pools.INTERACTION_STATE_POOL and pools.INTERACTION_STATE_POOL[u_ds].get("preserves_base_frame") and u_ds != "inner_thought":
            eff_frame["state_id"] = u_ds
    eff = continuity.resolve_effective_delivery(state, eff_frame)
    eff_state_id = eff["state_id"]
    ch_type = eff["channel_type"]
    eff_medium = eff["medium"]
    eff_mode_key = eff["mode_key"]

    locations = state.get("locations") or pack.get("locations") or {}
    entities = state.get("entities") or {}
    user_ent = entities.get("user") or {}
    user_loc = user_ent.get("location_id")
    time_info = decision.get("_v3_time_info") or {}
    clock_str = time_engine.format_clock_rich(state.get("clock"))

    world_lines = [
        "[NHẬN THỨC THỜI GIAN & KHÔNG GIAN HIỆN TẠI]",
        f"- Thời điểm hiện tại: {clock_str}.",
    ]
    mins_elapsed = int(time_info.get("duration_minutes") or 0)
    elapsed_line = ""
    if mins_elapsed > 0:
        b_short = time_engine.format_clock_short(time_info.get("clock_before"))
        a_short = time_engine.format_clock_short(time_info.get("clock_after") or state.get("clock"))
        reason_t = str(time_info.get("reason") or "").strip()
        span = f"{b_short} → {a_short}" if (b_short and a_short) else ""
        detail = " · ".join(x for x in (span, reason_t) if x)
        elapsed_line = f"Thời gian vừa trôi qua ở lượt này: +{mins_elapsed} phút" + (f" ({detail})." if detail else ".")
        world_lines.append(f"- {elapsed_line}")

    toward = decision.get("reaction_toward") or "user"
    loc_id = ((entities.get(speaker) or {}).get("location_id") if speaker in chars else None) or frame.get("location_id") or user_loc
    speaker_co_located = bool(user_loc and loc_id == user_loc and not user_ent.get("transit"))
    if ch_type == "in_person":
        loc_bc = time_engine.location_breadcrumb(locations, loc_id)
        loc_node = locations.get(loc_id) or {}
        loc_desc = str(loc_node.get("desc") or "").strip()
        sub_zone = (
            (entities.get(speaker) or {}).get("sub_zone")
            if speaker in chars
            else frame.get("sub_zone", "main_area")
        ) or "main_area"
        # Someone secretly watching the speaker is not "with" her: she does not know they are there.
        unseen = presence.hidden_from(state, speaker, loc_id)
        present = [c for c in presence.co_located_npcs(pack, state, loc_id) if c not in unseen]
        at_door = presence.at_door_npcs(pack, state, loc_id)
        here_ids = (["user"] if user_loc == loc_id and not user_ent.get("transit") else []) + list(present)
        here_names = [_name(pack, c) for c in here_ids]
        present_names = ", ".join(here_names) or ("chỉ có một mình " + _name(pack, speaker) if speaker in chars else "chỉ có người chơi")
        world_lines.append(f"- Địa điểm hiện tại của {_name(pack, speaker)}: {loc_bc} (khu vực: {sub_zone}). Đang có mặt cùng chỗ: {present_names}.")
        if speaker in chars and user_loc != loc_id:
            world_lines.append(f"- Lưu ý vị trí người chơi: {_name(pack, 'user')} KHÔNG có mặt tại đây.")
        watched = next((w["watched"] for w in presence.live_watchers(state) if w["id"] == speaker and w["location_id"] == loc_id), [])
        if watched:
            world_lines.append(
                f"- {_name(pack, speaker)} đang lén nhìn {', '.join(_name(pack, c) for c in watched)} từ chỗ khuất: "
                f"thấy và nghe hết, còn họ không biết {_name(pack, speaker)} ở đây."
            )
        if at_door:
            world_lines.append(f"- Đang đứng ngoài cửa: {', '.join(_name(pack, c) for c in at_door)}.")
        if loc_desc:
            world_lines.append(f"- Mô tả không gian: {loc_desc}.")
        adj_names = []
        for edge in loc_node.get("adjacent") or []:
            tgt = edge.get("to") if isinstance(edge, dict) else edge
            if isinstance(tgt, str) and tgt in locations:
                adj_names.append(str((locations.get(tgt) or {}).get("name") or tgt))
        if adj_names:
            world_lines.append(f"- Lối/không gian kề cận: {', '.join(adj_names[:4])}.")
        local_others = [c for c in present if c != speaker]
        if eff_state_id == "public_room":
            local_recipients = here_ids or ([speaker] if speaker in chars else ["user"])
        else:
            local_recipients = [
                c for c in (frame.get("participants") or [])
                if c == "user" or c in present
            ] or here_ids
    else:
        local_others = [c for c in (frame.get("participants") or []) if c in chars and c != speaker]
        local_recipients = list(frame.get("participants") or ["user"])
        part_names = ", ".join(_name(pack, c) for c in local_recipients)
        loc_bc = time_engine.location_breadcrumb(locations, loc_id) if loc_id else ""
        if eff_mode_key == "texting":
            ch_label = "nhắn riêng 1-1" if ch_type == "dm_text" else "nhóm chat"
            world_lines.append(f"- Kênh nhắn tin qua điện thoại ({ch_label}): {part_names}.")
        else:
            call_label = (pools.INTERACTION_STATE_POOL.get(eff_state_id) or {}).get("label") or "Cuộc gọi qua điện thoại"
            world_lines.append(f"- Kênh cuộc gọi qua điện thoại ({call_label}): {part_names}.")
        if speaker_co_located and loc_id:
            present = presence.co_located_npcs(pack, state, loc_id)
            bystanders = [_name(pack, c) for c in present if c != speaker and c not in local_recipients]
            if eff_state_id == "speakerphone_call":
                world_lines.append(f"- Vị trí hiện tại: {loc_bc} (đang bật loa ngoài — mọi người tại chỗ đều nghe thấy cuộc gọi).")
            elif bystanders:
                world_lines.append(f"- Vị trí hiện tại: {loc_bc} (có {', '.join(bystanders)} ở cùng phòng nhưng KHÔNG đọc/nghe được nội dung riêng trên điện thoại trừ khi bạn chủ động cho xem/nói to).")
            else:
                world_lines.append(f"- Vị trí hiện tại: {loc_bc}.")
        else:
            world_lines.append("- Hai bên đang ở khác địa điểm; không suy diễn cử chỉ hay vị trí vật lý mặt đối mặt.")

    world_lines.append(
        "- Nhận thức thực tế: Phản ánh tự nhiên giờ giấc, không gian đang đứng và tiến độ việc đang làm."
    )
    for blk in decision.get("_law_blocks") or []:
        if not isinstance(blk, dict):
            continue
        lbl = str(blk.get("label") or blk.get("rule_id") or "luật thế giới")
        if blk.get("kind") == "channel":
            world_lines.append(f"- Rào cản theo luật thế giới: kênh liên lạc bị chặn ({lbl}).")
        elif blk.get("kind") == "location":
            t_name = str((locations.get(blk.get("target")) or {}).get("name") or blk.get("target") or "")
            world_lines.append(f"- Rào cản theo luật thế giới: lối vào {t_name} đang bị chặn ({lbl}).")

    state_spec = pools.INTERACTION_STATE_POOL.get(eff_state_id) or pools.INTERACTION_STATE_POOL["public_room"]
    witness_names = ", ".join(_name(pack, c) for c in local_recipients) or _name(pack, speaker)
    world_lines.extend([
        "",
        "[TRẠNG THÁI TƯƠNG TÁC & RANH GIỚI TIẾP NHẬN]",
        f"- Chế độ: {state_spec['label']} (`{eff_state_id}`) — người tiếp nhận: {witness_names}.",
        f"- Góc nhìn: {_name(pack, speaker)}. Chỉ dùng dữ kiện nhân vật này biết/chứng kiến.",
    ])

    # Witness-filtered Memory + Belief + Agenda RAG (never query bystander memories using hidden DM spans)
    recent_user = next((m for m in reversed(history or []) if m.get("speaker") == "user"), None)
    visible_query = epistemic.project_history([recent_user], viewers, perspective="witness") if recent_user else []
    last_user_text = visible_query[0]["content"] if visible_query else ""
    if recent_user and last_user_text != recent_user.get("content"):
        query_vec = None
    # Keep non-secret world facts searchable by semantics while gating secret/resolved facts in compiler
    if atoms is None:
        atoms = memory_atoms.load_live_atoms(session_id, history)
    all_items = [
        it for it in memory.collect_searchable_items(pack, state, history, atoms=atoms)
        if not (it["tier"] == "world_fact" and (it.get("secret") or it.get("status") == "resolved"))
    ]
    recalled = HybridRetriever.retrieve_memories(
        last_user_text or "tình huống hiện tại",
        all_items,
        viewers,
        session_id=session_id,
        top_k=MAX_MEMORIES,
        embedder=embedder,
        query_vec=query_vec,
        exclude_turn_ids=exclude_turn_ids,
        min_score=0.18,
        min_vector_score=0.45,
    )
    # What someone told her and she can still read in the conversation above is not told twice.
    beliefs = [
        b for b in (memory.resolve_beliefs_for_viewer(pack, state, viewers[0]) if len(viewers) == 1 else [])
        if b.get("turn_id") not in (exclude_turn_ids or ())
    ][:3]
    believed = {memory.claim_text(pack, b) for b in beliefs}
    agenda_items = memory.active_agenda_for_viewers(state, viewers)
    now_clock = state.get("clock") if isinstance(state.get("clock"), dict) else None
    raw_lw = [
        ev for ev in ((state.get("living_world") or {}).get("log") or [])
        if isinstance(ev, dict) and set(viewers).issubset(set(ev.get("witnesses") or []))
    ]
    lw_logs = []
    for ev in raw_lw[-6:]:
        ev_clk = ev.get("clock") if isinstance(ev.get("clock"), dict) else None
        if ev_clk and now_clock:
            diff = scenes.clock_diff_minutes(ev_clk, now_clock)
            if diff is not None and diff > 20:
                continue
        elif ev not in raw_lw[-2:]:
            continue
        lw_logs.append(ev)
    lw_logs = lw_logs[-2:]

    # The memory that drives this reaction is already told in the POV block: tell it once.
    drive = decision.get("_v3_appraisal")
    drive_text = str(drive.get("drive_text") or "") if isinstance(drive, dict) and drive.get("id") == speaker else ""
    mem_lines: list[str] = []
    for m in recalled[:MAX_MEMORIES]:
        told = " ".join(str((m.get("summary") if m.get("tier") == "memory_atom" else "") or m.get("text") or "").split())
        if told and drive_text and told[:60] in drive_text:
            continue
        tid_part = f" · Lượt #{m['turn_id']}" if m.get("turn_id") is not None else ""
        hhmm = scenes.format_clock_hhmm(m.get("clock"))
        time_part = f" · {hhmm}" if hhmm else ""
        sp_part = f" · {_name(pack, m.get('actor_id'))}" if m.get("actor_id") else ""
        medium = scenes.delivery_label(m.get("delivery_state"))
        medium_part = f" · {medium}" if medium else ""
        if m.get("tier") == "memory_atom":
            kind_part = f" · {atom_lib.kind_label(m.get('kind')).split(',')[0]}" if m.get("kind") else ""
            snippet = memory.with_names(pack, clip_sentences(told, MEMORY_CHARS))
            mem_lines.append(f"- [Ký ức{kind_part}{tid_part}{time_part}] {snippet}")
            continue
        if m.get("tier") == "structured_claim":
            if memory.claim_text(pack, told) not in believed:
                mem_lines.append(f"- [{_name(pack, m.get('actor_id'))} từng nói{tid_part}{time_part}] {memory.claim_text(pack, told)}")
            continue
        snippet = memory.with_names(pack, clip_sentences(told, MEMORY_CHARS))
        mem_lines.append(f"- [Hồi ức{tid_part}{time_part}{sp_part}{medium_part}] {snippet}")
    for b in beliefs:
        tags = [f"{_name(pack, b['source_actor'])} từng nói", scenes.format_clock_hhmm(b.get("clock"))]
        if b.get("clock"):
            tags.append(scenes.format_relative_age(b["clock"], now_clock))
        if b["certainty"] == "conflicted":
            tags.append("nghe hai lời trái nhau, chưa chắc")
        mem_lines.append(f"- [{' · '.join(t for t in tags if t)}] {memory.claim_text(pack, b)}")
    for ag in agenda_items[:2]:
        mem_lines.append(memory.plan_line(pack, ag, viewers[0], lambda c: _name(pack, c)))
    for ev in lw_logs:
        cleaned_ev = _clean_witness_log_text(ev.get("text"))
        if cleaned_ev:
            mem_lines.append(f"- [chứng kiến] {cleaned_ev}")
    # Open threads: what this character set up and has not finished (plans, promises, lies), whatever the
    # player just said. Without them a character forgets her own cover story a few turns later.
    cur_turn = max((m.get("turn_id") for m in history or [] if isinstance(m.get("turn_id"), int)), default=None)
    threads = atom_lib.open_threads(atoms or [], viewers, now_clock, current_turn=cur_turn)
    threads_block = ""
    if threads:
        viewer = viewers[0]
        threads_block = (
            f"[MẠCH TRUYỆN ĐANG MỞ — điều {_name(pack, viewer)} biết, chưa xong]\n"
            + "\n".join(atom_lib.thread_line(t, viewer, lambda c: _name(pack, c)) for t in threads)
            + "\nGiữ cho khớp với những điều trên (lời đã nói, lời đã hứa, cớ đã viện); nhắc tới khi hợp cảnh, không cần nhắc mỗi lượt."
        )
    rag_block = ""
    if mem_lines:
        rag_block = "[KÝ ỨC, NIỀM TIN & SỰ KIỆN CHỨNG KIẾN ĐÃ LỌC QUYỀN]\n" + "\n".join(mem_lines)

    director_note = str(decision.get("director_note") or "").strip()
    director_block = (
        f"[CHỈ ĐẠO ĐẠO DIỄN LƯỢT NÀY — ẩn với lịch sử, định hướng diễn xuất nhưng không nhắc lộ ra lời thoại]\n- {director_note}"
        if director_note
        else ""
    )

    cur_turn = max((m.get("turn_id") for m in history or [] if isinstance(m.get("turn_id"), int)), default=0) + 1
    commitments_block = commitments.writer_block(pack, state, speaker, current_turn=cur_turn)

    if speaker in chars:
        around = list(local_recipients if ch_type != "in_person" else ((["user"] if speaker_co_located else []) + list(local_others)))
        pov_text = pov_lib.pov_block(pack, state, history, decision, speaker=speaker, around=around)
    else:
        pov_text = ""

    return {
        "world_awareness": "\n".join(world_lines),
        "elapsed_line": elapsed_line if mins_elapsed >= NOTABLE_MINUTES else "",
        "pov_block": pov_text,
        "rag_block": rag_block,
        "threads_block": threads_block,
        "commitments_block": commitments_block,
        "director_block": director_block,
        # Silent reactions of the other hearers, written by the writer in the same call (every layout).
        "ambient_block": "\n".join(ambient.writer_instruction(decision.get("_ambient") or [])) if speaker in chars else "",
        "speaker_location_id": loc_id,
        "speaker_location_name": str((locations.get(loc_id) or {}).get("name") or loc_id or ""),
        "user_co_located": speaker_co_located,
        "effective_state_id": eff_state_id,
        "effective_channel_type": ch_type,
        "effective_medium": eff_medium,
        "effective_mode_key": eff_mode_key,
        "local_others": local_others,
        "local_recipients": local_recipients,
        "toward_id": toward,
        "toward_name": _name(pack, toward),
    }


def _resolve_reaction_toward(
    pack: dict,
    state: dict,
    history: list[dict],
    speaker: str,
    reaction: dict,
    source: str,
    effective_user_turn: bool,
) -> str:
    """Resolve who `speaker` is primarily addressing in this turn (`user` or partner `char_id`)."""
    chars = pack.get("characters") or {}
    if speaker not in chars:
        return "user"
    roles = reaction.get("participant_roles") or []
    trigger_id = reaction.get("trigger_id")
    is_dyad = trigger_id == "observed_dyad_interaction"
    if is_dyad:
        for r in roles:
            if not isinstance(r, dict):
                continue
            pid = r.get("id")
            if pid and pid != speaker and pid in chars and r.get("role") in ("scene_co_actor", "action_target", "direct_addressee"):
                return pid

    ch_type = (state.get("active_channel") or {}).get("channel_type", "in_person")
    entities = state.get("entities") or {}
    sp_loc = (entities.get(speaker) or {}).get("location_id")
    user_loc = (entities.get("user") or {}).get("location_id")
    q_state = state.get("v3_turn_queue") or {}
    q_trigger = q_state.get("trigger_id") or trigger_id

    if (source == "npc_chain" or not effective_user_turn) and history:
        prev_sp = history[-1].get("speaker")
        if (
            q_trigger in ("collective_all_present", "direct_address_multi", "open_group_prompt")
            and (ch_type != "in_person" or (sp_loc and sp_loc == user_loc))
        ):
            reason_txt = str(reaction.get("reason") or "")
            passed_ball = reason_txt.startswith("npc_passes_ball")
            voc_to_me = speaker in continuity.resolve_vocative_addressees(
                pack, str(history[-1].get("content") or ""), [speaker],
            )
            if not passed_ball and not voc_to_me:
                return "user"
        if prev_sp == speaker:
            # Going on from her own beat: still toward the person she was dealing with, if they are here.
            heard = epistemic.last_heard(history, speaker)
            prev_sp = heard.get("speaker") if heard else None
            if prev_sp in chars and (entities.get(prev_sp) or {}).get("location_id") != sp_loc:
                prev_sp = None
        if prev_sp in chars and prev_sp != speaker:
            return prev_sp

    if ch_type != "in_person" or (sp_loc and sp_loc == user_loc):
        return "user"
    others = [c for c in presence.co_located_npcs(pack, state, sp_loc) if c != speaker]
    return others[0] if others else "user"


def _narrow_chain_viewers(
    st: dict,
    history: list[dict],
    stage1: dict,
    stage2_viewers: list[str],
    chars: dict,
    force: str | None,
    effective_user_turn: bool,
) -> tuple[list[str], dict, str | None, str | None]:
    """NPC chain turns: pop a queued responder, or keep only NPCs who have not spoken since the player.

    Returns ``(stage2_viewers, stage1, force, queued_reason)``.
    """
    queued_reason: str | None = None
    if not effective_user_turn and history:
        already: set[str] = set()
        for m in reversed(history):
            if m.get("speaker") == "user":
                break
            if m.get("speaker") in chars:
                already.add(m["speaker"])
        last_npc = history[-1].get("speaker") if history[-1].get("speaker") in chars else None

        if not force:
            q = st.get("v3_turn_queue") or {}
            pending = q.get("pending_responders") or []
            for idx, item in enumerate(pending):
                cand_id = item.get("id") if isinstance(item, dict) else None
                if cand_id and cand_id in stage2_viewers and cand_id not in already:
                    pending.pop(idx)
                    force = cand_id
                    queued_reason = item.get("reason") or "queued_continuation"
                    break

        if not force and stage2_viewers:
            unspoken = [c for c in stage2_viewers if c not in already]
            if not unspoken and last_npc in stage2_viewers and len(stage2_viewers) > 1:
                unspoken = [c for c in stage2_viewers if c != last_npc]
            if unspoken:
                stage2_viewers = unspoken
                unspoken_set = set(unspoken)
                stage1 = {
                    **stage1,
                    "events": [
                        {
                            **ev,
                            "witnesses": [
                                w for w in (ev.get("witnesses") or [])
                                if w == "user" or w in unspoken_set
                            ],
                        }
                        for ev in (stage1.get("events") or [])
                    ],
                }
    return stage2_viewers, stage1, force, queued_reason


def _thread_step(pack: dict, st: dict, history: list[dict], force: str | None, source: str) -> dict | None:
    """The step of a group turn without the player's words, in the thread of the latest exchange (thread.py).

    A press ("Tiếp diễn") opens a beat, unless the player's last line still waits for replies or there
    is no thread: then it plays as before. A turn with its speaker set plays the step the beat kept for
    that speaker: the beat's next turn, or a message of it regenerated (``thread.replay``)."""
    if source not in ("user", "npc_chain"):
        return None
    step = None
    if force:
        step = thread.take(st, history, force)
    elif source == "user" and not (st.get("v3_turn_queue") or {}).get("pending_responders"):
        who = thread.members(pack, st, history)
        step = thread.opener(pack, st, history, who)
        if step:
            thread.begin(st, history)
    else:
        return None
    if not step:
        thread.end(st)
    return step


def _chain_previous(pack: dict, history: list[dict], speaker: str | None, user_turn: bool) -> str | None:
    """The character who spoke just before ``speaker`` in the same chain (not on a player's turn)."""
    if user_turn or not history:
        return None
    last = history[-1].get("speaker") if isinstance(history[-1], dict) else None
    return last if last in (pack.get("characters") or {}) and last != speaker else None


def _run_reaction_rounds(
    pack: dict,
    st: dict,
    history: list[dict],
    stage1: dict,
    stage2_viewers: list[str],
    opts: dict,
    *,
    planner: decision_rounds.Planner,
    session_id: str,
    db_path: str | None,
    embedder: OpenRouterEmbedder | None,
    direct_fn: Callable[[dict, dict, list[dict]], dict] | None,
    decision_fn: llm_io.DecisionFn | None,
    toward: str | None = None,
    answering: tuple[str, ...] = (),
) -> tuple[list[dict], dict, dict]:
    """Per-NPC reaction profiles answered by adaptive Decision rounds.

    R1 memory gate (optional) -> R2 appraisal riding on the director call -> R3 escalation
    for shaky or contradictory answers. Returns ``(reaction_profiles, directed, appraisals)``.
    """
    # Per-NPC reaction profiles (engine-built, witness-scoped per NPC) answered by adaptive
    # Decision rounds: R1 memory gate -> R2 appraisal (director call) -> R3 escalation.
    reaction_profiles: list[dict] = []
    if stage2_viewers and opts.get("use_appraisal", True) is not False:
        try:
            max_npcs = int(opts.get("appraisal_max_npcs", appraisal.DEFAULT_MAX_NPCS))
        except (TypeError, ValueError):
            max_npcs = appraisal.DEFAULT_MAX_NPCS
        gate_possible = planner.memory_gate and planner.max_rounds >= 2 and decision_fn is not None
        try:
            live_atoms = memory_atoms.load_live_atoms(session_id, history, db_path=db_path)
            reaction_profiles = appraisal.build_reaction_profiles(
                pack, st, history, stage1, stage2_viewers, toward=toward,
                session_id=session_id, embedder=embedder,
                query_vec=stage1.get("query_vec"), max_npcs=max_npcs, atoms=live_atoms,
                mem_candidates=int(opts.get("memory_gate_candidates", 6)) if gate_possible else 2,
            )
        except Exception:
            reaction_profiles = []

        # R1 · memory gate (optional; keep one round for R2 when a director exists)
        if reaction_profiles and gate_possible:
            if not appraisal.needs_memory_gate(reaction_profiles):
                planner.skip("R1_memory_gate", "few_candidates")
            else:
                ok, why = planner.can_run_optional(reserve=1 if direct_fn is not None else 0)
                if not ok:
                    planner.skip("R1_memory_gate", why)
                else:
                    gate_state, gate_q = appraisal.build_memory_gate_request(reaction_profiles)
                    res = planner.run("R1_memory_gate", lambda: decision_fn(gate_state, gate_q), questions=len(gate_q))
                    if res:
                        appraisal.apply_memory_gate(reaction_profiles, res.get("answers"))

    directed: dict = {}
    if stage2_viewers and direct_fn is not None:
        s2_pack = scoped_pack(pack, stage2_viewers)
        s2_state = scoped_state_for_viewers(pack, st, stage2_viewers)
        if reaction_profiles:
            s2_state["_appraisal_request"] = {
                "text": appraisal.render_profiles_for_decision(reaction_profiles),
                "questions": appraisal.build_appraisal_questions(reaction_profiles, answering=answering),
            }
        # Logic's questions about the next situation ride along in the same R2 call.
        nq = next_questions.validate(stage1.get("next_questions_raw"), stage2_viewers)
        stage1["_next_questions"] = nq
        if nq:
            req = s2_state.setdefault("_appraisal_request", {"text": "", "questions": {}})
            req["questions"] = {**req["questions"], **next_questions.build_decision_questions(nq, lambda c: _name(pack, c))}
        s2_history = epistemic.project_history(history, stage2_viewers, perspective="witness")
        try:
            directed = planner.run(
                "R2_appraisal", lambda: direct_fn(s2_pack, s2_state, s2_history) or {},
                questions=len((s2_state.get("_appraisal_request") or {}).get("questions") or {}), required=True,
            ) or {}
        except rb.BudgetExceeded:
            raise
        except Exception:
            directed = {}

    appraisals = appraisal.resolve_appraisals(reaction_profiles, directed.get("appraisal_answers"))
    stage1["_next_questions"] = next_questions.resolve(stage1.get("_next_questions") or [], directed.get("appraisal_answers"))

    # R3 · escalation, only for shaky or contradictory R2 answers
    if reaction_profiles and planner.escalation and decision_fn is not None and planner.max_rounds >= 2:
        uncertain = appraisal.find_uncertain(reaction_profiles, appraisals)
        if not uncertain:
            planner.skip("R3_escalation", "confident")
        else:
            ok, why = planner.can_run_optional()
            if not ok:
                planner.skip("R3_escalation", why)
            else:
                esc_state, esc_q = appraisal.build_escalation_request(reaction_profiles, appraisals, uncertain)
                res = planner.run("R3_escalation", lambda: decision_fn(esc_state, esc_q), questions=len(esc_q))
                for u in uncertain:
                    appraisals[u["id"]]["escalated"] = u["reason"]
                if res:
                    appraisal.merge_escalation(reaction_profiles, appraisals, uncertain, res.get("answers"))
    return reaction_profiles, directed, appraisals


def route_v3_turn(
    key: str,
    director_model: str,
    extract_model: Any,
    pack: dict,
    state: dict,
    history: list[dict],
    *,
    source: str = "user",
    channel_override: str = "auto",
    force: str | None = None,
    new_user_turn: bool = False,
    options: dict | None = None,
    session_id: str = "",
    db_path: str | None = None,
    extract_fn: Callable[[str, str], tuple[dict, float]] | None = None,
    direct_fn: Callable[[dict, dict, list[dict]], dict] | None = None,
    decision_fn: Callable[[dict, dict], dict] | None = None,
    embedder: OpenRouterEmbedder | None = None,
    camera_location: str | None = None,
    director_note: str | None = None,
) -> tuple[dict, dict, float]:
    """Run the complete Dual-Stage V3 turn router."""
    opts = options or {}
    st = presence.ensure_v3_state(pack, state)
    epistemic.sanitize_legacy_history_witnesses(pack, st, history)
    if camera_location in (st.get("locations") or {}):
        # A place asked for outright holds like a cut written in the story, until the player comes back.
        camera.look_at(st, camera_location)
    effective_user_turn = bool(new_user_turn) or (
        source not in ("npc_chain", "continue") and bool(history) and history[-1].get("speaker") == "user"
    )
    user_text = ""
    if effective_user_turn and history and history[-1].get("speaker") == "user":
        user_text = str(history[-1].get("content") or "")

    if channel_override in ("in_person", "dm_text", "group_text", *continuity.CALL_STATES):
        ch = st.setdefault("active_channel", {})
        all_cids = list((pack.get("characters") or {}).keys())
        present_now = presence.co_located_npcs(pack, st)
        user_loc_now = ((st.get("entities") or {}).get("user") or {}).get("location_id")
        if channel_override == "in_person":
            ch["channel_type"] = "in_person"
            ch["medium"] = "spoken"
            ch["participants"] = ["user"] + present_now
            if (st.get("interaction_frame") or {}).get("channel_type") in ("dm_text", "group_text") or (st.get("interaction_frame") or {}).get("state_id") in ("remote_dm", "remote_group", "voice_call", "video_call", "speakerphone_call"):
                st["interaction_frame"] = {
                    "state_id": "public_room",
                    "participants": ["user"] + present_now,
                    "sub_zone": "main_area",
                    "location_id": user_loc_now,
                    "channel_type": "in_person",
                    "barrier_id": None,
                    "sticky": False,
                }
        elif channel_override in ("dm_text", *continuity.CALL_STATES):
            target = (
                continuity.resolve_dm_recipient(pack, user_text, all_cids)
                or next((c for c in continuity.resolve_vocative_addressees(pack, user_text, all_cids)), None)
                or next((c for c in names.find_names(pack, names.strip_quotes(user_text), all_cids)), None)
                or (force if force in all_cids else None)
                or next((c for c in (ch.get("participants") or []) if c in all_cids), None)
                or (present_now[0] if present_now else (all_cids[0] if all_cids else None))
            )
            ch["channel_type"] = "dm_text"
            ch["medium"] = "texting" if channel_override == "dm_text" else "spoken"
            ch["participants"] = ["user"] + ([target] if target else [])
            st["interaction_frame"] = {
                "state_id": "remote_dm" if channel_override == "dm_text" else channel_override,
                "participants": list(ch["participants"]),
                "sub_zone": "main_area",
                "location_id": user_loc_now,
                "channel_type": "dm_text",
                "barrier_id": None,
                "sticky": True,
            }
        else:
            ch["channel_type"] = "group_text"
            ch["medium"] = "texting"
            ch["participants"] = ["user"] + all_cids
            st["interaction_frame"] = {
                "state_id": "remote_group",
                "participants": list(ch["participants"]),
                "sub_zone": "main_area",
                "location_id": user_loc_now,
                "channel_type": "group_text",
                "barrier_id": None,
                "sticky": True,
            }
        st["interaction_frame"] = continuity.get_active_frame(pack, st)

    if embedder is None:
        embedder = make_embedder(key, opts, db_path=db_path)
    embed_cost_before = float(getattr(embedder, "total_cost", 0.0) or 0.0) if embedder is not None else 0.0
    logic_cost = 0.0
    try:
        chain_max = int(opts.get("chain_max", 2)) if opts.get("chain_max") is not None else 2
    except (TypeError, ValueError):
        chain_max = 2
    use_director = opts.get("use_director", True) is not False
    # The script of beats can be switched off on its own: world changes stay, the responder picks speakers.
    use_script = use_director and opts.get("director_script", True) is not False and chain_max > 0
    plan: dict | None = None
    world_result: dict = {}
    step_moves: list[dict] = []
    owed: dict | None = None
    # An NPC chain turn that plays the next step of the director's script: the actor walks to the
    # step's place first. The scene is that place, not the frame of the last message: a step away
    # from the player is a cut, and a face-to-face step by someone outside a private frame (a whisper,
    # two people alone on the rocks) opens the scene to everyone there, who all see it.
    if not effective_user_turn and source != "npc_chain" and not force and scene_director.waiting_actor(st):
        # "Tiếp diễn" while a script waits plays its next step, as the queue bar's own button does.
        force = scene_director.waiting_actor(st)
        thread.end(st)
    script_beat = scene_director.take_step(st, force) if not effective_user_turn else None
    if not effective_user_turn and not script_beat:
        # Without the player's words the thread of the latest exchange goes on, staged like a step.
        script_beat = _thread_step(pack, st, history, force, source)
        if script_beat:
            force = script_beat["actor"]
    if script_beat:
        # A step takes story time too: the clock moves, and the world tick below brings people on the
        # way closer (or has them arrive).
        step_min = pools.clamp_duration("dialogue_turn", None)
        if step_min > 0 and isinstance(st.get("clock"), dict):
            st["clock"] = stage1_logic.advance_clock(st["clock"], step_min)
        step_moves = scene_director.enter_step(pack, st, script_beat)
        user_loc_now = ((st.get("entities") or {}).get("user") or {}).get("location_id")
        in_frame = script_beat["actor"] in (continuity.get_active_frame(pack, st).get("participants") or [])
        # Two characters talking aside keep to their side scene; someone watching two people alone in
        # secret is let in on it. Neither changes the player's frame.
        scene_director.settle_side_scene(st, script_beat)
        watching = scene_director.watch_step(pack, st, script_beat)
        if not camera_location and not watching and (
            script_beat["location"] != user_loc_now or (script_beat["via"] == "in_person" and not in_frame)
        ):
            camera_location = script_beat["location"]

    # ----------------------------------------------------------------- STAGE 1
    turn_hooks: list[dict] = []
    ticked = False
    lw_events: list[dict] = []
    if effective_user_turn and user_text:
        st["v3_turn_queue"] = {"pending_responders": [], "deferred_audience": [], "trigger_id": None}
        st.pop("script_queue", None)  # a new player message ends whatever was left of the last script
        use_logic = opts.get("use_logic_llm", True) is not False
        cur_turn = max((m.get("turn_id") for m in history or [] if isinstance(m, dict) and isinstance(m.get("turn_id"), int)), default=0) + 1
        try:
            hook_atoms = memory_atoms.load_live_atoms(session_id, history, db_path=db_path) if session_id else []
        except Exception:
            hook_atoms = []
        turn_hooks = hooks_lib.generate_hooks(
            pack, st, history,
            scene_loc=camera.current(st) or ((st.get("entities") or {}).get("user") or {}).get("location_id"),
            atoms=hook_atoms, current_turn=cur_turn,
        )
        stage1 = stage1_logic.run_stage1(
            pack,
            st,
            history[:-1],
            user_text,
            extract_fn=extract_fn,
            decision_fn=decision_fn,
            embedder=embedder,
            use_logic_llm=use_logic,
            camera_location=camera_location,
            reply_to=history[-1].get("reply_to") if history else None,
            direct=use_director,
            script=use_script,
            world_first=bool(opts.get("world_first_mode", False)),
            hooks=turn_hooks,
            forced_state=(
                channel_override if channel_override in continuity.CALL_STATES
                else {"dm_text": "remote_dm", "group_text": "remote_group", "in_person": "public_room"}.get(channel_override)
            ),
        )
        st = stage1["state"]
        presence.prune_watchers(st, continuity.get_active_frame(pack, st))
        scene_director.update_side_scenes(st, None)
        logic_cost = round(float(stage1.get("logic_cost") or 0.0), 7)
        events = stage1["events"]
        last_ev = events[-1]
        user_ch_types = list(dict.fromkeys(
            continuity.resolve_effective_delivery(st, {"state_id": ev.get("delivery_state")})["channel_type"]
            for ev in events
            if ev.get("delivery_state") != "inner_thought"
        )) or [st["active_channel"]["channel_type"]]
        history[-1]["events"] = events
        history[-1]["delivery_state"] = last_ev["delivery_state"]
        history[-1]["channel_type"] = continuity.resolve_effective_delivery(
            st, {"state_id": last_ev["delivery_state"]},
        )["channel_type"]
        history[-1]["channel_types"] = user_ch_types
        history[-1]["witnesses"] = list(dict.fromkeys(
            w for ev in events if ev.get("delivery_state") != "inner_thought" for w in (ev.get("witnesses") or [])
        )) or list(last_ev["witnesses"])
        history[-1]["observers"] = list(last_ev["observers"])
        memory.ingest_stage1_extractions(
            st,
            stage1,
            turn_id=history[-1].get("turn_id", len(history)),
            clock=st.get("clock"),
        )
        # What the player asked someone to do (or promised) is kept until it is done; the director
        # below already sees the new ones.
        owed = commitments.apply_logic(
            st, pack, stage1.get("commitments_raw"), user_text=user_text, events=events, history=history,
            turn_id=history[-1].get("turn_id", len(history)), clock=st.get("clock"),
        )
        # Director: the world answers this turn on its own before anyone is picked to speak.
        plan = scene_director.parse(stage1.get("direction_raw"), pack, st, stage1, hooks=turn_hooks)
        if plan and not use_script:
            plan["steps"] = []
        if plan:
            world_result = scene_director.apply_world(pack, st, plan, stage1)
            if world_result.get("happenings"):
                history[-1]["events"] = list(events) + copy.deepcopy(world_result["happenings"])
    else:
        # Continuation / npc_chain turn
        frame = continuity.get_active_frame(pack, st)
        q_state = st.get("v3_turn_queue") or {}
        locs_map = st.get("locations") or {}
        explicit_cam = (
            camera_location.strip()
            if isinstance(camera_location, str) and camera_location.strip() in locs_map
            else None
        )
        scene_loc = explicit_cam or q_state.get("scene_location_id")
        user_loc = (st.get("entities") or {}).get("user", {}).get("location_id")
        if scene_loc and scene_loc != user_loc and (explicit_cam or frame.get("state_id") == "public_room"):
            present = presence.co_located_npcs(pack, st, scene_loc)
            target_npcs = present
            frame = {
                **frame,
                "state_id": "public_room",
                "location_id": scene_loc,
                "participants": ["user"] + present,
            }
        else:
            present = presence.co_located_npcs(pack, st)
            target_npcs = [c for c in frame["participants"] if c != "user"] or present
        auto_clock_before = None
        auto_clock_after = None
        auto_dur = 0
        auto_reason = ""
        auto_source = "thread" if (script_beat or {}).get("engine") == "thread" else "continuation"
        if (
            source != "npc_chain"
            and not script_beat
            and not force
            and not (q_state.get("pending_responders") or [])
            and opts.get("autonomous_continue", True) is not False
        ):
            # A press with no thread to go on (thread.py): the world moves on, and a hook may start something.
            auto_clock_before = copy.deepcopy(st.get("clock"))
            if isinstance(auto_clock_before, dict):
                st["clock"] = stage1_logic.advance_clock(auto_clock_before, AUTONOMOUS_STEP_MIN)
                auto_clock_after = copy.deepcopy(st["clock"])
                auto_dur = AUTONOMOUS_STEP_MIN
                auto_reason = "nhịp tự vận hành"
                location_tracker.advance_in_transit_entities(pack, st, AUTONOMOUS_STEP_MIN, clock=st["clock"])
            memory_atoms.sync_appointments(session_id, st, history, db_path=db_path)
            lw_events = living_world.tick(pack, st)
            for hit in laws.audit_positions(pack, st):
                if hit["enforcement"] == "violation":
                    w_here = presence.present_entities_at(pack, st, hit["location_id"])
                    laws.record_violation(
                        st, actor_id=hit["actor_id"], rule=hit["rule"], kind=hit["rule"]["kind"],
                        location_id=hit["location_id"], clock=st.get("clock"),
                        witnesses=[hit["actor_id"], *w_here], detail=f"vị trí {hit['location_id']}",
                    )
            ticked = True
            auto_cur_turn = max(
                (m.get("turn_id") for m in history or [] if isinstance(m, dict) and isinstance(m.get("turn_id"), int)),
                default=0,
            ) + 1
            try:
                auto_atoms = memory_atoms.load_live_atoms(session_id, history, db_path=db_path) if session_id else []
            except Exception:
                auto_atoms = []
            turn_hooks = hooks_lib.generate_hooks(
                pack, st, history, scene_loc=scene_loc or user_loc, atoms=auto_atoms, current_turn=auto_cur_turn,
            )
            if turn_hooks:
                script_beat = hooks_lib.step_from_hook(pack, st, turn_hooks[0])
                step_moves = scene_director.enter_step(pack, st, script_beat)
                force = script_beat["actor"]
                auto_source = "autonomous_hook"

        # The last message's events say who is in the scene, unless it was said somewhere else
        # (a remote character answering at her own place): the camera stays with the player.
        anchor = scene_loc or frame.get("location_id") or user_loc
        last_events = history[-1].get("events") if history and isinstance(history[-1].get("events"), list) else None
        if last_events and not all(
            (ev.get("location_id") in (None, anchor)) if ev.get("delivery_state") == "public_room"
            else ev.get("delivery_state") in (frame.get("state_id"), "inner_thought")
            for ev in last_events
        ):
            last_events = None
        if ticked:
            # The world moved on first. Face to face, only whoever is still here can go on; a chat or a
            # call keeps the people in it, wherever they are.
            here = presence.co_located_npcs(pack, st, anchor)
            if frame.get("state_id") == "public_room":
                target_npcs = here
                frame = {**frame, "participants": ["user"] + here}
            elif frame.get("channel_type") == "in_person":
                target_npcs = [c for c in target_npcs if c in here] or here
        stage1 = {
            "state": st,
            "events": last_events if (not explicit_cam and not ticked and last_events) else [
                {"delivery_state": frame["state_id"], "witnesses": ["user"] + target_npcs, "text": ""}
            ],
            "active_frame": frame,
            "continuity_action": "continue",
            "duration_minutes": auto_dur,
            "action_duration_group": "dialogue_turn" if auto_dur else None,
            "time_reason": auto_reason,
            "clock_before": auto_clock_before,
            "clock_after": auto_clock_after,
            "stage1_source": auto_source,
            "candidate_states": [frame["state_id"]],
            "candidate_durations": [],
            "candidate_triggers": [],
            "continuity_questions": {},
            "query_vec": None,
            "created_location": None,
            "scene_location_id": scene_loc or frame.get("location_id"),
        }

    # Living World tick when enabled. Appointments the characters made among themselves (memory atoms)
    # join the agenda first, so the tick takes them where they agreed to be.
    if not ticked:
        memory_atoms.sync_appointments(session_id, st, history, db_path=db_path)
        lw_events = living_world.tick(pack, st)
        for hit in laws.audit_positions(pack, st):
            if hit["enforcement"] == "violation":
                w_here = presence.present_entities_at(pack, st, hit["location_id"])
                laws.record_violation(
                    st,
                    actor_id=hit["actor_id"],
                    rule=hit["rule"],
                    kind=hit["rule"]["kind"],
                    location_id=hit["location_id"],
                    clock=st.get("clock"),
                    witnesses=[hit["actor_id"], *w_here],
                    detail=f"vị trí {hit['location_id']}",
                )

    # ----------------------------------------------------------------- STAGE 2
    chars = pack.get("characters") or {}
    stage2_viewers = list(dict.fromkeys(
        cid
        for ev in (stage1.get("events") or [])
        if ev.get("delivery_state") != "inner_thought"
        for cid in (ev.get("witnesses") or [])
        if cid in chars
    ))
    stage2_viewers, stage1, force, queued_reason = _narrow_chain_viewers(
        st, history, stage1, stage2_viewers, chars, force, effective_user_turn,
    )

    round_viewers = (
        [force]
        if (not effective_user_turn and force and force in chars and (force in stage2_viewers or script_beat is not None))
        else stage2_viewers
    )
    planner = decision_rounds.Planner(opts)
    reaction_profiles, directed, appraisals = _run_reaction_rounds(
        pack, st, history, stage1, round_viewers, opts,
        planner=planner, session_id=session_id, db_path=db_path, embedder=embedder,
        direct_fn=direct_fn, decision_fn=decision_fn,
        # A scripted step is aimed at its target: the inner stance is toward that person, not toward
        # whoever happened to speak last in the chain (the writer got "reply to Nem" next to a stance
        # toward the previous speaker and had to guess who it was talking to).
        toward=((script_beat.get("targets") or [None])[0] if script_beat else None),
        # A step that answers someone settles a position first, like someone the player spoke to.
        answering=((script_beat["actor"],) if script_beat and script_beat.get("targets") and not script_beat.get("carry_on")
                   and script_beat.get("action_type") in ("reply", "react") else ()),
    )

    decision_cost = round(
        float(directed.get("cost") or 0.0)
        + sum(float(e.get("cost") or 0.0) for e in planner.log if e["round"] != "R2_appraisal"),
        7,
    )
    embed_cost_route = (
        round(max(0.0, float(getattr(embedder, "total_cost", 0.0) or 0.0) - embed_cost_before), 7)
        if embedder is not None
        else 0.0
    )
    total_cost = round(logic_cost + decision_cost + embed_cost_route, 7)

    directed_probs = appraisal.blend_speaker_probs(
        responder.parse_directed_probs(pack, directed.get("speaker_probs")), appraisals,
    )
    suggested_actions = directed.get("_reaction_suggestions") or {
        cid: act for cid, act in appraisal.reaction_suggestions(appraisals).items()
        if str(appraisals[cid].get("source") or "").startswith("decision")
    }
    reaction = epistemic.select_responder(
        pack,
        st,
        history,
        stage1,
        directed_speaker=directed.get("speaker"),
        directed_probs=directed_probs,
        suggested_actions=suggested_actions or None,
        force=force,
        chain_max=chain_max,
        source=source,
        momentum=[cid for cid, a in appraisals.items() if a.get("momentum")],
    )
    if not effective_user_turn and source != "npc_chain" and reaction.get("speaker") and reaction.get("action") == "silent":
        # The player pressed "Tiếp diễn": whoever is up moves the scene on, an empty message never does.
        reaction = {**reaction, "action": "reply"}
    if queued_reason:
        reaction["reason"] = queued_reason
        if queued_reason == "autonomous_hook":
            reaction["action"] = "react"
    if plan and use_script:
        reaction = scene_director.cast_script(
            pack, st, reaction, plan, stage1, force=force, arrived_now=world_result.get("arrived_now"),
        )
    if effective_user_turn:
        st["v3_turn_queue"] = {
            "pending_responders": copy.deepcopy(reaction.get("queue") or []),
            "deferred_audience": copy.deepcopy(reaction.get("deferred_audience") or []),
            "trigger_id": reaction.get("trigger_id"),
            "collective_all": bool(reaction.get("collective_all")),
            "scene_location_id": stage1.get("scene_location_id"),
        }
        if plan and plan.get("steps") and reaction.get("speaker") == plan["steps"][0]["actor"]:
            script_beat = scene_director.store(st, plan)
            step_moves = scene_director.enter_step(pack, st, script_beat)

    if script_beat and reaction.get("speaker") != script_beat["actor"]:
        # The step was checked when the script was cast (who knows, who is where); the responder's
        # audience rules do not get to swap its actor for someone else.
        reaction = {**reaction, "speaker": script_beat["actor"], "action": "reply", "reason": "director",
                    "queue": [], "deferred_audience": [], "collective_all": False}

    speaker = reaction.get("speaker") or NARRATOR
    # A beat of the thread (thread.py): the player said nothing and watches, the people in it go on
    # (unless the beat answers the player's own last line).
    silent = (script_beat or {}).get("engine") == "thread" and "user" not in (script_beat.get("targets") or [])
    reaction_toward = _resolve_reaction_toward(pack, st, history, speaker, reaction, source, effective_user_turn)
    if script_beat and script_beat.get("targets"):
        reaction_toward = script_beat["targets"][0]
    director_note = scene_director.merge_notes(
        director_note,
        scene_director.writer_note(
            pack, st, speaker, script_beat, world_result.get("happenings"),
            after=None if silent else _chain_previous(pack, history, speaker, effective_user_turn),
            law_blocks=stage1.get("law_blocks"),
        ),
    )
    active_frame = stage1["active_frame"]
    ambient_reactors = (
        ambient.pick_ambient_reactors(
            pack, reaction, appraisals, speaker,
            turn_seed=f"{session_id}:{len(history)}",
            in_person=active_frame.get("channel_type") == "in_person",
        )
        if effective_user_turn and speaker in (pack.get("characters") or {}) and opts.get("ambient_bubble", True) is not False
        else []
    )
    v3_meta = {
        "engine": "v3",
        "stage1_source": stage1.get("stage1_source"),
        "logic_error": stage1.get("logic_error"),
        "continuity_action": stage1.get("continuity_action"),
        "active_frame": copy.deepcopy(active_frame),
        "candidate_states": list(stage1.get("candidate_states") or []),
        "candidate_durations": list(stage1.get("candidate_durations") or []),
        "candidate_triggers": list(stage1.get("candidate_triggers") or []),
        "responder_trigger": reaction.get("trigger_id"),
        "participant_roles": list(reaction.get("participant_roles") or []),
        "candidates_debug": list(reaction.get("candidates_debug") or []),
        "queued_responders": [q.get("id") for q in (reaction.get("queue") or [])],
        "deferred_audience": [d.get("id") for d in (reaction.get("deferred_audience") or [])],
        "duration_minutes": stage1.get("duration_minutes", 0),
        "action_duration_group": stage1.get("action_duration_group"),
        "time_reason": stage1.get("time_reason") or "",
        "clock_before": stage1.get("clock_before"),
        "clock_after": stage1.get("clock_after") or copy.deepcopy(st.get("clock")),
        "created_location": stage1.get("created_location"),
        **({"camera": stage1["camera"]} if (stage1.get("camera") or {}).get("cut") else {}),
        "entity_moves": list(stage1.get("entity_moves") or []),
        "occupied_locations": presence.occupied_locations_summary(pack, st),
        "stage2_viewers": stage2_viewers,
        "reaction_profiles": [appraisal.public_profile(p) for p in reaction_profiles],
        "decision_rounds": planner.log,
        "appraisals": appraisals,
        "ambient": ambient_reactors,
        "next_questions": stage1.get("_next_questions") or [],
        "direction": scene_director.public_meta(plan, world_result),
        **({"commitments": m} if (m := commitments.public_meta(st, owed)) else {}),
        **({"law_blocks": lb} if (lb := stage1.get("law_blocks")) else {}),
        **({"law_violations": lv} if (lv := stage1.get("law_violations")) else {}),
        **({"hooks": hooks_lib.payload_view(turn_hooks)} if turn_hooks else {}),
        **({"director_beat": script_beat} if script_beat else {}),
        **({"director_moves": step_moves} if step_moves else {}),
        "logic_retry": stage1.get("logic_retry"),
        "living_world_events": lw_events,
        "responder": {k: v for k, v in reaction.items() if k not in ("queue", "deferred_audience", "participant_roles", "candidates_debug")},
        # Model names only (never keys): the extractor may be a dict that also carries credentials.
        "models": {
            "logic": (
                f"{extract_model.get('provider') or ''}/{extract_model.get('model') or ''}".strip("/")
                if isinstance(extract_model, dict) else str(extract_model or "")
            ),
            "decision": str(director_model or ""),
        },
        "costs": {
            "logic": logic_cost,
            "decision": decision_cost,
            "embed": embed_cost_route,
        },
        "embedding": embedder.usage_summary() if embedder is not None else None,
    }

    # The director reads the scene's mood each player turn; keep it on the state so the writer,
    # the lorebook gate and the profile modules see this turn's mood, not the opening's.
    vibe = directed.get("scene_vibe")
    if vibe in SCENE_VIBES:
        st["scene_vibe"] = vibe
        st["tension"] = VIBE_TO_TENSION.get(vibe, int(st.get("tension", 1)))
        st["scene_vibe_loc"] = ((st.get("entities") or {}).get("user") or {}).get("location_id")

    decision = {
        "turn_source": source,
        "channel_type": st["active_channel"]["channel_type"],
        "speaker": speaker,
        "speaker_name": _name(pack, speaker),
        "speaker_why": reaction.get("reason") or "v3_epistemic_router",
        "speaker_conf": directed.get("speaker_conf", 1.0 if speaker != NARRATOR else 0.0),
        "speaker_probs": directed.get("speaker_probs") or {},
        "reaction_action": reaction.get("action", "reply"),
        "reaction_toward": reaction_toward,
        "_group_answer": bool(reaction.get("is_group_question")),
        "_collective_all": bool(reaction.get("collective_all")),
        "_ambient": ambient_reactors,
        "_next_questions": stage1.get("_next_questions") or [],
        "owed": [],
        "requested_replies": [],
        "arriving": [],
        "entering": False,
        "moving_companions": [],
        "user_time_delta": "instant",
        "user_move_to": stage1.get("moved_to") or "stay",
        "turn_type": directed.get("turn_type") or "thoai",
        "turn_type_label": directed.get("turn_type_label") or "Đối thoại là chính",
        "scene_vibe": st.get("scene_vibe") or "lively",
        "lore": directed.get("lore") or [],
        "lore_used": directed.get("lore_used") or [],
        "active_modules": directed.get("active_modules") or [],
        "director_note": str(director_note or "").strip()[:900],
        "_law_blocks": list(stage1.get("law_blocks") or []),
        "_law_violations": list(stage1.get("law_violations") or []),
        "_script_beat": script_beat,
        "_silent": silent,
        "cost": total_cost,
        "v3_meta": v3_meta,
        "_v3_query_vec": stage1.get("query_vec"),
        "_v3_appraisal": appraisals.get(speaker),
        "_v3_time_info": {
            "duration_minutes": stage1.get("duration_minutes", 0),
            "group": stage1.get("action_duration_group"),
            "reason": stage1.get("time_reason") or "",
            "clock_before": stage1.get("clock_before"),
            "clock_after": stage1.get("clock_after") or copy.deepcopy(st.get("clock")),
        },
    }
    st = sync_in_person_channel(pack, st)
    return decision, st, total_cost


def commit_v3_npc_reply(
    pack: dict,
    state: dict,
    history: list[dict],
    decision: dict,
    text: str,
    *,
    session_id: str = "",
    embedder: OpenRouterEmbedder | None = None,
    chain_max: int = 2,
    decision_fn: Callable[[dict, dict], dict] | None = None,
) -> tuple[dict, dict]:
    """Finalize an NPC reply turn with proper delivery_state, witnesses, observers, and cache."""
    st = presence.ensure_v3_state(pack, state)
    speaker = decision["speaker"]
    frame = (decision.get("v3_meta") or {}).get("active_frame") or continuity.get_active_frame(pack, st)
    turn_id = (history[-1].get("turn_id", 0) + 1) if history else 1
    # The grey ambient line is not the speaker's words: keep it out of events, memory and moves.
    text, ambient_text = ambient.split_ambient(text)
    ambient_reactors = list(decision.get("_ambient") or [])
    # Only the writer's own line, fitted to the scene: no stock line when it wrote none (a canned
    # "khẽ gật nhẹ, giữ vẻ mặt hòa nhã" in the middle of a heated scene breaks the mood).
    ambient_entry = (
        {"text": ambient_text, "ids": [r["id"] for r in ambient_reactors], "source": "writer"}
        if ambient_text else None
    )

    if decision.get("reaction_action") == "silent" or not str(text or "").strip():
        turn_result = {
            "turn_id": turn_id,
            "speaker": speaker,
            "speaker_name": _name(pack, speaker),
            "content": "",
            "channel_type": (st.get("active_channel") or {}).get("channel_type", "in_person"),
            "witnesses": ["user", speaker] if speaker in (pack.get("characters") or {}) else ["user"],
            "events": [],
            "reaction_action": "silent",
            "v3_meta": decision.get("v3_meta"),
        }
        return turn_result, sync_in_person_channel(pack, st)

    # A scripted call or text is delivered to its other end by the engine, not guessed from the prose.
    # A face-to-face step still tells who the beat is for, should the writer make it a whisper.
    beat = decision.get("_script_beat") or {}
    reply_events = (
        scene_director.step_events(pack, st, speaker, text, decision.get("_script_beat"), clock=st.get("clock"))
        or epistemic.build_npc_reply_events(
            pack, st, speaker, text, frame, clock=st.get("clock"),
            addressees=beat.get("targets") or () if beat.get("actor") == speaker else (),
        )
    )
    non_thought_evs = [ev for ev in reply_events if ev.get("delivery_state") != "inner_thought"]
    # What a texting character also says aloud to the people beside them, in another place, is not part
    # of the player's conversation: it neither ends nor names the player's channel.
    to_player = [ev for ev in non_thought_evs if ev.get("delivery_state") != "public_room" or "user" in (ev.get("witnesses") or [])]
    last_ev = (to_player or non_thought_evs or reply_events)[-1]
    clean_content = responder.strip_npc_raw_channel_tags(text) or str(text).strip()
    chars_map = pack.get("characters") or {}
    user_loc = (st.get("entities") or {}).get("user", {}).get("location_id")
    present_now = presence.co_located_npcs(pack, st, user_loc)

    # Symmetric Frame & Channel Sync: promote back to public_room OR enter/switch sticky private/DM channel
    last_state = last_ev.get("delivery_state") or "public_room"
    last_spec = pools.INTERACTION_STATE_POOL.get(last_state) or pools.INTERACTION_STATE_POOL["public_room"]
    ended_call = last_state in continuity.CALL_STATES and lex.HANGUP_RE.search(
        names.strip_quotes(last_ev.get("text", "")),
    )
    # Only someone in the player's private frame can end it: a third person speaking up in the room,
    # or hanging up a call of their own, leaves the player's whisper or call as it was.
    in_player_frame = speaker in (frame.get("participants") or [speaker])
    if in_player_frame and (ended_call or (
        last_state == "public_room"
        and frame.get("state_id") in (*continuity.REMOTE_STATES, "private_whisper", "written_note", "nonverbal_signal")
    )):
        st["interaction_frame"] = {
            "state_id": "public_room",
            "participants": ["user"] + present_now,
            "sub_zone": "main_area",
            "location_id": user_loc,
            "channel_type": "in_person",
            "barrier_id": None,
            "sticky": False,
        }
        st["active_channel"] = {
            "channel_type": "in_person",
            "medium": "spoken",
            "participants": ["user"] + present_now,
        }
    # The player's own channel follows a private reply only when it was meant for them: a call between
    # two NPCs that the player overhears (a director beat) leaves the player where they were.
    elif last_spec.get("sticky") and "user" in (last_ev.get("target_ids") or last_ev["witnesses"]):
        sticky_npcs = [cid for cid in (last_ev.get("target_ids") or last_ev.get("witnesses") or []) if cid in chars_map]
        if speaker in chars_map and speaker not in sticky_npcs and last_state != "remote_group":
            sticky_npcs = [speaker] + [c for c in sticky_npcs if c != speaker]
        if last_state in ("remote_dm", *continuity.CALL_STATES):
            sticky_npcs = sticky_npcs[:1]
        elif last_state == "remote_group":
            sticky_npcs = [cid for cid in last_ev["witnesses"] if cid in chars_map]
        sticky_parts = list(dict.fromkeys(["user"] + sticky_npcs))
        last_eff_pre = continuity.resolve_effective_delivery(st, {"state_id": last_state})
        st["interaction_frame"] = {
            "state_id": last_state,
            "participants": sticky_parts,
            "sub_zone": "main_area" if last_eff_pre["channel_type"] != "in_person" else (frame.get("sub_zone") or "main_area"),
            "location_id": user_loc,
            "channel_type": last_eff_pre["channel_type"],
            "barrier_id": frame.get("barrier_id"),
            "sticky": True,
        }
        st["active_channel"] = {
            "channel_type": last_eff_pre["channel_type"],
            "medium": last_eff_pre["medium"],
            "participants": list(sticky_parts),
        }
    presence.prune_watchers(st, continuity.get_active_frame(pack, st))
    scene_director.update_side_scenes(st, decision.get("_script_beat"), reply_events)
    entities = st.get("entities") or {}
    for cid in (pack.get("characters") or {}):
        ent = entities.get(cid)
        if isinstance(ent, dict):
            ent["silence_turns"] = 0 if cid == speaker else int(ent.get("silence_turns") or 0) + 1

    # Track post-reply NPC movements (Option 1: 3-tier Decision Sensor on motion cue -> deterministic fallback)
    applied_post_moves: list[dict] = []
    post_location_cost = 0.0
    post_location_sensor: dict[str, Any] | None = None
    raw_post_moves: list[dict] | None = None
    if speaker in (pack.get("characters") or {}) and location_tracker.has_motion_signal(text):
        if decision_fn is not None:
            post_cands = location_tracker.resolve_location_candidates(
                pack, st, text, actor_id=speaker, context_stage="post_reply",
            )
            dec_moves, post_location_cost, loc_meta = location_tracker.evaluate_location_with_decision(
                decision_fn, pack, st, text, post_cands, context_stage="post_reply",
            )
            if not loc_meta.get("error"):
                post_location_sensor = {
                    "evaluated": sorted(loc_meta.get("evaluated_actors") or ()),
                    "confirmed_stay": sorted(loc_meta.get("confirmed_stay") or ()),
                    "probs": loc_meta.get("probs") or {},
                    "cost": round(float(post_location_cost or 0.0), 7),
                }
                det_extra = location_tracker.extract_chat_movements(
                    pack,
                    st,
                    text,
                    actor_id=speaker,
                    confirmed_stay=loc_meta.get("confirmed_stay"),
                    skip_deterministic_for=loc_meta.get("evaluated_actors"),
                )
                raw_post_moves = dec_moves + det_extra
        if raw_post_moves is None:
            raw_post_moves = location_tracker.extract_chat_movements(pack, st, text, actor_id=speaker)
    else:
        raw_post_moves = []
    if (
        speaker in chars_map
        and not any(m.get("actor_id") == speaker for m in raw_post_moves)
        and any(location_tracker.reports_completed_exit(e.get("text", "")) for e in non_thought_evs)
        and (entities[speaker].get("last_move") or {}).get("transition") != "depart_unspecified"
    ):
        raw_post_moves.append({
            "actor_id": speaker,
            "transition": "depart_unspecified",
            "reason": "xác nhận đã rời đi",
            "source": "self_report",
        })
    if raw_post_moves:
        _, applied_post_moves, _ = location_tracker.apply_tracked_movements(
            pack, st, raw_post_moves, clock=st.get("clock"),
        )
    owed_now = commitments.on_step_commit(st, decision.get("_script_beat"), speaker, turn_id=turn_id, text=clean_content)
    if beat.get("hook_key") and beat.get("actor") == speaker:
        hooks_lib.mark_used(st, beat["hook_key"], turn_id)
    if owed_now and isinstance(decision.get("v3_meta"), dict):
        before = decision["v3_meta"].get("commitments") or {}
        decision["v3_meta"]["commitments"] = commitments.public_meta(st, {
            "changes": list(before.get("changes") or []) + owed_now, "dropped": before.get("dropped") or [],
        })
    script_check: dict = {}
    if speaker in chars_map:
        # The director's beat ends with somewhere to go: the actor (and who goes with them) moves now,
        # unless the prose kept them here: the sensor saw them stay, or a scene in view is narrated with
        # no motion in it (words alone neither show nor deny a walk, so the plan stands).
        beat_now = decision.get("_script_beat") or {}
        narrated = any(ch.isalpha() for ch in names.strip_quotes(text))
        stayed = bool(beat_now.get("then_go")) and beat_now.get("actor") == speaker and (
            speaker in ((post_location_sensor or {}).get("confirmed_stay") or ())
            or (beat_now.get("via") in scene_director.FACE and narrated and not location_tracker.has_motion_signal(text))
        ) and not any(m.get("actor_id") == speaker for m in applied_post_moves)
        if stayed:
            script_check["stayed"] = (f"{_name(pack, speaker)} không rời đi trong lời đã viết, "
                                      f"nên ở lại thay vì đi {scene_director.place_name(st, beat_now['then_go'])}")
        applied_post_moves = list(applied_post_moves) + scene_director.exit_step(
            pack, st, decision.get("_script_beat"), already_moved=applied_post_moves, stayed=stayed,
        )
    if applied_post_moves:
        st["interaction_frame"] = continuity.get_active_frame(pack, st)
        sync_in_person_channel(pack, st)

    # Embed new episodic events into SQLite cache once at commit time (if embedder active)
    if embedder is not None and session_id:
        to_cache: list[tuple[str, str]] = []
        if history and history[-1].get("speaker") == "user":
            utid = history[-1].get("turn_id")
            for idx, ev in enumerate(history[-1].get("events") or []):
                if isinstance(ev, dict) and ev.get("delivery_state") != "inner_thought" and ev.get("text"):
                    to_cache.append((f"turn:{utid}:{idx}", ev["text"]))
        for idx, ev in enumerate(reply_events):
            if isinstance(ev, dict) and ev.get("delivery_state") != "inner_thought" and ev.get("text"):
                to_cache.append((f"turn:{turn_id}:{idx}", ev["text"]))
        if to_cache:
            # Only future recall reads these vectors (a miss there embeds the item itself), so the
            # 1.5-4.5 s round trip runs after the reply instead of in front of the next step.
            # A copy keeps this turn's embed counters (shown as the turn's cost) final at this point;
            # the background call still lands in the spend ledger.
            bg = copy.copy(embedder)
            _in_background(lambda: bg.embed_cached(f"session:{session_id}", to_cache))

    if embedder is not None and isinstance(decision.get("v3_meta"), dict):
        decision["v3_meta"]["embedding"] = embedder.usage_summary()
        decision["v3_meta"].setdefault("costs", {})["embed"] = round(
            float(getattr(embedder, "total_cost", 0.0) or 0.0), 7
        )

    reply_eff = continuity.resolve_effective_delivery(st, {"state_id": last_ev["delivery_state"]})
    reply_ch_types = list(dict.fromkeys(
        continuity.resolve_effective_delivery(st, {"state_id": ev.get("delivery_state")})["channel_type"]
        for ev in (non_thought_evs or reply_events)
    )) or [reply_eff["channel_type"]]
    all_reply_witnesses = list(dict.fromkeys(
        w for ev in reply_events if ev.get("delivery_state") != "inner_thought" for w in (ev.get("witnesses") or [])
    )) or list(last_ev["witnesses"])
    turn_result = {
        "turn_id": turn_id,
        "speaker": speaker,
        "speaker_name": _name(pack, speaker),
        "content": clean_content,
        "delivery_state": last_ev["delivery_state"],
        "channel_type": reply_eff["channel_type"],
        "channel_types": reply_ch_types,
        "is_mixed_channel": len(reply_ch_types) > 1,
        "witnesses": all_reply_witnesses,
        "observers": list(last_ev["observers"]),
        "events": reply_events,
        "reaction_action": decision.get("reaction_action", "reply"),
        "post_reply_moves": applied_post_moves,
        "post_location_cost": round(float(post_location_cost or 0.0), 7),
        "v3_meta": decision.get("v3_meta"),
        **({"ambient": ambient_entry} if ambient_entry else {}),
    }
    if scene_director.queue_of(st) or (st.get("script_queue") or {}).get("status") in scene_director.QUEUE_LIVE:
        # A director script sets the order itself: the next step plays, whatever chain_max says.
        # First the steps left are checked against what this one really did.
        script_check.update(scene_director.after_step(
            pack, st, decision.get("_script_beat"), speaker=speaker, events=reply_events,
            position=((((decision.get("v3_meta") or {}).get("appraisals") or {}).get(speaker) or {}).get("position")),
            turn_id=turn_id, text=clean_content,
        ))
        step = scene_director.next_step(st)
        handoff = {
            "next_speaker": step["actor"] if step else None,
            "next_why": step.get("label") if step else None,
            "next_requested": bool(step),
            "stop_reason": None if step else "script_complete",
            "pending_responders": [],
            "collective_all": False,
            "scripted": True,
            **({"step_index": step["index"]} if step else {}),
        }
        st["v3_turn_queue"] = {**(st.get("v3_turn_queue") or {}), "pending_responders": [], "deferred_audience": []}
    elif (decision.get("_script_beat") or {}).get("engine") == "thread":
        handoff = thread.hand_on(
            pack, st, list(history or []) + [turn_result], speaker, chain_max=chain_max,
            aimed=list((decision.get("_script_beat") or {}).get("targets") or []),
        )
    else:
        handoff = responder.evaluate_post_reply_handoff(
            pack, st, list(history or []) + [turn_result], decision, reply_events, chain_max=chain_max,
        )
    turn_result["handoff"] = handoff
    if isinstance(decision.get("v3_meta"), dict):
        decision["v3_meta"]["handoff"] = copy.deepcopy(handoff)
        if script_check:
            decision["v3_meta"]["script_check"] = script_check
        if applied_post_moves:
            decision["v3_meta"]["post_reply_moves"] = copy.deepcopy(applied_post_moves)
        if post_location_sensor is not None:
            decision["v3_meta"]["post_location_sensor"] = post_location_sensor
        decision["v3_meta"]["occupied_locations"] = presence.occupied_locations_summary(pack, st)
        decision["v3_meta"]["causality"] = causality.check_state(
            pack, st, clock_before=(decision["v3_meta"].get("clock_before") or None),
        )
    return turn_result, sync_in_person_channel(pack, st)
