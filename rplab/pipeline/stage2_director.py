"""Stage 2 director: one Decision API call picks who reacts to a turn and how.

Moved out of ``legacy_v2`` (it is the live Stage 2 of the V3 simulation, not legacy code).
``direct`` sets up the scene, then takes one of two paths:

- ``_direct_chain``: an NPC reacting right after another NPC (one ask, returns its decision);
- the player's turn: ``_user_turn_questions`` reads the player's line and builds the questions,
  the Decision API answers them, ``_resolve_user_turn`` turns the answers into the decision.

V3 per-NPC appraisal questions ride along in the same call (``state["_appraisal_request"]``).
"""

from __future__ import annotations

from rplab.pipeline.legacy_v2 import (
    ADDRESS_CONF,
    ARRIVE_THRESHOLD,
    CHANNEL_TYPES,
    CONF_HIGH,
    CONF_LOW,
    DecisionProvider,
    GROUP,
    MINOR_NPC,
    MODULE_THRESHOLD,
    MOVE_STATUSES,
    NARRATOR,
    SCENE_SPEAKER,
    SCENE_VIBES,
    SCENE_VIBE_CRITERIA,
    TURN_TYPES,
    _LOCATION_PLAN_RE,
    _build_decision_trace,
    _detect_narration_clock,
    _detect_vibe_override,
    _has_arrival_narration,
    _has_deictic_prev_ref,
    _has_remote_signal,
    _is_group_address_text,
    _is_in_transit_text,
    _is_plan_only_move,
    _is_pure_dialogue_time_mention,
    _is_short_passive_turn,
    _resolve_character_mentions,
    _strip_dialogue_quotes,
    _supports_known_move,
    _user_moves_alone,
    cast_by_id,
    detect_comm_medium,
    detect_location_change,
    ensure_v2_state,
    is_pronoun_locked,
    name_of,
    prompts,
    recent_chain_speakers,
    requests_everyone_reply,
    resolve_addressees,
    resolve_scene_vibe,
    rp_history,
    rpformat,
    state_text,
    transcript,
    user_name_of,
)


def direct(
    api_key,
    model,
    pack,
    state,
    history,
    force_speaker=None,
    force_reason=None,
    turn_source="user",
    channel_override="auto",
    decision_provider=None,
    group_mode="single",
):
    """Pha 1A (user turn) hoac Pha 1B (npc_chain turn)."""
    appraisal_req = state.get("_appraisal_request") if isinstance(state, dict) else None
    appraisal_req = appraisal_req if isinstance(appraisal_req, dict) and appraisal_req.get("questions") else None
    history = rp_history(history)
    state = ensure_v2_state(pack, state)
    dp = decision_provider or DecisionProvider(api_key, model)
    cast = cast_by_id(pack)
    user = user_name_of(pack)
    present = rpformat.co_located_npcs(pack, state)
    ch = state.get("active_channel") or {"channel_type": "in_person", "participants": ["user"] + present}
    channel_npcs = [c for c in ch.get("participants", []) if c in cast]

    if turn_source == "npc_chain":
        return _direct_chain(appraisal_req=appraisal_req, cast=cast, ch=ch, channel_npcs=channel_npcs, dp=dp, force_reason=force_reason, force_speaker=force_speaker, history=history, pack=pack, present=present, state=state)
    scene = _user_turn_questions(appraisal_req=appraisal_req, cast=cast, ch=ch, channel_npcs=channel_npcs, channel_override=channel_override, force_speaker=force_speaker, group_mode=group_mode, history=history, pack=pack, present=present, state=state, user=user)
    return _resolve_user_turn(scene, appraisal_req=appraisal_req, cast=cast, ch=ch, channel_npcs=channel_npcs, channel_override=channel_override, dp=dp, force_reason=force_reason, force_speaker=force_speaker, history=history, pack=pack, present=present, state=state, user=user)


