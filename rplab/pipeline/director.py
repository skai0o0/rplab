"""Logic as director: one plan per player turn for how the world answers.

The Logic call (Stage 1) already reads the player's message for facts: channel, targets, movement,
time. With the director on, the same call also returns ``direction``:

- ``world``  : what the world changes on its own because of this turn (someone arrives or leaves,
               a mood or a bond shifts, something happens around the scene);
- ``beats``  : who speaks or acts next, in order, each with a one-line acting note;
- ``camera`` : stay with the player, or cut to another place after the beats (a scene the player
               does not witness).

The model only picks kinds and ids (``pools.WORLD_CHANGE_POOL``); this module validates every
pick against the simulation and the engine applies the effects (travel time, step sizes, who
witnesses what). An invalid pick is dropped and logged, never repaired by guessing. Without a
valid plan the turn runs exactly as before, so the director is an upgrade, not a dependency.

Flow inside ``v3_pipeline.route_v3_turn`` (player turns):
``parse`` -> ``apply_world`` (before Stage 2) -> ``apply_beats`` (after the responder) ->
``store``; NPC chain turns take their beat back with ``take_beat``; ``release_moves`` runs at
commit so a character who leaves says their line first; ``flush_held_moves`` at the next player turn.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from rplab.domains import location_tracker, pools, presence, spatial
from rplab.epistemic import memory

NARRATOR = "nguoi_dan_truyen"
_WS_RE = re.compile(r"\s+")
NOTE_MAX = 220
WHY_MAX = 160

DIRECTOR_SECTION = (
    "\n\n# ĐẠO DIỄN (trường `direction`)\n"
    "Phân tích xong thì bạn còn là ĐẠO DIỄN của cảnh: quyết định thế giới đáp lại lượt này ra sao. "
    "Engine thi hành mọi hệ quả, Writer viết chữ; bạn chỉ dựng khung.\n"
    "Payload có thêm: cast_state {id:{one_liner, mood, rel_to_user:{level,trust,friction} (0-100), silent_turns, muted}}, "
    "open_plans (kế hoạch người chơi biết), chain_room (số nhân vật tối đa được lên tiếng nối sau người đầu tiên), "
    "moods (giá trị mood hợp lệ).\n"
    "```ts\n"
    "interface Stage1Result { /* …các trường ở trên… */ direction: Direction; }\n"
    "interface Direction {\n"
    "  world: WorldChange[];   // thế giới tự đổi vì lượt này; phần lớn lượt là []\n"
    "  beats: Beat[];          // ai lên tiếng/hành động, theo thứ tự; [] nếu không ai có lý do đáp\n"
    "  camera: { shot: 'stay' | 'cut'; location: LocId | null; focus: CharId | null; why: string };\n"
    "}\n"
    "type WorldChange =\n"
    "  | { kind: 'arrive'; actor: CharId; why: string }                       // người đang vắng mặt tìm tới chỗ người chơi\n"
    "  | { kind: 'leave'; actor: CharId; to: LocId | null; why: string }      // người đang có mặt bỏ đi\n"
    "  | { kind: 'mood'; actor: CharId; mood: string; why: string }           // mood ∈ moods\n"
    "  | { kind: 'bond'; actor: CharId; toward: CharId; axis: 'level' | 'trust' | 'friction'; dir: 'up' | 'down'; why: string }\n"
    "  | { kind: 'happening'; text: string };                                // chuyện xảy ra quanh chỗ người chơi\n"
    "interface Beat {\n"
    "  actor: CharId;\n"
    "  mode: 'speak' | 'act';  // act = chỉ hành động/biểu cảm, không nói thành lời\n"
    "  toward: CharId;         // 'user' hoặc id nhân vật mà actor hướng tới\n"
    "  note: string;           // ý đồ diễn: làm gì, thái độ gì, vì sao\n"
    "}\n"
    "```\n"
    "D1 nhân quả: thế giới chỉ đổi vì điều vừa xảy ra hoặc điều đã có sẵn (mood, quan hệ, open_plans, giờ giấc). "
    "Không ai phản ứng với điều họ không nghe/thấy. Không có lý do rõ → world=[].\n"
    "D2 arrive chỉ cho người vắng mặt có lý do tìm tới (được gọi/nhắn bảo tới, có hẹn tới giờ, nghe thấy động từ chỗ sát bên); "
    "engine tự tính đường đi, ở xa thì họ tới muộn. leave chỉ cho người có mặt có lý do rời đi; to=null nếu không rõ đi đâu; "
    "người leave mà có beat thì diễn xong beat rồi mới đi. Không ghi lại di chuyển người chơi đã tự viết (đã có ở location_updates).\n"
    "D3 mood/bond chỉ khi lượt này chạm rõ vào nhân vật đó (bị trêu quá đà, được bênh, bị từ chối, được khen trúng chỗ). "
    "bond.toward là người tác động, thường là 'user'. Mỗi nhân vật tối đa 1 mood và 1 bond.\n"
    "D4 beats: người nhận trực tiếp trong target_ids (kể cả qua tin nhắn/cuộc gọi, kể cả khi họ ở nơi khác) LUÔN có beat, "
    "thường đứng đầu; người được trích dẫn trả lời (R10) đứng đầu. Mặc định 1 beat. Thêm beat chỉ khi mỗi người thêm có lý do riêng "
    "(được hỏi chung, đang cãi nhau, bị nhắc thẳng tới, vừa thấy điều lạ), tối đa chain_room+1 beat. "
    "Người chỉ nghe thấy mà không có lý do → không cho beat (engine gộp họ thành 1 dòng phản ứng xám). "
    "actor phải nghe được lượt này (có mặt, hoặc cùng kênh nhắn/gọi), hoặc thấy được nó (người cùng phòng thấy người chơi bấm điện thoại "
    "chỉ phản ứng với việc thấy, không biết nội dung), hoặc vừa arrive; không chọn người muted=true; "
    "không xếp cùng một người 2 beat liền nhau. player_feedback mức 1-2 về một nhân vật → đừng để họ dẫn beat nếu không bị gọi thẳng.\n"
    "D5 note: một câu tiếng Việt ≤ 25 từ cho Writer: mục đích, thái độ, điều cần làm hoặc tránh. Không viết sẵn lời thoại, "
    "không dùng ngoặc kép, chỉ dựa trên điều actor đó biết.\n"
    "D6 camera: mặc định {shot:'stay', location:null, focus:null}. 'cut' chỉ khi lượt này gây ra chuyện đáng xem ở NƠI KHÁC "
    "mà người chơi không thấy: người vừa bỏ đi làm gì tiếp, người ở nơi khác vừa nhận tin nhắn/cuộc gọi trong lượt này, "
    "một kế hoạch tới giờ ở nơi khác. location ∈ known_locations, khác chỗ người chơi; focus là người đang ở location đó "
    "(hoặc vừa leave tới đó). Cảnh cắt diễn SAU các beat. Đang giữa một khoảnh khắc riêng tư/căng thẳng → không cut."
)

DIRECTOR_STEP = (
    "\n7. Đạo diễn: thế giới có tự đổi gì không (D1-D3)? Ai lên tiếng theo thứ tự nào, ý đồ gì (D4-D5)? "
    "Camera ở lại hay cắt (D6)? Rồi kiểm tra lại mọi id trước khi xuất."
)


def system_prompt(base: str) -> str:
    """The Logic prompt with the director section (role, output field, rules, one more thinking step)."""
    return (
        base.replace("Bạn là hàm `analyze(payload) -> Stage1Result`", "Bạn là hàm `analyze(payload) -> Stage1Result` kiêm đạo diễn cảnh", 1)
        + DIRECTOR_SECTION
        + DIRECTOR_STEP
    )


def _clean(value: Any, limit: int) -> str:
    text = _WS_RE.sub(" ", str(value or "")).strip().strip('"“”')
    return text[:limit].rstrip()


def _chars(pack: dict) -> dict:
    return pack.get("characters") or {}


def _name(pack: dict, cid: str | None) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str(((_chars(pack).get(cid) or {}).get("meta") or {}).get("name") or cid or "")


def _loc_of(state: dict, cid: str) -> str | None:
    return ((state.get("entities") or {}).get(cid) or {}).get("location_id")


def payload_extras(pack: dict, state: dict, *, chain_max: int = 2) -> dict[str, Any]:
    """Extra Logic payload for directing: public traits, mood, bond to the player, silence, plans.

    Only what the player-scoped Logic may see: card one-liners (no secrets), the player's own plans.
    """
    entities = state.get("entities") or {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    muted = {c for c in (state.get("director_muted") or []) if isinstance(c, str)}
    cast_state: dict[str, dict] = {}
    for cid, card in _chars(pack).items():
        ent = entities.get(cid) or {}
        rel = (edges.get(cid) or {}).get("user") or {}
        cast_state[cid] = {
            "one_liner": _clean(((card or {}).get("core") or {}).get("one_liner"), 140),
            "mood": ent.get("mood") or "normal",
            "rel_to_user": {a: int(rel.get(a, 50)) for a in pools.PSYCHOLOGY_AXES},
            "silent_turns": int(ent.get("silence_turns") or 0),
            "muted": cid in muted,
        }
    plans = []
    for item in memory.active_agenda_for_viewers(state, ["user"])[:4]:
        plans.append({
            "text": _clean(item.get("text"), 160),
            "place_id": item.get("place_id"),
            "with": list(item.get("with_actors") or []),
            "due_clock": item.get("due_clock"),
        })
    return {
        "cast_state": cast_state,
        "open_plans": plans,
        "chain_room": max(0, int(chain_max)),
        "moods": list(pools.MOOD_POOL),
    }


# --------------------------------------------------------------------------- parse


def parse(raw: Any, pack: dict, state: dict, stage1: dict, *, chain_max: int = 2) -> dict | None:
    """Validate the model's ``direction`` against the world. ``None`` when there is none.

    Drops every pick that names an unknown id, breaks presence (an absent character cannot leave,
    a present one cannot arrive) or breaks the camera rules; ``dropped`` lists why, for X-Ray.
    """
    if not isinstance(raw, dict):
        return None
    chars = _chars(pack)
    locations = state.get("locations") or {}
    user_loc = _loc_of(state, "user")
    scene_loc = stage1.get("scene_location_id") or user_loc
    present = set(presence.co_located_npcs(pack, state, scene_loc))
    dropped: list[str] = []

    world: list[dict] = []
    seen_kind_actor: set[tuple[str, str]] = set()
    for item in (raw.get("world") or [])[: pools.DIRECTOR_MAX_WORLD_CHANGES * 2]:
        if len(world) >= pools.DIRECTOR_MAX_WORLD_CHANGES:
            break
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        if kind not in pools.WORLD_CHANGE_POOL:
            dropped.append(f"world: kind lạ '{kind}'")
            continue
        why = _clean(item.get("why"), WHY_MAX)
        if kind == "happening":
            text = _clean(item.get("text"), pools.WORLD_CHANGE_POOL["happening"]["effects"]["max_chars"])
            if len(text) < 4:
                dropped.append("world: happening rỗng")
                continue
            world.append({"kind": kind, "text": text})
            continue
        actor = item.get("actor")
        if actor not in chars:
            dropped.append(f"world: {kind} với actor lạ '{actor}'")
            continue
        if (kind, actor) in seen_kind_actor:
            continue
        if kind == "arrive":
            ent = (state.get("entities") or {}).get(actor) or {}
            if actor in present or ent.get("presence_mode") == "in_transit":
                dropped.append(f"world: arrive {actor} đang có mặt/đang trên đường")
                continue
            world.append({"kind": kind, "actor": actor, "why": why})
        elif kind == "leave":
            if actor not in present:
                dropped.append(f"world: leave {actor} không có mặt")
                continue
            to = item.get("to")
            to = to if isinstance(to, str) and to in locations and to != scene_loc else None
            world.append({"kind": kind, "actor": actor, "to": to, "why": why})
        elif kind == "mood":
            mood = str(item.get("mood") or "")
            if mood not in pools.MOOD_POOL:
                dropped.append(f"world: mood lạ '{mood}'")
                continue
            world.append({"kind": kind, "actor": actor, "mood": mood, "why": why})
        elif kind == "bond":
            toward = item.get("toward") or "user"
            axis, direction = item.get("axis"), item.get("dir")
            if (toward != "user" and toward not in chars) or toward == actor or axis not in pools.PSYCHOLOGY_AXES or direction not in ("up", "down"):
                dropped.append(f"world: bond {actor} không hợp lệ")
                continue
            world.append({"kind": kind, "actor": actor, "toward": toward, "axis": axis, "dir": direction, "why": why})
        seen_kind_actor.add((kind, actor))

    beats: list[dict] = []
    for item in raw.get("beats") or []:
        if not isinstance(item, dict):
            continue
        actor = item.get("actor")
        if actor not in chars:
            dropped.append(f"beat: actor lạ '{actor}'")
            continue
        if beats and beats[-1]["actor"] == actor:
            continue
        mode = item.get("mode") if item.get("mode") in pools.BEAT_MODES else "speak"
        toward = item.get("toward")
        toward = toward if (toward == "user" or toward in chars) and toward != actor else "user"
        beats.append({"actor": actor, "mode": mode, "toward": toward, "note": _clean(item.get("note"), NOTE_MAX)})
        if len(beats) >= min(pools.DIRECTOR_MAX_BEATS, max(0, int(chain_max)) + 1):
            break

    camera = {"shot": "stay", "location": None, "focus": None, "why": ""}
    cam = raw.get("camera") if isinstance(raw.get("camera"), dict) else {}
    if cam.get("shot") == "cut":
        loc, focus = cam.get("location"), cam.get("focus")
        leaving_to = {w["actor"]: w.get("to") for w in world if w["kind"] == "leave"}
        focus_there = focus in chars and (_loc_of(state, focus) == loc or leaving_to.get(focus) == loc)
        if loc not in locations or loc == scene_loc:
            dropped.append(f"camera: cut tới '{loc}' không hợp lệ")
        elif not focus_there:
            dropped.append(f"camera: focus '{focus}' không ở '{loc}'")
        else:
            camera = {"shot": "cut", "location": loc, "focus": focus, "why": _clean(cam.get("why"), WHY_MAX)}

    return {"world": world, "beats": beats, "camera": camera, "dropped": dropped}


# --------------------------------------------------------------------------- world


def _scene_loc(state: dict, stage1: dict) -> str | None:
    return stage1.get("scene_location_id") or _loc_of(state, "user")


def apply_world(pack: dict, state: dict, plan: dict, stage1: dict) -> dict:
    """Apply the plan's world changes before Stage 2.

    A move whose actor still has a turn to play is held (``exits``): a leaver walks out after their
    own beat, an arrival sets off after their last turn where they are. ``release_moves`` lets them
    go at commit; ``flush_held_moves`` at the next player turn if the chain stopped early.

    Returns ``{"applied": [...], "arrived_now": [...], "happenings": [events], "exits": {cid: move}}``.
    """
    out: dict[str, Any] = {"applied": [], "arrived_now": [], "happenings": [], "exits": {}}
    if not plan:
        return out
    entities = state.get("entities") or {}
    locations = state.get("locations") or {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    scene_loc = _scene_loc(state, stage1)
    clock = copy.deepcopy(state.get("clock") or {})
    beat_actors = {b["actor"] for b in plan.get("beats") or []}
    cam = plan.get("camera") or {}
    cut_focus = cam.get("focus") if cam.get("shot") == "cut" else None
    heard = {
        w for ev in stage1.get("events") or [] if ev.get("delivery_state") != "inner_thought"
        for w in ev.get("witnesses") or []
    }
    duration = int(stage1.get("duration_minutes") or 0)
    arrive_spec = pools.WORLD_CHANGE_POOL["arrive"]["effects"]

    for w in plan.get("world") or []:
        kind, actor = w["kind"], w.get("actor")
        if kind == "mood":
            ent = entities.get(actor)
            if isinstance(ent, dict) and ent.get("mood") != w["mood"]:
                out["applied"].append({**w, "before": ent.get("mood")})
                ent["mood"] = w["mood"]
        elif kind == "bond":
            edge = (edges.get(actor) or {}).get(w["toward"])
            if not isinstance(edge, dict):
                continue
            step = int(pools.WORLD_CHANGE_POOL["bond"]["effects"]["step"]) * (1 if w["dir"] == "up" else -1)
            before = int(edge.get(w["axis"], 50))
            edge[w["axis"]] = max(0, min(100, before + step))
            out["applied"].append({**w, "before": before, "after": edge[w["axis"]]})
        elif kind == "happening":
            witnesses = presence.present_entities_at(pack, state, scene_loc) if scene_loc else ["user"]
            ev = {
                "kind": "director_event",
                "actor_id": NARRATOR,
                "delivery_state": "public_room",
                "text": f"*{w['text']}*",
                "witnesses": list(dict.fromkeys(["user", *witnesses])),
                "observers": [],
                "location_id": scene_loc,
                "clock": copy.deepcopy(clock),
                "source": "director",
            }
            out["happenings"].append(ev)
            out["applied"].append(dict(w))
        elif kind == "arrive":
            if not scene_loc or scene_loc not in locations:
                continue
            travel = spatial.travel_time(locations, _loc_of(state, actor), scene_loc)
            travel = int(arrive_spec["unknown_travel_min"]) if travel is None else max(1, int(travel))
            now = travel <= max(int(arrive_spec["arrive_now_max_min"]), duration)
            move = {
                "actor_id": actor,
                "transition": "arrive_known" if now else "depart_in_transit",
                "to_location_id": scene_loc,
                "reason": w.get("why") or "",
                "source": "director",
            }
            # Someone with a turn still to play where they are (a reply to this message they got
            # remotely, or the cut) sets off after it: answering a text from the canteen, then
            # walking up. A beat for someone who did not hear the turn is played on arrival.
            if actor in heard or actor == cut_focus:
                out["exits"][actor] = {**move, "release": "after_last_turn",
                                       "transition": "arrive_known" if travel <= int(arrive_spec["arrive_now_max_min"]) else "depart_in_transit"}
                out["applied"].append({**w, "travel_min": travel, "now": False, "after_beat": True})
                continue
            _, applied, _ = location_tracker.apply_tracked_movements(pack, state, [move], clock=clock)
            if applied:
                if now:
                    out["arrived_now"].append(actor)
                out["applied"].append({**w, "travel_min": travel, "now": now})
        elif kind == "leave":
            move = {
                "actor_id": actor,
                "transition": "arrive_known" if w.get("to") else "depart_unspecified",
                "to_location_id": w.get("to"),
                "reason": w.get("why") or "",
                "source": "director",
            }
            if actor in beat_actors:
                out["exits"][actor] = {**move, "release": "after_beat"}
                out["applied"].append({**w, "after_beat": True})
            else:
                _, applied, _ = location_tracker.apply_tracked_movements(pack, state, [move], clock=clock)
                if applied:
                    out["applied"].append({**w, "after_beat": False})
    if out["arrived_now"] or any(a["kind"] == "leave" and not a.get("after_beat") for a in out["applied"]):
        ch = state.setdefault("active_channel", {"channel_type": "in_person", "participants": ["user"]})
        if ch.get("channel_type", "in_person") == "in_person":
            ch["participants"] = ["user"] + presence.co_located_npcs(pack, state, _loc_of(state, "user"))
    return out


# --------------------------------------------------------------------------- beats


def apply_beats(pack: dict, state: dict, reaction: dict, plan: dict, *, force: str | None = None,
                arrived_now: list[str] | None = None, observers: list[str] | None = None,
                chain_max: int = 2) -> dict:
    """Let the plan's beats pick the speaker and the follow-up queue. Returns the (new) reaction.

    Who may act stays the engine's call: a beat actor must have heard the turn (eligible: not left
    behind, not muted), have seen it (an observer, e.g. someone watching the player text), or have
    just arrived. Two engine rules stand above the plan: a forced speaker (quoted reply, /say)
    goes first, and whoever the player addressed directly always gets a beat. Without one valid
    beat the responder's own choice stands.
    """
    if not plan:
        return reaction
    chars = _chars(pack)
    muted = {c for c in (state.get("director_muted") or []) if isinstance(c, str)}
    eligible = [c for c in (reaction.get("eligible") or []) if c not in muted]
    here_now = set(presence.co_located_npcs(pack, state))
    eligible += [c for c in (arrived_now or []) if c in here_now and c not in eligible and c not in muted]
    eligible += [c for c in (observers or []) if c in chars and c in here_now and c not in eligible and c not in muted]
    beats = [b for b in plan.get("beats") or [] if b["actor"] in eligible or b["actor"] == force]
    if beats:
        planned = {b["actor"] for b in beats}
        addressed = [
            r["id"] for r in sorted(reaction.get("participant_roles") or [], key=lambda r: r.get("priority", 9))
            if r.get("role") == "direct_addressee" and r.get("id") in eligible and r["id"] not in planned and r["id"] != force
        ]
        beats = [{"actor": cid, "mode": "speak", "toward": "user", "note": "", "engine": "direct_addressee"} for cid in addressed] + beats
        beats = beats[: max(1, min(pools.DIRECTOR_MAX_BEATS, int(chain_max) + 1))]
    plan["beats"] = beats + [b for b in plan.get("beats") or [] if b not in beats and b["actor"] not in {x["actor"] for x in beats}]
    plan["beats_used"] = [b["actor"] for b in beats]
    cam = plan.get("camera") or {}
    cut = cam.get("shot") == "cut" and cam.get("focus") in chars and cam.get("focus") not in muted
    if not beats and not cut:
        return reaction

    out = dict(reaction)
    order = [b["actor"] for b in beats]
    if force in chars:
        first = force
    elif order:
        first = order[0]
    else:
        first = reaction.get("speaker")
    if first not in chars:
        # Nobody may answer here (no witnesses); the cut alone is not enough to start a chain.
        return reaction
    queue: list[dict] = []
    for b in beats:
        if b["actor"] == first or any(q["id"] == b["actor"] for q in queue):
            continue
        queue.append({
            "id": b["actor"], "role": "director_beat", "toward": b["toward"], "mode": b["mode"], "note": b["note"],
            "reason": f"đạo diễn: {b['note']}" if b["note"] else "đạo diễn xếp lượt",
        })
    if cut:
        # The focus may be someone who just spoke and walked out: the camera follows them.
        queue.append({
            "id": cam["focus"], "role": "director_cut", "scene_location_id": cam["location"],
            "note": cam.get("why") or "", "reason": f"đạo diễn cắt cảnh: {cam.get('why') or cam['location']}",
        })
    out.update({
        "speaker": first,
        "action": "reply",
        "reason": "forced" if first == force else "director",
        "queue": queue,
        "deferred_audience": [],
        "collective_all": False,
    })
    status = {first: "selected", **{q["id"]: "queued" for q in queue}}
    debug = []
    for row in reaction.get("candidates_debug") or []:
        new = dict(row)
        if row.get("id") in status:
            new["status"] = status[row["id"]]
            new["reason"] = "đạo diễn" if row.get("id") != force else row.get("reason")
        elif row.get("status") in ("selected", "queued"):
            new["status"] = "skipped"
        debug.append(new)
    out["candidates_debug"] = debug
    return out


def store(state: dict, plan: dict, world_result: dict, reaction: dict) -> None:
    """Keep each queued beat's note, target and place on the turn queue for the NPC chain turns."""
    q = state.setdefault("v3_turn_queue", {})
    beats: dict[str, dict] = {}
    queued = {item.get("id") for item in reaction.get("queue") or [] if item.get("role") == "director_beat"}
    for b in plan.get("beats") or []:
        if b["actor"] in queued:
            beats.setdefault(b["actor"], {"note": b["note"], "toward": b["toward"], "mode": b["mode"]})
    cut = next((
        {"id": item["id"], "note": item.get("note") or "", "toward": None, "mode": "speak",
         "scene_location_id": item["scene_location_id"], "cut": True}
        for item in reaction.get("queue") or [] if item.get("role") == "director_cut"
    ), None)
    q["director"] = {"beats": beats, "cut": cut, "exits": copy.deepcopy(world_result.get("exits") or {})}


