"""Logic as director: one script per player turn for how the world answers it.

The Logic call (Stage 1) already reads the player's message for facts: channel, targets, movement,
time. With the director on, the same call also returns ``direction``:

- ``world``  : what changes on its own because of this turn (someone sets off to the player, a
               mood or a bond shifts, something happens around the scene, someone walks out
               without a word);
- ``script`` : the scene that follows, beat by beat. Each beat says who acts, where, over which
               channel (face to face, a phone call, a text), to whom, with a one-line acting note,
               and where they go afterwards. One character may take several beats. A beat away
               from the player is a cut: the camera goes there and the player does not witness it.

Example (prison session): the boss tells the secretary to have the corridor guard bring a prisoner
up. Script: the secretary answers him, calls the guard; the guard answers on the phone and hangs
up; the guard walks into cell A1 and calls a prisoner out; the prisoner reacts; both set off.

The model only picks kinds, ids and channels. The engine replays the script against the world
before anyone speaks and drops what cannot happen: someone acting on news that never reached
them, someone in two places, a face-to-face line to someone who is not there, a muted character.
Knowledge spreads beat by beat: everyone present hears a face-to-face beat, the other end hears a
call or a text. Moves happen when their beat plays (walk to ``at`` before, ``then_go`` after), so
a beat that never plays (the chain was stopped) leaves no trace. Without a valid script the turn
runs exactly as before.

Flow in ``v3_pipeline``: ``parse`` -> ``apply_world`` (before Stage 2) -> ``cast_script`` (after
the responder; picks the speaker, queues the rest, ``store`` keeps it) -> each beat: ``enter_beat``
before the writer, ``beat_events`` + ``exit_beat`` at commit; chain turns ``take_beat`` the next one.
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
VIA_STATE = {"call": "voice_call", "text": "remote_dm"}

_PAYLOAD_LINE = (
    "Payload có thêm: cast_state {id:{one_liner, location_id, mood, rel_to_user:{level,trust,friction} (0-100), silent_turns, muted}}, "
    "open_plans (kế hoạch người chơi biết), max_beats, moods (giá trị mood hợp lệ).\n"
)
_WORLD_TYPES = (
    "type WorldChange =\n"
    "  | { kind: 'arrive'; actor: CharId; why: string }                       // người ở nơi khác lên đường tới chỗ người chơi\n"
    "  | { kind: 'leave'; actor: CharId; to: LocId | null; why: string }      // người có mặt lặng lẽ bỏ đi (không có beat)\n"
    "  | { kind: 'mood'; actor: CharId; mood: string; why: string }           // mood ∈ moods\n"
    "  | { kind: 'bond'; actor: CharId; toward: CharId; axis: 'level' | 'trust' | 'friction'; dir: 'up' | 'down'; why: string }\n"
    "  | { kind: 'happening'; text: string };                                // chuyện xảy ra quanh chỗ người chơi\n"
)
_BEAT_TYPE = (
    "interface Beat {\n"
    "  actor: CharId;\n"
    "  at: LocId;              // nơi nhịp này diễn ra; khác chỗ actor đang đứng = actor đi tới đó trước\n"
    "  via: 'in_person' | 'call' | 'text';  // nói trực tiếp | gọi điện | nhắn tin\n"
    "  to: CharId[];           // người nhận ('user' là người chơi); in_person: người actor hướng tới\n"
    "  mode: 'speak' | 'act';  // act = chỉ hành động/biểu cảm, không nói thành lời\n"
    "  note: string;           // ý đồ diễn: làm gì, thái độ gì, vì sao\n"
    "  then_go: LocId | null;  // diễn xong thì đi đâu (null = ở lại)\n"
    "  with: CharId[];         // ai đi cùng khi then_go (phải đang ở 'at')\n"
    "}\n"
)
_SCRIPT_RULES = (
    "D1 nhân quả: không ai hành động theo tin họ chưa nhận được. Người nghe được lượt này (có mặt, hoặc cùng kênh nhắn/gọi) biết ngay; "
    "người khác chỉ biết khi một beat trước đó tới được họ: beat in_person thì mọi người đang ở 'at' đều nghe, beat call/text thì người trong 'to' nhận. "
    "Một người không thể ở hai nơi; muốn đổi chỗ thì đặt 'at' mới (actor tự đi tới) hoặc then_go.\n"
    "D2 kịch bản: viết đủ các nhịp mà lời/lệnh của người chơi tất yếu kéo theo NGAY (trong vài phút), đúng thứ tự xảy ra. "
    "Người nhận lệnh thì bắt tay làm luôn trong kịch bản: nghe máy, đáp, cúp máy, đi tới chỗ cần tới, gọi người cần gọi; "
    "người bị gọi thì phản ứng. Một nhân vật được lên tiếng nhiều lần, liền nhau cũng được. "
    "Lệnh để người thi hành tự chọn (chọn một người, một món) thì bạn chọn thay họ theo one_liner/mood/vị trí, rồi diễn bước họ làm. "
    "Dẫn/áp giải ai thì phải có beat actor tới chỗ người đó (at = nơi người đó đang ở) và gọi họ, beat người đó phản ứng, "
    "rồi then_go kèm with=[người đó]. "
    "Việc mất nhiều thời gian (đi xa, áp giải sang khu khác) thì kết beat bằng then_go, không diễn cảnh tới nơi. "
    "Lượt bình thường thì 1 beat; chỉ kéo dài khi có chuỗi việc thật sự phải diễn ra. Tối đa max_beats. "
    "Kịch bản chỉ dừng khi (a) mọi người được giao việc đã bắt tay làm và kết quả trực tiếp đầu tiên đã hiện ra, "
    "hoặc (b) bước tiếp theo cần người chơi quyết. Người thi hành mới nói 'sẽ làm' mà chưa làm là CHƯA xong: diễn tiếp bước họ làm. "
    "Không diễn hộ người chơi. "
    "Mẫu chuỗi truyền lệnh (chỉ là khung, id lấy từ payload): người nhận lệnh đáp người chơi → gọi/nhắn người thi hành ở nơi khác → "
    "người thi hành nghe máy, đáp, cúp máy → người thi hành tới chỗ đối tượng (at mới), gọi đối tượng → đối tượng phản ứng, then_go cùng người thi hành.\n"
    "D3 beat đầu tiên: người nhận trực tiếp trong target_ids (kể cả qua tin nhắn/cuộc gọi) LUÔN có beat, thường đứng đầu; "
    "người được trích dẫn trả lời (R10) đứng đầu. Người chỉ nghe thấy mà không có lý do → không cho beat "
    "(engine gộp họ thành 1 dòng phản ứng xám). Không chọn người muted=true. "
    "player_feedback mức 1-2 về một nhân vật → đừng để họ dẫn beat nếu không bị gọi thẳng.\n"
    "D4 kênh: in_person thì 'to' phải đang ở 'at' (người chơi chỉ khi người chơi ở 'at'); người cùng phòng chỉ THẤY người chơi bấm điện thoại "
    "thì phản ứng với việc thấy, không biết nội dung. Beat diễn ở nơi người chơi không có mặt là cảnh cắt: người chơi không chứng kiến.\n"
    "D5 note: một câu tiếng Việt ≤ 25 từ cho Writer: mục đích, thái độ, điều cần làm hoặc tránh. Không viết sẵn lời thoại, "
    "không dùng ngoặc kép, chỉ dựa trên điều actor đó biết lúc ấy.\n"
)
_WORLD_RULE = (
    "D6 world: chỉ đổi vì điều vừa xảy ra hoặc đã có sẵn (mood, quan hệ, open_plans, giờ giấc); không lý do rõ → []. "
    "arrive cho người vắng mặt được gọi tới/có hẹn (người đó có beat ở chỗ cũ thì đặt then_go thay vì arrive). "
    "mood/bond chỉ khi lượt này chạm rõ vào nhân vật đó; bond.toward là người tác động, thường 'user'. Mỗi người tối đa 1 mood, 1 bond."
)

DIRECTOR_SECTION = (
    "\n\n# ĐẠO DIỄN (trường `direction`)\n"
    "Phân tích xong thì bạn còn là ĐẠO DIỄN: viết KỊCH BẢN cho những gì xảy ra ngay sau lượt này, như phân cảnh phim. "
    "Engine thi hành mọi hệ quả, Writer viết chữ cho từng nhịp; bạn chỉ dựng khung.\n"
    + _PAYLOAD_LINE
    + "```ts\n"
    "interface Stage1Result { /* …các trường ở trên… */ direction: Direction; }\n"
    "interface Direction {\n"
    "  world: WorldChange[];   // thế giới tự đổi vì lượt này; phần lớn lượt là []\n"
    "  script: Beat[];         // các nhịp nối nhau theo thứ tự; [] nếu không ai có lý do đáp\n"
    "}\n"
    + _WORLD_TYPES + _BEAT_TYPE
    + "```\n"
    + _SCRIPT_RULES + _WORLD_RULE
)

# Script off: Logic still changes the world, the responder picks who speaks as before.
WORLD_ONLY_SECTION = (
    "\n\n# ĐẠO DIỄN (trường `direction`)\n"
    "Phân tích xong thì bạn còn quyết định thế giới tự đổi gì vì lượt này. Engine thi hành; ai lên tiếng do engine chọn, bạn không xếp.\n"
    + _PAYLOAD_LINE.replace(", max_beats", "")
    + "```ts\n"
    "interface Stage1Result { /* …các trường ở trên… */ direction: Direction; }\n"
    "interface Direction { world: WorldChange[]; }  // phần lớn lượt là []\n"
    + _WORLD_TYPES.replace(" (không có beat)", "")
    + "```\n"
    + _WORLD_RULE.replace(" (người đó có beat ở chỗ cũ thì đặt then_go thay vì arrive)", "")
)

DIRECTOR_STEP = (
    "\n7. Đạo diễn: thế giới tự đổi gì (D6)? Lượt này kéo theo chuỗi việc nào, ai làm gì, ở đâu, qua kênh nào, "
    "tin truyền tới ai theo thứ tự nào (D1-D4)? Kiểm tra từng beat: actor đã biết chưa, đang ở đâu. Rồi kiểm lại mọi id trước khi xuất."
)
WORLD_ONLY_STEP = "\n7. Đạo diễn: thế giới tự đổi gì (D6)? Rồi kiểm lại mọi id trước khi xuất."


def system_prompt(base: str, *, script: bool = True) -> str:
    """The Logic prompt with the director section (role, output field, rules, one more thinking step).

    ``script=False`` keeps only the world changes: no beats, the responder picks the speaker."""
    return (
        base.replace("Bạn là hàm `analyze(payload) -> Stage1Result`", "Bạn là hàm `analyze(payload) -> Stage1Result` kiêm đạo diễn cảnh", 1)
        + (DIRECTOR_SECTION + DIRECTOR_STEP if script else WORLD_ONLY_SECTION + WORLD_ONLY_STEP)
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


def _loc_name(state: dict, lid: str | None) -> str:
    return str(((state.get("locations") or {}).get(lid) or {}).get("name") or lid or "")


def _loc_of(state: dict, cid: str) -> str | None:
    return ((state.get("entities") or {}).get(cid) or {}).get("location_id")


def _muted(state: dict) -> set[str]:
    return {c for c in (state.get("director_muted") or []) if isinstance(c, str)}


def payload_extras(pack: dict, state: dict, *, script: bool = True) -> dict[str, Any]:
    """Extra Logic payload for directing: where everyone is, public traits, mood, bond, plans.

    Only what the player-scoped Logic may see: card one-liners (no secrets), the player's own plans.
    """
    entities = state.get("entities") or {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    muted = _muted(state)
    cast_state: dict[str, dict] = {}
    for cid, card in _chars(pack).items():
        ent = entities.get(cid) or {}
        rel = (edges.get(cid) or {}).get("user") or {}
        cast_state[cid] = {
            "one_liner": _clean(((card or {}).get("core") or {}).get("one_liner"), 140),
            "location_id": ent.get("location_id"),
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
    out = {"cast_state": cast_state, "open_plans": plans, "moods": list(pools.MOOD_POOL)}
    if script:
        out["max_beats"] = pools.DIRECTOR_MAX_BEATS
    return out


# --------------------------------------------------------------------------- parse


def parse(raw: Any, pack: dict, state: dict, stage1: dict) -> dict | None:
    """Check the model's ``direction`` for shape and ids. ``None`` when there is none.

    Causality (who knows what, who is where) is checked later by ``cast_script``, once the world
    changes are applied. ``dropped`` lists every rejected pick, for X-Ray.
    """
    if not isinstance(raw, dict):
        return None
    chars = _chars(pack)
    locations = state.get("locations") or {}
    scene_loc = _scene_loc(state, stage1)
    present = set(presence.co_located_npcs(pack, state, scene_loc))
    dropped: list[str] = []

    world: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in raw.get("world") or []:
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
            else:
                world.append({"kind": kind, "text": text})
            continue
        actor = item.get("actor")
        if actor not in chars:
            dropped.append(f"world: {kind} với actor lạ '{actor}'")
            continue
        if (kind, actor) in seen:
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
            world.append({"kind": kind, "actor": actor, "to": to if to in locations and to != scene_loc else None, "why": why})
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
        seen.add((kind, actor))

    script: list[dict] = []
    for item in raw.get("script") or raw.get("beats") or []:
        if len(script) >= pools.DIRECTOR_MAX_BEATS:
            break
        if not isinstance(item, dict):
            continue
        actor = item.get("actor")
        if actor not in chars:
            dropped.append(f"beat: actor lạ '{actor}'")
            continue
        at = item.get("at")
        at = at if at in locations else _loc_of(state, actor)
        via = item.get("via") if item.get("via") in pools.BEAT_VIA else "in_person"
        raw_to = item.get("to")
        raw_to = [raw_to] if isinstance(raw_to, str) else (raw_to if isinstance(raw_to, list) else [])
        to = [t for t in dict.fromkeys(raw_to) if (t == "user" or t in chars) and t != actor]
        go = item.get("then_go")
        script.append({
            "actor": actor, "at": at, "via": via, "to": to,
            "mode": item.get("mode") if item.get("mode") in pools.BEAT_MODES else "speak",
            "note": _clean(item.get("note"), NOTE_MAX),
            "then_go": go if go in locations else None,
            "with": [c for c in dict.fromkeys(item.get("with") or []) if c in chars and c != actor] if go in locations else [],
        })
    return {"world": world, "script": script, "dropped": dropped}


# --------------------------------------------------------------------------- world


def _scene_loc(state: dict, stage1: dict) -> str | None:
    return stage1.get("scene_location_id") or _loc_of(state, "user")


def _sync_channel(pack: dict, state: dict) -> None:
    ch = state.setdefault("active_channel", {"channel_type": "in_person", "participants": ["user"]})
    if ch.get("channel_type", "in_person") == "in_person":
        ch["participants"] = ["user"] + presence.co_located_npcs(pack, state, _loc_of(state, "user"))


def apply_world(pack: dict, state: dict, plan: dict, stage1: dict) -> dict:
    """Apply the plan's world changes before Stage 2.

    An arrival whose actor has a beat elsewhere in the script waits for it: it becomes that actor's
    last ``then_go``, so they answer the text where they are, then walk up. A leave of someone with
    a beat works the same way.

    Returns ``{"applied": [...], "arrived_now": [...], "happenings": [events]}``.
    """
    out: dict[str, Any] = {"applied": [], "arrived_now": [], "happenings": []}
    if not plan:
        return out
    entities = state.get("entities") or {}
    locations = state.get("locations") or {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    scene_loc = _scene_loc(state, stage1)
    clock = copy.deepcopy(state.get("clock") or {})
    duration = int(stage1.get("duration_minutes") or 0)
    arrive_spec = pools.WORLD_CHANGE_POOL["arrive"]["effects"]
    last_beat = {b["actor"]: b for b in plan.get("script") or []}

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
            witnesses = presence.present_entities_at(pack, state, scene_loc) if scene_loc else []
            ev = {
                "kind": "director_event", "actor_id": NARRATOR, "delivery_state": "public_room",
                "text": f"*{w['text']}*", "witnesses": list(dict.fromkeys(["user", *witnesses])), "observers": [],
                "location_id": scene_loc, "clock": copy.deepcopy(clock), "source": "director",
            }
            out["happenings"].append(ev)
            out["applied"].append(dict(w))
        elif kind in ("arrive", "leave"):
            dest = scene_loc if kind == "arrive" else w.get("to")
            if kind == "arrive" and (not dest or dest not in locations):
                continue
            if actor in last_beat and not last_beat[actor].get("then_go") and last_beat[actor]["at"] != dest:
                if dest:
                    last_beat[actor]["then_go"] = dest
                    out["applied"].append({**w, "after_beat": True})
                    continue
            travel = spatial.travel_time(locations, _loc_of(state, actor), dest) if dest else None
            travel = int(arrive_spec["unknown_travel_min"]) if travel is None else max(1, int(travel))
            now = kind == "leave" or travel <= max(int(arrive_spec["arrive_now_max_min"]), duration)
            move = {
                "actor_id": actor,
                "transition": ("arrive_known" if now else "depart_in_transit") if dest else "depart_unspecified",
                "to_location_id": dest, "reason": w.get("why") or "", "source": "director",
            }
            _, applied, _ = location_tracker.apply_tracked_movements(pack, state, [move], clock=clock)
            if applied:
                if kind == "arrive" and now:
                    out["arrived_now"].append(actor)
                out["applied"].append({**w, "travel_min": travel, "now": now})
    if out["arrived_now"] or any(a["kind"] == "leave" and not a.get("after_beat") for a in out["applied"]):
        _sync_channel(pack, state)
    return out


# --------------------------------------------------------------------------- script


def _engine_beat(state: dict, cid: str, stage1: dict, reason: str) -> dict:
    """A beat the engine adds itself: the forced speaker or a direct addressee the script left out."""
    loc = _loc_of(state, cid)
    user_loc = _loc_of(state, "user")
    last = next((ev for ev in reversed(stage1.get("events") or []) if cid in (ev.get("witnesses") or [])), {})
    remote = last.get("delivery_state")
    via = "in_person" if loc == user_loc and remote not in ("remote_dm", "voice_call", "video_call") else (
        "call" if remote in ("voice_call", "video_call", "speakerphone_call") else "text"
    )
    return {"actor": cid, "at": loc, "via": via, "to": ["user"], "mode": "speak", "note": "",
            "then_go": None, "with": [], "engine": reason}


def cast_script(pack: dict, state: dict, reaction: dict, plan: dict, stage1: dict, *,
                force: str | None = None, arrived_now: list[str] | None = None) -> dict:
    """Replay the script against the world; the beats that can happen pick the speaker and queue.

    Two engine rules stand above the script: a forced speaker (quoted reply, /say) goes first, and
    whoever the player addressed directly gets a beat. Returns the (new) reaction; ``plan["script"]``
    keeps only the beats that passed, ``plan["dropped"]`` says why the others did not.
    """
    if not plan:
        return reaction
    chars = _chars(pack)
    muted = _muted(state)
    locations = state.get("locations") or {}
    user_loc = _loc_of(state, "user")
    pos = {cid: _loc_of(state, cid) for cid in chars}
    pos["user"] = user_loc
    in_transit = {cid for cid, e in (state.get("entities") or {}).items() if (e or {}).get("presence_mode") == "in_transit"}
    now_max = int(pools.WORLD_CHANGE_POOL["arrive"]["effects"]["arrive_now_max_min"])

    def far(a: str | None, b: str | None) -> bool:
        """A walk longer than a scene beat: whoever starts it is on the road, not there yet."""
        if a == b:
            return False
        travel = spatial.travel_time(locations, a, b)
        return travel is None or travel > now_max
    knows = set(reaction.get("eligible") or []) | set(arrived_now or [])
    knows |= {o for ev in stage1.get("events") or [] for o in ev.get("observers") or [] if o in chars}
    if force in chars:
        knows.add(force)

    script = list(plan.get("script") or [])
    if script:
        planned = {b["actor"] for b in script}
        addressed = [
            r["id"] for r in sorted(reaction.get("participant_roles") or [], key=lambda r: r.get("priority", 9))
            if r.get("role") == "direct_addressee" and r.get("id") in knows and r["id"] not in planned and r["id"] != force
        ]
        script = [_engine_beat(state, cid, stage1, "direct_addressee") for cid in addressed] + script
    if force in chars and (not script or script[0]["actor"] != force):
        own = next((i for i, b in enumerate(script) if b["actor"] == force), None)
        script = ([script.pop(own)] if own is not None else [_engine_beat(state, force, stage1, "forced")]) + script

    kept: list[dict] = []
    for b in script:
        if len(kept) >= pools.DIRECTOR_MAX_BEATS:
            break
        actor, at = b["actor"], b["at"]
        why = None
        if actor in muted and actor != force:
            why = "bị /mute"
        elif actor not in knows:
            why = "chưa nhận được tin"
        elif at not in locations:
            why = "không rõ ở đâu"
        elif actor in in_transit:
            why = "đang trên đường"
        elif far(pos.get(actor), at):
            why = f"còn xa {_loc_name(state, at)}, chưa tới kịp"
        if why is None and b["via"] == "in_person":
            away = {pos.get(t) for t in b["to"] if pos.get(t) != at}
            if len(away) == 1 and None not in away and not far(pos.get(actor), next(iter(away))):
                # Face to face with someone a few steps away (in the cell, not the corridor): walk there.
                at = next(iter(away))
                b = {**b, "at": at}
            here = {c for c, loc in pos.items() if loc == at}
            if any(t not in here for t in b["to"]):
                b = {**b, "to": [t for t in b["to"] if t in here]}
        if why is None and b["via"] != "in_person" and not b["to"]:
            why = "gọi/nhắn mà không có người nhận"
        if why:
            plan.setdefault("dropped", []).append(f"beat {len(kept) + 1}: {actor} @ {at}: {why}")
            continue
        pos[actor] = at
        if b["via"] == "in_person":
            knows |= {c for c, loc in pos.items() if loc == at and c in chars}
        else:
            knows |= {t for t in b["to"] if t in chars}
        if b.get("then_go"):
            b = {**b, "with": [c for c in b.get("with") or [] if pos.get(c) == at and c not in in_transit]}
            gone = far(at, b["then_go"])
            for c in [actor, *b["with"]]:
                pos[c] = b["then_go"]
                if gone:
                    in_transit.add(c)
        kept.append(b)
    plan["script"] = kept
    if not kept:
        return reaction

    out = dict(reaction)
    first = kept[0]["actor"]
    queue = [
        {"id": b["actor"], "role": "director_beat", "beat": i,
         "reason": f"kịch bản {i + 1}/{len(kept)}: {b['note'] or b['via']}"}
        for i, b in enumerate(kept) if i > 0
    ]
    out.update({"speaker": first, "action": "reply", "reason": "forced" if first == force else "director",
                "queue": queue, "deferred_audience": [], "collective_all": False})
    status = {q["id"]: "queued" for q in queue}
    status[first] = "selected"
    debug = []
    for row in reaction.get("candidates_debug") or []:
        new = dict(row)
        if row.get("id") in status:
            new["status"] = status[row["id"]]
            if row.get("id") != force:
                new["reason"] = "đạo diễn"
        elif row.get("status") in ("selected", "queued"):
            new["status"] = "skipped"
        debug.append(new)
    out["candidates_debug"] = debug
    return out


def store(state: dict, plan: dict) -> dict | None:
    """Keep the script on the turn queue; the first beat is played now and returned."""
    script = copy.deepcopy(plan.get("script") or [])
    if not script:
        return None
    q = state.setdefault("v3_turn_queue", {})
    q["director"] = {"script": script, "next": 1}
    q["scripted"] = True
    return dict(script[0], index=0)


def take_beat(state: dict, cid: str | None) -> dict | None:
    """The next beat of the script if it belongs to ``cid``; the pointer moves past it."""
    director = (state.get("v3_turn_queue") or {}).get("director") or {}
    script, nxt = director.get("script") or [], int(director.get("next") or 0)
    if not cid or nxt >= len(script) or script[nxt].get("actor") != cid:
        return None
    director["next"] = nxt + 1
    return dict(script[nxt], index=nxt)


def enter_beat(pack: dict, state: dict, beat: dict | None) -> list[dict]:
    """Before the writer: an actor whose beat happens somewhere else walks there first."""
    if not beat or _loc_of(state, beat["actor"]) == beat["at"]:
        return []
    move = {"actor_id": beat["actor"], "transition": "arrive_known", "to_location_id": beat["at"],
            "reason": "", "source": "director"}
    _, applied, _ = location_tracker.apply_tracked_movements(pack, state, [move], clock=state.get("clock"))
    if applied:
        _sync_channel(pack, state)
    return applied


def exit_beat(pack: dict, state: dict, beat: dict | None, *, already_moved: list[dict] | None = None) -> list[dict]:
    """At commit: the beat's ``then_go`` (with companions), unless the reply already moved the actor."""
    if not beat or not beat.get("then_go"):
        return []
    if any(m.get("actor_id") == beat["actor"] for m in already_moved or []):
        return []
    locations = state.get("locations") or {}
    now_max = int(pools.WORLD_CHANGE_POOL["arrive"]["effects"]["arrive_now_max_min"])
    moves = []
    for cid in [beat["actor"], *(beat.get("with") or [])]:
        if _loc_of(state, cid) == beat["then_go"]:
            continue
        travel = spatial.travel_time(locations, _loc_of(state, cid), beat["then_go"])
        moves.append({"actor_id": cid, "to_location_id": beat["then_go"], "reason": "", "source": "director",
                      "transition": "arrive_known" if travel is not None and travel <= now_max else "depart_in_transit"})
    if not moves:
        return []
    _, applied, _ = location_tracker.apply_tracked_movements(pack, state, moves, clock=state.get("clock"))
    if applied:
        _sync_channel(pack, state)
    return applied