def _direct_chain(*, appraisal_req, cast, ch, channel_npcs, dp, force_reason, force_speaker, history, pack, present, state):
    """NPC chain turn (Pha 1B): pick the next NPC to react to the previous NPC."""
    last_sp = history[-1]["speaker"] if history else None
    chain_said = set(recent_chain_speakers(history))
    eligible = [c for c in channel_npcs if c != last_sp and c not in chain_said]
    if not eligible:
        eligible = [c for c in present if c != last_sp and c not in chain_said]
    speakers = {cid: f"{cast[cid]['name']} [id: {cid}]: {cast[cid]['short']}" for cid in eligible}
    speakers[NARRATOR] = "Người dẫn truyện: mô tả phản ứng cảnh, chuyển nhịp tự nhiên"
    q = {
        "turn_type": {"type": "choice", "criteria": TURN_TYPES, "instructions": prompts.get_text("director.turn_type_1b")},
    }
    allow_force = bool(force_speaker and (force_speaker in eligible or force_speaker == NARRATOR or (force_speaker in cast and force_speaker not in chain_said)))
    if not allow_force and len(speakers) > 1:
        q["speaker"] = {
            "type": "choice",
            "criteria": speakers,
            "instructions": prompts.get_text("director.speaker_1b"),
        }
    # Lore (director) & toi da 1-2 director_critical modules cho nguoi noi
    for e in pack.get("lore") or []:
        if e.get("activation") == "director":
            q[f"lore__{e['id']}"] = {
                "type": "noul",
                "instructions": prompts.render("director.lore", title=e["title"], preview=e["content"][:120]),
            }
    mod_targets = [force_speaker] if (allow_force and force_speaker in cast) else eligible
    for cid in mod_targets:
        crit = [m for m in cast[cid]["v2"].get("modules", []) if m.get("activation") == "director_critical"][:2]
        for mod in crit:
            q[f"mod__{cid}__{mod['id']}"] = {
                "type": "noul",
                "instructions": prompts.render("director.module", char_name=cast[cid]["name"], when_text=mod.get("when") or mod["content"][:80]),
            }
    st = {
        "boi_canh": state_text(pack, state, identify=True),
        "dien_bien_gan_day": transcript(history, pack, 6, identify=True) or (pack.get("opening") or {}).get("narration", ""),
    }
    if appraisal_req:
        st["ho_so_noi_tam"] = appraisal_req.get("text") or ""
        q.update(appraisal_req["questions"])
    res = dp.ask(st, q)
    a = res["answers"]
    chain_turn_type = (a.get("turn_type") or {}).get("choice", "thoai")
    if allow_force:
        speaker, conf, why = force_speaker, 1.0, force_reason or "phản ứng dây chuyền (Pha 1B)"
        probs = {f"{name_of(pack, force_speaker)} [{force_speaker}]": 1.0}
    elif "speaker" in a:
        sp = a["speaker"]
        speaker = sp.get("choice", NARRATOR)
        if speaker not in speakers:
            speaker = NARRATOR
        conf = float(sp.get("confidence", 0))
        why = "đạo diễn Pha 1B chọn"
        probs = {f"{name_of(pack, k)} [{k}]": v for k, v in (sp.get("probabilities") or {}).items()}
    else:
        speaker, conf, why = NARRATOR, 1.0, "hết nhân vật chưa phát biểu trong nhịp chain"
        probs = {"Người dẫn truyện": 1.0}
    lore_used = [e["id"] for e in (pack.get("lore") or []) if e.get("activation") == "director" and a.get(f"lore__{e['id']}", {}).get("noul", 0) >= 0.5]
    active_mods = [
        k.split("__", 2)[2]
        for k, v in a.items()
        if k.startswith(f"mod__{speaker}__") and v.get("noul", 0) >= MODULE_THRESHOLD
    ]
    th_1b = {k: (f">= {MODULE_THRESHOLD}" if k.startswith("mod__") else ">= 0.50") for k in q if k.startswith(("lore__", "mod__"))}
    eff_1b = {
        "turn_type": TURN_TYPES.get(chain_turn_type, ""),
        **({"speaker": f"{name_of(pack, speaker)} ({why})"} if "speaker" in q else {}),
        **{f"lore__{e['id']}": "Nạp vào Zone 4" if e["id"] in lore_used else "Bỏ qua" for e in (pack.get("lore") or []) if f"lore__{e['id']}" in q},
    }
    for k in q:
        if k.startswith("mod__"):
            mid = k.split("__", 2)[2]
            eff_1b[k] = "Kích hoạt" if (k.startswith(f"mod__{speaker}__") and mid in active_mods) else "Bỏ qua"
    dec_trace_1b = _build_decision_trace("Pha 1B (Phản ứng dây chuyền)", st, q, res, th_1b, eff_1b)
    vibe_key_1b, vibe_lbl_1b, _ = resolve_scene_vibe(state)
    return {
        "turn_source": "npc_chain",
        "channel_type": ch.get("channel_type", "in_person"),
        "speaker": speaker,
        "speaker_name": name_of(pack, speaker),
        "speaker_why": why,
        "speaker_conf": conf,
        "speaker_probs": probs,
        "arriving": [],
        "entering": False,
        "moving_companions": [],
        "user_time_delta": "instant",
        "user_move_to": "stay",
        "owed": list(state.get("owed") or []),
        "addressee": None,
        "address_probs": {},
        "turn_type": chain_turn_type,
        "turn_type_label": TURN_TYPES.get(chain_turn_type, ""),
        "scene_vibe": vibe_key_1b,
        "scene_vibe_label": vibe_lbl_1b,
        "lore": [{"id": e["id"], "title": e["title"], "p": round(a[f"lore__{e['id']}"]["noul"], 2)} for e in (pack.get("lore") or []) if f"lore__{e['id']}" in a],
        "lore_used": lore_used,
        "active_modules": active_mods,
        "decision_trace": dec_trace_1b,
        "appraisal_answers": {k: v for k, v in a.items() if k in (appraisal_req or {}).get("questions", {})},
        "cost": res["cost"],
        "secs": res["secs"],
        "model": res["model"],
    }