def take_beat(state: dict, cid: str | None) -> dict | None:
    """The queued beat of ``cid``, removed so a later turn of the same character does not replay it."""
    director = (state.get("v3_turn_queue") or {}).get("director") or {}
    if not cid:
        return None
    beat = (director.get("beats") or {}).pop(cid, None)
    if beat is None and isinstance(director.get("cut"), dict) and director["cut"].get("id") == cid:
        beat = director.pop("cut")
    return dict(beat) if isinstance(beat, dict) else None


def writer_note(pack: dict, speaker: str | None, beat: dict | None, happenings: list[dict] | None = None) -> str:
    """The acting note for the speaker: what the scene just did around them, then their beat."""
    lines: list[str] = []
    for ev in happenings or []:
        if speaker in (ev.get("witnesses") or []):
            lines.append(f"Vừa xảy ra quanh đó: {str(ev.get('text') or '').strip('*')}")
    if beat:
        if beat.get("cut"):
            lines.append(f"Cảnh cắt sang chỗ {_name(pack, speaker)}, người chơi không có mặt và không nghe thấy cảnh này.")
        if beat.get("mode") == "act":
            lines.append("Lượt này chỉ hành động/biểu cảm, không nói thành lời.")
        toward = beat.get("toward")
        if toward and toward != "user":
            lines.append(f"Hướng tới {_name(pack, toward)}.")
        if beat.get("note"):
            lines.append(f"Ý đồ: {beat['note']}")
    return " ".join(lines)