def beat_events(pack: dict, state: dict, speaker: str, text: str, beat: dict | None, *, clock: dict | None = None) -> list[dict] | None:
    """A call or a text beat is delivered by the engine, not guessed from the prose: the other end
    gets it; people beside the actor hear their side of a call, or only see them typing a text.
    ``None`` for face-to-face beats."""
    if not beat or beat.get("via") not in VIA_STATE or beat.get("actor") != speaker:
        return None
    state_id = VIA_STATE[beat["via"]]
    loc = _loc_of(state, speaker)
    beside = [c for c in presence.present_entities_at(pack, state, loc) if c != speaker]
    spec = pools.INTERACTION_STATE_POOL.get(state_id) or {}
    to = list(beat.get("to") or [])
    return [{
        "actor_id": speaker, "kind": spec.get("legacy_kind") or "dialogue", "delivery_state": state_id,
        "text": str(text or "").strip(), "location_id": loc,
        "sub_zone": ((state.get("entities") or {}).get(speaker) or {}).get("sub_zone", "main_area"),
        "clock": copy.deepcopy(clock or state.get("clock") or {}),
        "witnesses": list(dict.fromkeys([speaker, *to, *(beside if beat["via"] == "call" else [])])),
        "observers": [] if beat["via"] == "call" else [c for c in beside if c not in to],
        "target_ids": to, **({"target_id": to[0]} if len(to) == 1 else {}), "source": "director",
    }]