def _user_turn_questions(*, appraisal_req, cast, ch, channel_npcs, channel_override, force_speaker, group_mode, history, pack, present, state, user):
    """Player turn (Pha 1A), first half: read the player's line and build the Decision questions.

    Returns the scene dict the second half needs (``q``/``st`` plus every local it reads).
    """
    recent_user = " ".join(m["content"] for m in [m for m in history if m["speaker"] == "user"][-2:])
    last_is_user = bool(history) and history[-1]["speaker"] == "user"
    last_user = history[-1]["content"] if last_is_user else ""
    user_loc = ((state.get("entities") or {}).get("user") or {}).get("location_id") or state.get("dia_diem")
    recent_mentions, _, _ = _resolve_character_mentions(cast, recent_user)
    resolution = resolve_addressees(pack, last_user)
    last_mentions = resolution["mentioned"]
    at_mentions = resolution["explicit"]
    addressed = resolution["addressed"]
    ambiguous_mentions = set(resolution["ambiguous"])
    arriving = [cid for cid in recent_mentions if cid not in present]
    ch_prev_type = ch.get("channel_type", "in_person")
    ents_now = state.get("entities") or {}
    active_remote = (
        [cid for cid in channel_npcs if cid not in present and cid not in arriving]
        if ch_prev_type in ("dm_text", "group_text")
        else [cid for cid in channel_npcs if cid not in present and (ents_now.get(cid) or {}).get("at_door") == user_loc]
    )
    candidates = list(dict.fromkeys(present + active_remote + arriving))
    for cid in at_mentions:
        if cid not in present and cid not in arriving:
            arriving.append(cid)
        if cid not in candidates:
            candidates.append(cid)
    if force_speaker in cast and force_speaker not in candidates:
        candidates.append(force_speaker)
    is_single_chat = (len(cast) == 1)
    sole_cid = next(iter(cast)) if is_single_chat else None
    if is_single_chat and sole_cid not in candidates:
        candidates.append(sole_cid)
    absent = [cid for cid in cast if cid not in present]
    prev_npc = next((m.get("speaker") for m in reversed(history[:-1] if last_is_user else history) if m.get("speaker") in cast), None)

    def _char_hint(cid):
        c = cast[cid]
        al = ", ".join((c.get("aliases") or [])[:3])
        rl = c.get("role_in_world") or ""
        extra = "; ".join(x for x in (f"tên gọi: {al}" if al else "", f"vai trò: {rl}" if rl else "") if x)
        return f" [id: {cid}]" + (f" ({extra})" if extra else "")

    solo_env_mode = (
        not present
        and not active_remote
        and not arriving
        and ch.get("channel_type", "in_person") == "in_person"
        and not _has_remote_signal(last_user)
        and force_speaker not in cast
    )

    speakers = {cid: f"{cast[cid]['name']}{_char_hint(cid)}: {cast[cid]['short']}" for cid in present}
    speakers.update({cid: f"{cast[cid]['name']} (đang chat/nhắn tin từ xa{_char_hint(cid)}): {cast[cid]['short']}" for cid in active_remote})
    speakers.update({cid: f"{cast[cid]['name']} (được nhắc tên hoặc đang tới{_char_hint(cid)}): {cast[cid]['short']}" for cid in arriving})
    speakers[NARRATOR] = "Người dẫn truyện: mô tả cảnh, sự kiện, nhân vật phụ nói, hoặc chưa có nhân vật chính phù hợp"

    locs = state.get("locations") or pack.get("locations") or {}
    user_loc = ((state.get("entities") or {}).get("user") or {}).get("location_id") or state.get("dia_diem")
    cand_locs = rpformat.candidate_locations(locs, user_loc, limit=8)

    q = {}
    is_scene_mode = (group_mode == "scene") and not is_single_chat
    if not solo_env_mode and not is_single_chat and not (is_scene_mode and force_speaker not in cast):
        q["speaker"] = {
            "type": "choice",
            "criteria": speakers,
            "instructions": prompts.render("director.speaker_1a", user=user),
        }
    q["turn_type"] = {"type": "choice", "criteria": TURN_TYPES, "instructions": prompts.get_text("director.turn_type_1a")}
    q["user_time_delta"] = {
        "type": "choice",
        "criteria": rpformat.TIME_DELTA_LABELS,
        "instructions": prompts.render("director.user_time_delta", user=user),
    }
    q["user_move_to"] = {
        "type": "choice",
        "criteria": cand_locs,
        "instructions": prompts.render("director.user_move_to", user=user),
    }
    if last_is_user:
        q["move_status"] = {
            "type": "choice",
            "criteria": MOVE_STATUSES,
            "instructions": prompts.render("director.move_status", user=user),
        }
        q["user_pass_ball"] = {
            "type": "noul",
            "instructions": prompts.render("director.user_pass_ball", user=user),
        }
        q["scene_vibe"] = {
            "type": "choice",
            "criteria": SCENE_VIBE_CRITERIA,
            "instructions": prompts.render("director.scene_vibe", user=user),
        }

    if channel_override in ("in_person", "dm_text", "group_text"):
        pass
    elif not solo_env_mode or _has_remote_signal(last_user):
        q["channel_type"] = {
            "type": "choice",
            "criteria": CHANNEL_TYPES,
            "instructions": prompts.render("director.channel_type", user=user),
        }

    named_candidates = []
    if last_is_user:
        if not solo_env_mode and not is_single_chat:
            targets = {cid: f"{cast[cid]['name']}{_char_hint(cid)}" for cid in candidates}
            targets.update({cid: f"{cast[cid]['name']} [id: {cid}] ({cast[cid]['short']}; chưa có mặt)" for cid in cast if cid not in candidates})
            targets[GROUP] = "Cả nhóm, hoặc không nói riêng với ai cụ thể"
            targets[MINOR_NPC] = "Nhân vật phụ ngoài dàn chính (cô bán hàng, giảng viên, bảo vệ...) hoặc môi trường"
            q["noi_voi"] = {
                "type": "choice",
                "criteria": targets,
                "instructions": prompts.render("director.noi_voi", user=user),
            }

        named_candidates = [cid for cid in last_mentions if cid in candidates] or last_mentions
        if not solo_env_mode and not is_single_chat and (len(present) >= 2 or len(named_candidates) >= 2):
            multi_pool = list(dict.fromkeys([c for c in named_candidates if c in candidates] + present))[:4]
            for cid in multi_pool:
                q[f"addressed__{cid}"] = {
                    "type": "noul",
                    "instructions": prompts.render("director.addressed_multi", user=user, char_name=f"{cast[cid]['name']} [id: {cid}]"),
                }

        if force_speaker in cast:
            hint_target = force_speaker
        elif is_single_chat:
            hint_target = sole_cid
        elif len(named_candidates) == 1:
            hint_target = named_candidates[0]
        elif len(present) == 1:
            hint_target = present[0]
        elif prev_npc in candidates:
            hint_target = prev_npc
        elif len(candidates) == 1:
            hint_target = candidates[0]
        else:
            hint_target = None

        ask_pronoun = (
            not _is_group_address_text(last_user)
            and (
                (not is_pronoun_locked(state, hint_target) or any(not is_pronoun_locked(state, c) for c in named_candidates))
                if hint_target
                else any(not is_pronoun_locked(state, c) for c in candidates)
            )
        )
        if ask_pronoun:
            t_label = cast[hint_target]["name"] if hint_target else "nhân vật đối diện"
            q["user_pronoun_pair"] = {
                "type": "choice",
                "criteria": rpformat.USER_PRONOUN_PAIRS,
                "instructions": prompts.render("director.user_pronoun_pair", target_name=t_label, user=user),
            }

    if not is_single_chat:
        for cid in present:
            q[f"companion__{cid}"] = {
                "type": "noul",
                "instructions": prompts.render("director.companion", user=user, char_name=cast[cid]["name"]),
            }

        for cid in absent:
            q[f"xuat_hien__{cid}"] = {
                "type": "noul",
                "instructions": prompts.render("director.xuat_hien", char_name=cast[cid]["name"], char_short=cast[cid]["short"]),
            }

    for e in pack.get("lore") or []:
        if e.get("activation") == "director":
            q[f"lore__{e['id']}"] = {
                "type": "noul",
                "instructions": prompts.render("director.lore", title=e["title"], preview=e["content"][:120]),
            }

    # Hoi toi da 2 director_critical modules / ung vien (tong tran 6), du bao phu cac NPC trong canh
    crit_budget = 6
    for cid in candidates:
        if crit_budget <= 0:
            break
        per_char = 0
        for mod in cast[cid]["v2"].get("modules", []):
            if mod.get("activation") == "director_critical" and crit_budget > 0 and per_char < 2:
                q[f"mod__{cid}__{mod['id']}"] = {
                    "type": "noul",
                    "instructions": prompts.render("director.module", char_name=cast[cid]["name"], when_text=mod.get("when") or mod["content"][:90]),
                }
                crit_budget -= 1
                per_char += 1

    quiet = {c: n for c in present if (n := (state.get("im_lang") or {}).get(c, 0)) >= 2}
    st = {
        "boi_canh": state_text(pack, state, identify=True),
        "dien_bien_gan_day": transcript(history, pack, 6, identify=True) or (pack.get("opening") or {}).get("narration", ""),
        "da_im_lang": "; ".join(f"{cast[c]['name']}: có mặt {n} lượt chưa nói" for c, n in quiet.items()) or "không ai",
    }
    if prev_npc and prev_npc in cast:
        st["nguoi_vua_noi_luot_truoc"] = f"{cast[prev_npc]['name']} (id: {prev_npc})"
    if last_is_user:
        st["tin_cuoi_cua_nguoi_choi"] = f"{user}: {last_user}"

    if appraisal_req:
        st["ho_so_noi_tam"] = appraisal_req.get("text") or ""
        q.update(appraisal_req["questions"])
    _loc = locals()
    return {k: _loc[k] for k in ('absent', 'active_remote', 'addressed', 'ambiguous_mentions', 'arriving', 'at_mentions', 'c', 'candidates', 'cid', 'e', 'is_scene_mode', 'is_single_chat', 'last_is_user', 'last_user', 'locs', 'named_candidates', 'prev_npc', 'q', 'sole_cid', 'solo_env_mode', 'speakers', 'st') if k in _loc}