def merge_notes(*notes: str | None) -> str:
    return "\n- ".join(n.strip() for n in notes if n and n.strip())[:600]


# --------------------------------------------------------------------------- commit


def _apply_moves(pack: dict, state: dict, moves: list[dict]) -> list[dict]:
    clean = [{k: v for k, v in m.items() if k != "release"} for m in moves]
    _, applied, _ = location_tracker.apply_tracked_movements(pack, state, clean, clock=state.get("clock"))
    if applied:
        ch = state.setdefault("active_channel", {"channel_type": "in_person", "participants": ["user"]})
        if ch.get("channel_type", "in_person") == "in_person":
            ch["participants"] = ["user"] + presence.co_located_npcs(pack, state, _loc_of(state, "user"))
    return applied


def release_moves(pack: dict, state: dict, speaker: str, *, was_cut: bool = False,
                  already_moved: list[dict] | None = None) -> list[dict]:
    """At commit: let a held move go once its actor has played the turn it waited for."""
    director = (state.get("v3_turn_queue") or {}).get("director") or {}
    held = director.get("exits") or {}
    move = held.get(speaker)
    if not move:
        return []
    if move.get("release") == "after_beat":
        if was_cut:
            return []
    else:
        cut = director.get("cut") if isinstance(director.get("cut"), dict) else {}
        if speaker in (director.get("beats") or {}) or cut.get("id") == speaker:
            return []
    held.pop(speaker, None)
    if any(m.get("actor_id") == speaker for m in already_moved or []):
        return []  # the reply itself already moved them
    return _apply_moves(pack, state, [move])


def flush_held_moves(pack: dict, state: dict) -> list[dict]:
    """A new player turn: moves still held (the chain stopped early) happen now, so no line is left hanging."""
    director = (state.get("v3_turn_queue") or {}).get("director") or {}
    held = director.pop("exits", None) or {}
    return _apply_moves(pack, state, list(held.values())) if held else []


def public_meta(plan: dict | None, world_result: dict | None) -> dict | None:
    """What X-Ray shows: the validated plan, what the engine applied, what it dropped."""
    if not plan:
        return None
    return {
        "world": plan.get("world") or [],
        "beats": plan.get("beats") or [],
        "beats_used": plan.get("beats_used") or [],
        "camera": plan.get("camera") or {},
        "applied": (world_result or {}).get("applied") or [],
        "dropped": plan.get("dropped") or [],
    }