def writer_note(pack: dict, state: dict, speaker: str | None, beat: dict | None, happenings: list[dict] | None = None) -> str:
    """The acting note for the speaker: what just happened around them, then their beat."""
    lines: list[str] = []
    for ev in happenings or []:
        if speaker in (ev.get("witnesses") or []):
            lines.append(f"Vừa xảy ra quanh đó: {str(ev.get('text') or '').strip('*')}")
    if beat:
        to = [t for t in beat.get("to") or []]
        names = ", ".join(_name(pack, t) for t in to)
        if beat["at"] != _loc_of(state, "user"):
            lines.append(f"Cảnh ở {_loc_name(state, beat['at'])}; người chơi không có mặt, không nghe thấy cảnh này.")
        if beat["via"] == "call":
            lines.append(f"{_name(pack, speaker)} đang nói chuyện điện thoại với {names}: chỉ viết phía {_name(pack, speaker)}, người kia ở đầu dây bên kia.")
        elif beat["via"] == "text":
            lines.append(f"{_name(pack, speaker)} nhắn tin cho {names}: viết hành động gõ tin và nội dung tin nhắn.")
        elif names:
            lines.append(f"Hướng tới {names}.")
        if beat.get("mode") == "act":
            lines.append("Lượt này chỉ hành động/biểu cảm, không nói thành lời.")
        if beat.get("note"):
            lines.append(f"Ý đồ: {beat['note']}")
        if beat.get("then_go"):
            who = ", ".join(_name(pack, c) for c in beat.get("with") or [])
            lines.append(f"Kết beat: rời đi tới {_loc_name(state, beat['then_go'])}{f' cùng {who}' if who else ''}.")
    return " ".join(line if line.endswith((".", "!", "?", "…")) else line + "." for line in lines)


def merge_notes(*notes: str | None) -> str:
    return "\n- ".join(n.strip() for n in notes if n and n.strip())[:900]


def public_meta(plan: dict | None, world_result: dict | None) -> dict | None:
    """What X-Ray shows: the script that passed, the world changes applied, what was dropped."""
    if not plan:
        return None
    return {
        "world": plan.get("world") or [],
        "script": plan.get("script") or [],
        "applied": (world_result or {}).get("applied") or [],
        "dropped": plan.get("dropped") or [],
    }