def _resolve_user_turn(scene, *, appraisal_req, cast, ch, channel_npcs, channel_override, dp, force_reason, force_speaker, history, pack, present, state, user):
    """Player turn, second half: ask the Decision API and turn its answers into the decision."""
    absent = scene["absent"]
    active_remote = scene["active_remote"]
    addressed = scene["addressed"]
    ambiguous_mentions = scene["ambiguous_mentions"]
    arriving = scene["arriving"]
    at_mentions = scene["at_mentions"]
    if "c" in scene:
        c = scene["c"]
    candidates = scene["candidates"]
    if "cid" in scene:
        cid = scene["cid"]
    if "e" in scene:
        e = scene["e"]
    is_scene_mode = scene["is_scene_mode"]
    is_single_chat = scene["is_single_chat"]
    last_is_user = scene["last_is_user"]
    last_user = scene["last_user"]
    locs = scene["locs"]
    named_candidates = scene["named_candidates"]
    prev_npc = scene["prev_npc"]
    q = scene["q"]
    sole_cid = scene["sole_cid"]
    solo_env_mode = scene["solo_env_mode"]
    speakers = scene["speakers"]
    st = scene["st"]
    res = dp.ask(st, q)
    a = res["answers"]

    seen = [cid for cid in absent if cid not in ambiguous_mentions
            and (cid not in at_mentions or _has_arrival_narration(cast[cid], last_user) or cid == force_speaker)
            and a.get(f"xuat_hien__{cid}", {}).get("noul", 0) >= ARRIVE_THRESHOLD]
    sp = a.get("speaker") or {}
    if is_single_chat:
        speaker, conf, why = (NARRATOR if force_speaker == NARRATOR else sole_cid), 1.0, "đối thoại 1-1"
    elif sp:
        speaker, conf, why = sp.get("choice", NARRATOR), float(sp.get("confidence", 0)), "đạo diễn Pha 1A chọn"
        if speaker not in speakers:
            speaker, conf, why = NARRATOR, 0.0, "đạo diễn trả về người nói không hợp lệ"
    else:
        speaker, conf, why = NARRATOR, 1.0, "người chơi đang ở một mình tương tác môi trường"

    addressee, addr_p, ach, ach_conf = None, {}, None, 0.0
    if is_single_chat:
        addressee = sole_cid if last_is_user else None
    elif "noi_voi" in a:
        addr_p = a["noi_voi"].get("probabilities") or {}
        ach = a["noi_voi"].get("choice")
        ach_conf = float(a["noi_voi"].get("confidence", 0))
        if ach == MINOR_NPC and ach_conf >= ADDRESS_CONF:
            addressee = MINOR_NPC
        elif ach in cast and ach_conf >= ADDRESS_CONF:
            addressee = ach

    if len(addressed) >= 2 and addressee == MINOR_NPC:
        addressee = None
    if addressee in ambiguous_mentions:
        addressee = None
    if speaker in ambiguous_mentions and not force_speaker:
        speaker, why = NARRATOR, "tên được nhắc chưa xác định được nhân vật"

    # Giai cuu @mention truc tiep truoc khi chot kenh va Case #3
    if last_is_user and len(addressed) == 1 and not force_speaker:
        addressee = addressed[0]

    # Chot channel_type (+ Case #12 khong dinh dm_text/group_text + Case #13 goi dien thoai)
    prev_ch_type = ch.get("channel_type", "in_person")
    remote_sig = _has_remote_signal(last_user)
    if channel_override in ("in_person", "dm_text", "group_text"):
        ch_type = channel_override
    else:
        ch_ans = a.get("channel_type") or {}
        ch_choice = ch_ans.get("choice") or prev_ch_type
        ch_conf = float(ch_ans.get("confidence", 0))
        ch_probs = ch_ans.get("probabilities") or {}
        ch_type = ch_choice
        if remote_sig and ch_choice in ("dm_text", "group_text") and (addressee in absent or (addressee is None and speaker in absent)):
            if ch_conf < 0.45 and float(ch_probs.get(ch_choice, 0)) < 0.60:
                ch_type = prev_ch_type
        elif ch_conf < 0.65:
            ch_type = prev_ch_type
        if (prev_ch_type in ("dm_text", "group_text") and last_is_user and not remote_sig
                and not (prev_ch_type == "group_text" and requests_everyone_reply(last_user))):
            if speaker in present or addressee in present or ach in present or ach in (GROUP, MINOR_NPC):
                ch_type = "in_person"

    comm = detect_comm_medium(last_user, ch_type)
    if comm["is_voice_call"] and channel_override == "auto" and ((addressee in absent) or (speaker in absent and not present) or remote_sig):
        ch_type = "dm_text"
    elif (
        channel_override == "auto"
        and remote_sig
        and ch_type == "in_person"
        and addressee in absent
        and addressee not in seen
        and not _has_arrival_narration(cast[addressee], last_user)
    ):
        ch_type = "dm_text"
    comm_medium = "spoken" if (ch_type == "in_person" or comm["is_voice_call"]) else "texting"
    speakerphone = bool(comm["speakerphone"] and ch_type != "in_person")

    # Promote nhan vat vang mat that su duoc dan vao canh / goi @Ten truoc khi chay Case #1
    if ch_type == "in_person" and last_is_user and not remote_sig:
        for cid in absent:
            if cid in seen or cid in ambiguous_mentions:
                continue
            x_p = float(a.get(f"xuat_hien__{cid}", {}).get("noul", 0))
            if (
                (_has_arrival_narration(cast[cid], last_user) and (x_p >= 0.15 or addressee == cid or speaker == cid))
                or (cid not in at_mentions and addressee == cid and ach_conf >= 0.70 and speaker == cid and x_p >= 0.30)
            ):
                seen.append(cid)

    # Case #3: Tuong tac nhan vat phu / moi truong -> ep narrator
    if addressee == MINOR_NPC and not force_speaker:
        speaker, why = NARRATOR, f"{user} đang nói chuyện với nhân vật phụ / môi trường"

    # Case #1: Nhac ten nguoi vang mat o ngoi thu 3 trong phong -> khong keo nham vao addressees
    if ch_type == "in_person" and not remote_sig:
        if addressee in absent and addressee not in seen:
            addressee = None
        if speaker in absent and speaker not in seen and speaker != force_speaker:
            probs = sp.get("probabilities") or {}
            speaker = max(present, key=lambda c: probs.get(c, 0)) if present else NARRATOR
            why = "người nhắc tên ở ngôi thứ 3 không có mặt → giữ người đang có mặt"

    if ch_type == "in_person":
        confirmed_arriving = [c for c in arriving if c in seen]
        if speaker == NARRATOR and confirmed_arriving and last_is_user and addressee != MINOR_NPC:
            probs = sp.get("probabilities") or {}
            speaker = max(confirmed_arriving, key=lambda c: probs.get(c, 0))
            why = f"nhân vật đang bước vào được {user} nói tới (đạo diễn {conf:.2f})"
    new_arr = [c for c in seen if c not in arriving]
    arriving = arriving + new_arr

    # Case #4: Giai ma dai tu quy chieu ("ba kia", "ong do") theo nguoi vua noi
    if addressee is None and last_is_user and _has_deictic_prev_ref(last_user) and prev_npc in present and ach != MINOR_NPC and not force_speaker:
        addressee = prev_npc
        if speaker != prev_npc:
            speaker, why = prev_npc, f"{user} quy chiếu tới người vừa nói ({cast[prev_npc]['name']})"

    if ch_type == "in_person" and speaker == NARRATOR and new_arr and last_is_user and not addressee:
        speaker, why = new_arr[0], "nhân vật vừa xuất hiện"
    if addressee in cast and speaker != addressee:
        speaker, why = addressee, f"{user} đang nói/nhắn trực tiếp với {cast[addressee]['name']} ({ach_conf:.2f})"
    elif addressee is None and not solo_env_mode:
        named_pool = [c for c in candidates if (ch_type != "in_person" or remote_sig or c in present or c in seen)]
        named = [cid for cid in addressed if cid in named_pool] if last_is_user else []
        if named and speaker not in named and conf < 0.6 and why == "đạo diễn Pha 1A chọn" and addr_p.get(GROUP, 0) < 0.5:
            speaker, why = named[0], f"{user} gọi tên (đạo diễn chỉ chắc {conf:.2f})"

    if force_speaker and (force_speaker in cast or force_speaker == NARRATOR):
        speaker, why = force_speaker, force_reason or "chọn lại người nói"

    # Pre-render delta: time & move (#6 plan_only vs moving_now, #8 in_transit, #15 dialogue time)
    td = a.get("user_time_delta") or {}
    user_time_delta = td.get("choice", "instant") if float(td.get("confidence", 0)) >= 0.55 else "instant"
    turn_type_choice = (a.get("turn_type") or {}).get("choice", "thoai")
    if user_time_delta != "instant" and last_is_user and _is_pure_dialogue_time_mention(last_user) and turn_type_choice != "chuyen_canh":
        user_time_delta = "instant"

    explicit_time_override = None
    if last_is_user and user_time_delta == "instant":
        det_clk = _detect_narration_clock(last_user, state.get("clock"), is_opening=(len(history) <= 1))
        if det_clk:
            user_time_delta = "explicit_time"
            explicit_time_override = det_clk

    mv = a.get("user_move_to") or {}
    mv_choice = mv.get("choice", "stay")
    mv_conf = float(mv.get("confidence", 0))
    move_threshold = 0.65 if turn_type_choice == "chuyen_canh" else CONF_HIGH
    user_move_to = mv_choice if (mv_choice != "stay" and mv_conf >= move_threshold) else "stay"

    mstat_ans = a.get("move_status") or {}
    mstat_choice = mstat_ans.get("choice") if float(mstat_ans.get("confidence", 0)) >= 0.55 else (
        "in_transit" if (user_move_to != "stay" and _is_in_transit_text(last_user)) else ("arrived" if user_move_to != "stay" else "stay")
    )
    if user_move_to != "stay":
        if mstat_choice in ("stay", "plan_only") or (last_is_user and _is_plan_only_move(last_user) and mstat_choice != "in_transit"):
            user_move_to = "stay"
            mstat_choice = "plan_only"
        elif mstat_choice == "in_transit" or (last_is_user and _is_in_transit_text(last_user)):
            mstat_choice = "in_transit"
    else:
        mstat_choice = "plan_only" if mstat_choice == "plan_only" else "stay"

    scene_place_hint = None
    location_change = detect_location_change(pack, state, last_user, ch_type) if last_is_user else None
    if location_change:
        user_move_to = location_change["user_move_to"]
        mstat_choice = location_change["move_status"]
        scene_place_hint = location_change["scene_place_hint"]
    elif last_is_user and not (
        mv_conf >= 0.85 and user_move_to in locs
        and mstat_ans.get("choice") in ("arrived", "in_transit")
        and float(mstat_ans.get("confidence", 0)) >= 0.55
        and _supports_known_move(pack, state, last_user, ch_type, user_move_to)
    ):
        user_move_to = "stay"
        mstat_choice = "plan_only" if _LOCATION_PLAN_RE.search(_strip_dialogue_quotes(last_user)) else "stay"

    moving_companions = []
    if user_move_to != "stay" and ch_type == "in_person" and not (last_is_user and _user_moves_alone(last_user)):
        if is_single_chat:
            moving_companions = [sole_cid]
        else:
            moving_companions = [cid for cid in present if a.get(f"companion__{cid}", {}).get("noul", 0) >= 0.55]
            # Neu speaker la mot NPC hien dien va khong bi danh dau o lai, ma ca nhom dang di chuyen cung speaker -> giu dong bo
            if speaker in present and speaker not in moving_companions and len(present) == 1:
                if a.get(f"companion__{speaker}", {}).get("noul", 0) > CONF_LOW:
                    moving_companions.append(speaker)

    # Explicit replies and spontaneous interruptions use separate budgets.
    requested_replies = []
    if is_single_chat:
        owed = []
    elif last_is_user and addressee != MINOR_NPC:
        if ch_type == "in_person":
            valid_pool = list(dict.fromkeys(present + seen))
        elif ch_type == "group_text":
            valid_pool = channel_npcs if prev_ch_type == "group_text" else list(dict.fromkeys(channel_npcs + addressed))
        else:
            target = addressee if addressee in cast else speaker
            valid_pool = [target] if target in cast else channel_npcs[:1]
        named_p = [c for c in addressed if c in valid_pool]
        collective = requests_everyone_reply(last_user) and ch_type != "dm_text"
        if collective:
            merged_multi = present if ch_type == "in_person" else channel_npcs
        elif addressed:
            merged_multi = named_p
        elif _is_group_address_text(last_user):
            merged_multi = []
        else:
            merged_multi = [c for c in valid_pool if c not in ambiguous_mentions and a.get(f"addressed__{c}", {}).get("noul", 0) >= 0.55]
        if (collective or addressed) and ch_type != "dm_text":
            requested_replies = merged_multi
        if ch_type == "group_text" and prev_ch_type == "group_text" and speaker in cast and speaker not in valid_pool and not force_speaker:
            speaker, why = NARRATOR, "nhân vật không ở trong kênh nhóm hiện tại"
        if len(merged_multi) >= 2:
            if not force_speaker and speaker not in merged_multi:
                speaker, why = merged_multi[0], f"{user} giao lời cho nhiều người (đầu tiên: {cast[merged_multi[0]]['name']})"
            owed = [c for c in merged_multi if c != speaker]
        else:
            owed = ([addressee] if addressee in valid_pool and not collective else merged_multi)
            owed = [c for c in owed if c != speaker]
    elif last_is_user:
        owed = []
    else:
        owed = [c for c in state.get("owed", []) if c in cast and c != speaker]
        requested_replies = [c for c in (state.get("requested_replies") or []) if c in cast]

    if is_scene_mode and not (force_speaker and (force_speaker in cast or force_speaker == NARRATOR)):
        if (not solo_env_mode) or seen or arriving or (addressee in cast) or active_remote:
            speaker = SCENE_SPEAKER
            conf = 1.0
            why = force_reason or "chế độ Toàn cảnh (1 lần gọi tất cả nhân vật)"
            owed = []

    if speaker in ambiguous_mentions and not force_speaker:
        speaker, why = NARRATOR, "tên được nhắc chưa xác định được nhân vật"

    lore_used = [
        e["id"] for e in (pack.get("lore") or [])
        if e.get("activation") == "director" and a.get(f"lore__{e['id']}", {}).get("noul", 0) >= 0.5
    ]
    scene_modules = {}
    if speaker == SCENE_SPEAKER:
        for cid in candidates:
            mids = [
                k.split("__", 2)[2]
                for k, v in a.items()
                if k.startswith(f"mod__{cid}__") and v.get("noul", 0) >= MODULE_THRESHOLD
            ]
            if mids:
                scene_modules[cid] = mids
        active_mods = list(dict.fromkeys(mid for mids in scene_modules.values() for mid in mids))
    else:
        active_mods = [
            k.split("__", 2)[2]
            for k, v in a.items()
            if k.startswith(f"mod__{speaker}__") and v.get("noul", 0) >= MODULE_THRESHOLD
        ]

    # Case #20 & #21: Khong hoc xưng hô khi nói cả nhóm + Phat hien pha xưng hô đã khóa
    is_group_addr = bool(
        addressee in (GROUP, MINOR_NPC)
        or ach in (GROUP, MINOR_NPC)
        or addr_p.get(GROUP, 0) >= 0.45
        or (last_is_user and _is_group_address_text(last_user))
    )
    up_ans = a.get("user_pronoun_pair") or {}
    up_choice = up_ans.get("choice", "unclear")
    up_conf = float(up_ans.get("confidence", 0))
    if addressee in cast:
        lock_target = addressee
    elif not is_group_addr and speaker in cast and (len(present) == 1 or speaker in named_candidates or addr_p.get(GROUP, 0) < 0.5):
        lock_target = speaker
    else:
        lock_target = None
    det_pair = rpformat.detect_user_pronoun_pair(last_user, pack, lock_target) if (last_is_user and lock_target and not is_group_addr) else None
    eff_pair = det_pair or (up_choice if (up_choice != "unclear" and up_conf >= 0.55) else None)
    pronoun_break = None
    if not is_group_addr and lock_target and not is_pronoun_locked(state, lock_target) and eff_pair:
        locked_pair, locked_target = eff_pair, lock_target
        eff_conf = 1.0 if det_pair else round(up_conf, 2)
    else:
        locked_pair, locked_target = None, None
        eff_conf = round(up_conf, 2) if up_ans else 0
        if not is_group_addr and lock_target and is_pronoun_locked(state, lock_target) and det_pair:
            u2c_edge = (((state.get("relationships") or {}).get("edges") or {}).get("user") or {}).get(lock_target) or {}
            u2c_dflt = u2c_edge.get("default") or {}
            recip_chk = rpformat.infer_reciprocal(det_pair, rpformat.gender_of(pack, "user"), rpformat.gender_of(pack, lock_target))
            if recip_chk:
                cand_u = recip_chk[0]
                if (u2c_dflt.get("self"), u2c_dflt.get("call")) != (cand_u.get("self"), cand_u.get("call")):
                    pronoun_break = det_pair

    # Case #28: user_pass_ball
    upb_p = float((a.get("user_pass_ball") or {}).get("noul", 0))
    user_pass_ball = bool(last_is_user and (upb_p >= 0.65 or _is_short_passive_turn(last_user)))

    # Scene Vibe (Pre-Render 8 trang thai kich tinh)
    # A mood read elsewhere does not follow the player into a new place.
    cur_vibe, _, _ = resolve_scene_vibe(state, ((state.get("entities") or {}).get("user") or {}).get("location_id"))
    sv_ans = a.get("scene_vibe") or {}
    sv_choice = sv_ans.get("choice")
    base_vibe = sv_choice if (sv_choice in SCENE_VIBES and float(sv_ans.get("confidence", 0)) >= 0.50) else cur_vibe
    eff_vibe = _detect_vibe_override(last_user, base_vibe) if last_is_user else base_vibe
    eff_vibe_label = SCENE_VIBES[eff_vibe]

    th_1a = {
        "channel_type": "conf >= 0.65",
        "noi_voi": f"conf >= {ADDRESS_CONF}",
        "user_time_delta": "conf >= 0.55",
        "user_move_to": f"conf >= {move_threshold}",
        "move_status": "conf >= 0.55",
        "scene_vibe": "conf >= 0.50 / regex cường độ",
        "user_pass_ball": ">= 0.65 / ngắn thụ động",
        "user_pronoun_pair": "Regex / conf >= 0.55",
    }
    eff_1a = {
        "speaker": f"{name_of(pack, speaker)} ({why})",
        "turn_type": TURN_TYPES.get(turn_type_choice, ""),
        "user_time_delta": user_time_delta,
        "explicit_time_override": explicit_time_override,
        "user_move_to": user_move_to,
        "scene_place_hint": scene_place_hint,
        "move_status": mstat_choice,
        "scene_vibe": f"{eff_vibe_label} ({eff_vibe})",
        "user_pass_ball": "Bỏ qua mo_dien_bien_moi ở Gate" if user_pass_ball else "Bình thường",
        "channel_type": f"{ch_type} ({comm_medium})",
        "noi_voi": "Nhân vật phụ / môi trường" if addressee == MINOR_NPC else (name_of(pack, addressee) if addressee else "Chưa chốt riêng"),
        "user_pronoun_pair": (
            f"Khóa {locked_pair} cho {name_of(pack, locked_target)}" if locked_pair
            else (f"Phát hiện bẻ xưng hô ({pronoun_break}) — giữ lock gốc" if pronoun_break
                  else ("Bỏ qua (nói cả nhóm)" if is_group_addr else ("Đã khóa sẵn / unclear" if "user_pronoun_pair" in q else "")))
        ),
    }
    for k in q:
        if k.startswith("companion__"):
            cid = k.split("__", 1)[1]
            th_1a[k] = ">= 0.55"
            eff_1a[k] = "Đi cùng" if cid in moving_companions else "Ở lại"
        elif k.startswith("addressed__"):
            cid = k.split("__", 1)[1]
            th_1a[k] = ">= 0.55"
            eff_1a[k] = "Có giao lời" if (cid == speaker or cid in owed) else "Không"
        elif k.startswith("xuat_hien__"):
            cid = k.split("__", 1)[1]
            th_1a[k] = f">= {ARRIVE_THRESHOLD}"
            eff_1a[k] = "Bước vào cảnh" if cid in seen else "Chưa tới"
        elif k.startswith("lore__"):
            eid = k.split("__", 1)[1]
            th_1a[k] = ">= 0.50"
            eff_1a[k] = "Nạp vào Zone 4" if eid in lore_used else "Bỏ qua"
        elif k.startswith("mod__"):
            _, m_cid, mid = k.split("__", 2)
            th_1a[k] = f">= {MODULE_THRESHOLD}"
            mod_on = (mid in scene_modules.get(m_cid, ())) if speaker == SCENE_SPEAKER else (m_cid == speaker and mid in active_mods)
            eff_1a[k] = "Kích hoạt" if mod_on else "Bỏ qua"
    dec_trace_1a = _build_decision_trace("Pha 1A (Đạo diễn & Phân tích Input)", st, q, res, th_1a, eff_1a)

    return {
        "turn_source": "user",
        "appraisal_answers": {k: v for k, v in a.items() if k in (appraisal_req or {}).get("questions", {})},
        "group_mode": "scene" if speaker == SCENE_SPEAKER else "single",
        "channel_type": ch_type,
        "comm_medium": comm_medium,
        "speakerphone": speakerphone,
        "speaker": speaker,
        "speaker_name": name_of(pack, speaker),
        "speaker_why": why,
        "speaker_conf": conf,
        "speaker_probs": {f"{name_of(pack, k)} [{k}]": v for k, v in (sp.get("probabilities") or {}).items()} if sp else {f"{name_of(pack, speaker)} [{speaker}]": 1.0},
        "arriving": arriving,
        "seen_physical": seen,
        "entering": ((speaker in arriving and speaker in seen) or (speaker == SCENE_SPEAKER and bool(seen))) and ch_type == "in_person" and (speaker not in present),
        "scene_modules": scene_modules,
        "moving_companions": moving_companions,
        "user_time_delta": user_time_delta,
        "explicit_time_override": explicit_time_override,
        "user_move_to": user_move_to,
        "scene_place_hint": scene_place_hint,
        "move_status": mstat_choice,
        "user_move_conf": round(mv_conf, 2),
        "owed": owed,
        "requested_replies": requested_replies,
        "ambiguous_mentions": sorted(ambiguous_mentions),
        "addressee": addressee,
        "is_group_address": is_group_addr,
        "pronoun_break": pronoun_break,
        "user_pass_ball": user_pass_ball,
        "address_probs": {
            ("nhân vật phụ" if k == MINOR_NPC else ("cả nhóm" if k == GROUP else f"{name_of(pack, k)} [{k}]")): round(v, 2)
            for k, v in addr_p.items()
        },
        "turn_type": turn_type_choice,
        "turn_type_label": TURN_TYPES.get(turn_type_choice, ""),
        "scene_vibe": eff_vibe,
        "scene_vibe_label": eff_vibe_label,
        "lore": [
            {"id": e["id"], "title": e["title"], "p": round(a[f"lore__{e['id']}"]["noul"], 2)}
            for e in (pack.get("lore") or []) if f"lore__{e['id']}" in a
        ],
        "lore_used": lore_used,
        "active_modules": active_mods,
        "user_pronoun_pair": locked_pair,
        "user_pronoun_conf": eff_conf,
        "pronoun_lock_target": locked_target,
        "decision_trace": dec_trace_1a,
        "cost": res["cost"],
        "secs": res["secs"],
        "model": res["model"],
    }
