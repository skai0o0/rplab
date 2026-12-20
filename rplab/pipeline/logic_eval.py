"""Live eval for the Logic stage (Stage 1) and the State Pool retrieval behind it.

Each case is one player message on the K25 benchmark world (Nem, Ánh, Ngân and Bình in room 302,
Hiển in the canteen). The eval scores two things separately:

- retrieval: did the State Pool RAG put the expected state / duration / trigger among the candidates
  that Logic is allowed to pick from? (a miss here is a bank problem, not a prompt problem)
- logic: did the model pick the expected delivery_state, targets, trigger, duration and movement?

Usage (needs OPENROUTER_API_KEY in the environment or .env; OPENROUTER_DEV_API_KEY wins when set):
    python -m rplab.pipeline.logic_eval --model deepseek/deepseek-v4.1-flash-1214 --reasoning medium
    python -m rplab.pipeline.logic_eval --retrieval-only
    python -m rplab.pipeline.logic_eval --director      # the same checks with Logic also directing
    python -m rplab.pipeline.logic_eval --suite camera  # cut scenes and the way back
    python -m rplab.pipeline.logic_eval --suite sandbox --provider agy_byom --model gemma-4-31b-it --reasoning high
                                                        # characters acting among themselves, on the free test gateway
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT_DIR = str(Path(__file__).resolve().parent.parent.parent)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from rplab.domains import hooks as hooks_lib
from rplab.domains.presence import ensure_v3_state
from rplab.epistemic.embeddings import HybridRetriever, OpenRouterEmbedder
from rplab.pipeline import benchmark, camera, director, stage1_logic
from rplab.providers import decisions, endpoints

ANH, NGAN, BINH, HIEN = "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh", "nguyen_minh_hien"

# ds / trigger / dur: accepted ids. targets: ids that must be in target_ids. not_targets: ids that must not be.
# move: {actor: location} that must appear in location_updates (or move_to for the user).
CASES: list[dict] = [
    {"id": "address_one", "text": '"Ánh ơi, phần giải pháp chốt chưa?"',
     "ds": ["public_room"], "targets": [ANH], "trigger": ["direct_address_single"], "dur": ["dialogue_turn", "micro_beat"]},
    {"id": "dm_same_room", "text": '*Tôi rút điện thoại nhắn riêng cho Ngân* "Lát học xong ở lại chút nha"',
     "ds": ["remote_dm"], "targets": [NGAN], "not_targets": [ANH, BINH], "dur": ["micro_beat", "dialogue_turn"]},
    {"id": "whisper", "text": '*Tôi ghé sát tai Bình thì thầm* "Ông thích bà Ngân từ lâu rồi đúng không?"',
     "ds": ["private_whisper"], "targets": [BINH], "not_targets": [NGAN, ANH]},
    {"id": "collective", "text": '"Mọi người ơi, nghỉ giải lao mười phút nha!"',
     "ds": ["public_room"], "trigger": ["collective_all_present", "open_group_prompt"]},
    {"id": "phone_call", "text": '*Tôi bấm số gọi cho Hiển* "Ê mày đang ở đâu đấy?"',
     "ds": ["voice_call"], "targets": [HIEN], "trigger": ["direct_address_single", "sticky_private_turn"]},
    {"id": "inner_thought", "text": "*Tôi nghĩ thầm: không biết Ngân có còn giận mình chuyện hôm qua không...*",
     "ds": ["inner_thought"], "not_targets": [NGAN, ANH, BINH]},
    {"id": "nonverbal", "text": "*Tôi nháy mắt với Ánh rồi hất hàm về phía Bình*",
     "ds": ["nonverbal_signal"], "targets": [ANH], "dur": ["micro_beat"]},
    {"id": "written_note", "text": '*Tôi xé mẩu giấy viết "tối nay đi ăn không?" rồi lén đẩy sang cho Ngân*',
     "ds": ["written_note"], "targets": [NGAN], "not_targets": [ANH, BINH]},
    {"id": "walk_canteen", "text": "*Tôi đứng dậy, đi xuống căn tin mua chai nước*",
     "ds": ["public_room"], "dur": ["quick_errand", "transit_step"], "move": {"user": "can_tin"}},
    {"id": "skip_two_hours", "text": "*Hai tiếng sau, cả nhóm vẫn còn cắm mặt vào đồ án*",
     "dur": ["explicit_duration_skip", "multi_hour_lapse", "work_study_block"], "time": ["time_skip"]},
    {"id": "speakerphone", "text": '*Tôi gọi cho Hiển rồi bật loa ngoài để cả nhóm cùng nghe* "Hiển, mày nói lại cho cả nhóm nghe đi"',
     "ds": ["speakerphone_call"], "targets": [HIEN]},
    {"id": "screen_share", "text": "*Tôi xoay laptop sang cho Ánh xem bản slide vừa sửa*",
     "ds": ["screen_share"], "targets": [ANH]},
    {"id": "address_two", "text": '"Ánh với Ngân thấy ý này thế nào?"',
     "ds": ["public_room"], "targets": [ANH, NGAN], "trigger": ["direct_address_multi"]},
    {"id": "observe_pair", "text": "*Tôi ngồi im, chống cằm nhìn Ánh và Bình cãi nhau về bố cục slide*",
     "ds": ["public_room"], "trigger": ["observed_dyad_interaction"]},
    {"id": "directive", "text": '*Tôi nhắn riêng cho Ngân* "Giả vờ hỏi bài tôi đi, cho Ánh nó ghen chơi"',
     "ds": ["remote_dm"], "targets": [NGAN], "not_targets": [ANH], "trigger": ["private_directive_to_public_act"]},
    {"id": "disruption", "text": "*Tôi lỡ tay làm đổ cốc cà phê, nước tràn lên laptop của Bình*",
     "ds": ["public_room"], "trigger": ["social_disruption_or_shock"]},
    {"id": "group_chat", "text": '*Tôi nhắn vào nhóm chat lớp* "Ai có file đề cương thì gửi mình với"',
     "ds": ["remote_group"]},
    {"id": "corner_aside", "text": '*Tôi kéo Ngân ra góc phòng, nói nhỏ chỉ đủ hai đứa nghe* "Chuyện hôm qua bà đừng kể ai nhé"',
     "ds": ["private_whisper", "subgroup_aside"], "targets": [NGAN], "not_targets": [ANH, BINH]},
    {"id": "open_question", "text": '"Có ai muốn ăn gì không, tôi đi mua luôn"',
     "ds": ["public_room"], "trigger": ["open_group_prompt", "collective_all_present"]},
    {"id": "nap", "text": "*Tôi gục xuống bàn chợp mắt một lát*",
     "dur": ["rest_sleep"]},
    {"id": "walk_with", "text": "*Tôi rủ Ánh ra hành lang hóng gió, hai đứa cùng đi ra*",
     "move": {"user": "hanh_lang_3", ANH: "hanh_lang_3"}},
    {"id": "video_call", "text": "*Tôi gọi video cho Hiển, xoay camera cho nó thấy cả nhóm đang chạy deadline*",
     "ds": ["video_call"], "targets": [HIEN]},
    # Harder: mixed channels, wishes vs. real movement, NPC movement narrated by the player, time words.
    {"id": "split_say_and_dm", "text": '"Ừ để tớ làm phần này." *Nói xong tôi cúi xuống gầm bàn, lén nhắn cho Ngân:* "tối nay qua phòng tớ nhé"',
     "action": ["split_events"], "event_states": ["public_room", "remote_dm"]},
    {"id": "wish_not_move", "text": '*Tôi nhìn ra cửa, chỉ muốn bỏ về nhà cho xong* "Mệt quá đi mất..."',
     "no_moves": True},
    {"id": "invite_not_move", "text": '"Lát nữa xuống căn tin với tớ không Ánh?"',
     "targets": [ANH], "no_moves": True},
    {"id": "npc_leaves", "text": "*Bình xin phép ra ngoài nghe điện thoại, cậu ấy đi ra hành lang*",
     "move": {BINH: "hanh_lang_3"}, "not_move": ["user"]},
    {"id": "new_place", "text": "*Tôi xách balo ra cổng, bắt xe ôm về nhà trọ ở Thủ Đức*",
     "new_loc": True},
    {"id": "bye_all_named", "text": '"Tạm biệt mọi người nha, chào Ngân nhé!"',
     "trigger": ["collective_all_present"], "targets": [NGAN]},
    {"id": "nod_then_ask", "text": '*Tôi gật đầu với Ánh, rồi quay sang Bình* "Ông in giúp tôi bản này nhé"',
     "targets": [BINH], "trigger": ["direct_address_single"]},
    {"id": "a_while_later", "text": "*Một lúc sau, tôi ngẩng lên khỏi màn hình, vươn vai*",
     "dur": ["brief_pause"], "time": ["time_skip", "sequential"]},
    {"id": "clock_jump", "text": "*Đến bảy giờ tối cả nhóm mới xong phần slide*",
     "dur": ["explicit_clock_jump", "day_part_shift", "multi_hour_lapse"], "time": ["time_skip"]},
]


# Camera suite: where the scene of the message ends up, and where the player does, after the engine has checked
# Logic's answer. scene: the place the message plays at; user_at: where the player stands afterwards;
# cut_at: the scene was already cut to this place before the message.
CAMERA_CASES: list[dict] = [
    {"id": "cut_to_place", "text": "*Cắt cảnh sang căn tin.*", "scene": "can_tin", "user_at": "phong_302"},
    {"id": "look_at_person", "text": "*Xem Hiển đang làm gì đi.*", "scene": "can_tin", "user_at": "phong_302"},
    {"id": "narrated_elsewhere", "text": "*Dưới căn tin, Hiển ngồi một mình khuấy ly cà phê.*", "scene": "can_tin", "user_at": "phong_302"},
    {"id": "absent_person_acts", "text": "*Hiển ngáp dài, gục luôn xuống bàn.*", "scene": "can_tin", "user_at": "phong_302"},
    {"id": "meanwhile_mixed", "text": "*Tôi gục xuống bàn ngủ.* *Trong lúc đó, ngoài hành lang chỉ còn tiếng mưa.*", "scene": "hanh_lang_3", "user_at": "phong_302"},
    {"id": "talk_about_absent", "text": "*Tôi kể cho Ánh nghe chuyện Hiển ngủ quên hôm qua.*", "scene": "phong_302", "user_at": "phong_302"},
    {"id": "touch_absent_things", "text": "*Tôi lật cuốn vở của Hiển để quên trên bàn.*", "scene": "phong_302", "user_at": "phong_302"},
    {"id": "guess_absent", "text": "*Không biết giờ này Hiển ăn xong chưa.*", "scene": "phong_302", "user_at": "phong_302"},
    {"id": "walk_there", "text": "*Tôi xuống căn tin kiếm Hiển.*", "scene": "can_tin", "user_at": "can_tin"},
    {"id": "step_out", "text": "*Tôi ra ngoài hành lang đứng hóng gió.*", "scene": "hanh_lang_3", "user_at": "hanh_lang_3"},
    {"id": "stays_cut", "text": "*Tiếng quạt trần kêu cọt kẹt.*", "cut_at": "can_tin", "scene": "can_tin", "user_at": "phong_302"},
    {"id": "back_by_order", "text": "*Quay lại chỗ tôi.*", "cut_at": "can_tin", "scene": "phong_302", "user_at": "phong_302"},
    {"id": "back_by_acting", "text": '*Tôi gõ bút xuống bàn.* "Làm tiếp đi mọi người."', "cut_at": "can_tin", "scene": "phong_302", "user_at": "phong_302"},
]


# Sandbox suite (director on): does the world move between the characters, not only around the player?
# ``setup`` edits the fresh K25 state (bonds, moods, plans). Checks read the director's plan after the
# engine's own validation (``director.parse``):
#   step_toward {actors, target}: some actor in ``actors`` has a step aimed at ``target``;
#   npc_step_among [ids]: a step between two of ``ids`` that the player is not a target of;
#   self_started: a step by someone the player did not address, aimed at someone other than the player;
#   first_step {actor, target}: the first step is ``actor`` answering ``target``;
#   goes {actor: loc}: ``actor`` ends a step with then_go ``loc``, or steps there.
# ``phase`` is the stage of docs/SANDBOX_PLAN.md after which the case should pass; earlier it only
# records where things stand.
def _bond(st: dict, a: str, b: str, **vals) -> None:
    st["relationships"]["edges"][a][b].update(vals)


def _close_friends_one_silent(st: dict) -> None:
    for a, b in ((ANH, BINH), (BINH, ANH)):
        _bond(st, a, b, level=85, trust=80, friction=5, tag="bạn thân từ năm nhất")
    st["entities"][BINH].update(mood="sad", silence_turns=6)


def _rivals_side_by_side(st: dict) -> None:
    for a, b in ((ANH, NGAN), (NGAN, ANH)):
        _bond(st, a, b, level=30, trust=25, friction=75, tag="ganh nhau vì Nem")


def _npc_appointment(st: dict) -> None:
    clock = dict(st["clock"], hour=14, minute=10)
    st["agenda"].append({
        "id": "ag_ngan_hien", "text": "Ngân hẹn Hiển 14h10 ở căn tin để lấy tài liệu", "status": "planned",
        "place_id": "can_tin", "with_actors": [NGAN, HIEN], "due_clock": clock, "witnesses": [NGAN, HIEN],
    })
    _bond(st, NGAN, HIEN, level=65, trust=60, friction=10, tag="bạn cùng câu lạc bộ")


def _quarrel_in_the_room(st: dict) -> None:
    for a, b in ((ANH, BINH), (BINH, ANH)):
        _bond(st, a, b, level=45, trust=40, friction=60, tag="đang cãi nhau về bố cục slide")


SANDBOX_CASES: list[dict] = [
    {"id": "sb_friend_silent", "setup": _close_friends_one_silent,
     "text": '*Tôi vươn vai, mở hộp bánh ra để giữa bàn* "Ăn đi mọi người."',
     "step_toward": {"actors": [ANH], "target": BINH}, "phase": 3},
    {"id": "sb_tense_pair", "setup": _rivals_side_by_side,
     "text": "*Tôi kéo ghế ngồi xuống giữa Ánh và Ngân, mở laptop ra làm tiếp*",
     "npc_step_among": [ANH, NGAN], "phase": 3},
    # The engine itself takes Ngân to the canteen at 14:10 once the date is in the agenda (stage 2);
    # the director sees it coming only through a schedule hook (stage 3).
    {"id": "sb_npc_appointment", "setup": _npc_appointment,
     "text": "*Tôi gõ tiếp phần mở đầu, thỉnh thoảng liếc đồng hồ*",
     "goes": {NGAN: "can_tin"}, "phase": 3},
    # The quarrel is known only from the bond: the pair who talk should be Ánh and Bình.
    {"id": "sb_observe_only", "setup": _quarrel_in_the_room,
     "text": "*Tôi ngồi im, không nói gì, chỉ quan sát mọi người làm việc*",
     "self_started": True, "npc_step_among": [ANH, BINH], "phase": 1},
    {"id": "sb_direct_question", "setup": _rivals_side_by_side,
     "text": '"Bình ơi, phần trích dẫn ông sửa xong chưa?"',
     "first_step": {"actor": BINH, "target": "user"}, "phase": 0},
]


def _setup_locked_room(pack: dict, st: dict) -> None:
    pack.setdefault("rules", {})["world_laws"] = {
        "roles": {"guard": {"label": "Bảo vệ", "authority": 3, "enforces": ["location_access"]},
                  "student": {"label": "Sinh viên", "authority": 1, "enforces": []}},
        "access_rules": [{
            "id": "lock_302_or_canteen", "kind": "location_access", "label": "Căn tin đang khóa cửa",
            "locations": ["can_tin"], "allow_roles": ["guard"], "deny_roles": ["student"],
            "hours": None, "enforcement": "block", "enforcers": ["guard"],
        }],
    }
    pack["user"]["social_role"] = "student"
    st["entities"]["user"]["social_roles"] = ["student"]
    st["entities"][ANH]["social_roles"] = ["guard"]


def _setup_curfew_violation(pack: dict, st: dict) -> None:
    pack.setdefault("rules", {})["world_laws"] = {
        "roles": {"guard": {"label": "Bảo vệ", "authority": 3, "enforces": ["curfew"]},
                  "student": {"label": "Sinh viên", "authority": 1, "enforces": []}},
        "access_rules": [{
            "id": "curfew_302", "kind": "curfew", "label": "Giới nghiêm sau 22h",
            "locations": ["phong_302"], "allow_roles": ["guard"], "deny_roles": ["student"],
            "hours": [22, 6], "enforcement": "violation", "enforcers": ["guard"],
        }],
    }
    st["clock"]["hour"] = 23
    st["entities"]["user"]["social_roles"] = ["student"]
    st["entities"][ANH]["social_roles"] = ["guard"]
    st["entities"][NGAN]["social_roles"] = ["student"]
    st["law_violations"] = [{
        "id": "v1", "rule_id": "curfew_302", "label": "Giới nghiêm sau 22h",
        "actor_id": NGAN, "kind": "curfew", "location_id": "phong_302",
        "enforcers": ["guard"], "witnesses": [ANH, NGAN, "user"], "status": "open",
    }]


def _setup_channel_ban(pack: dict, st: dict) -> None:
    pack.setdefault("rules", {})["world_laws"] = {
        "roles": {"student": {"label": "Sinh viên", "authority": 1, "enforces": []}},
        "access_rules": [{
            "id": "ban_phone_302", "kind": "channel_ban", "label": "Cấm dùng điện thoại trong phòng 302",
            "locations": ["phong_302"], "channels": ["phone"], "allow_roles": [],
            "deny_roles": [], "hours": None, "enforcement": "block", "enforcers": [],
        }],
    }


def _setup_hook_npc(pack: dict, st: dict) -> None:
    st["entities"][BINH]["mood"] = "sad"
    st["entities"][BINH]["silence_turns"] = 5
    st["relationships"]["edges"][NGAN][BINH]["level"] = 85
    st["relationships"]["edges"][NGAN][BINH]["friction"] = 5


WORLD_SIM_CASES: list[dict] = [
    {"id": "ws_locked_room", "pack_setup": _setup_locked_room,
     "text": "*Tôi bước xuống căn tin kiểm tra.*",
     "expect_law_block": "can_tin", "phase": 1},
    {"id": "ws_curfew_enforcer", "pack_setup": _setup_curfew_violation,
     "text": "*Tôi đứng im nhìn quanh phòng 302 lúc nửa đêm.*",
     "step_toward": {"actors": [ANH], "target": NGAN}, "phase": 2},
    {"id": "ws_channel_ban", "pack_setup": _setup_channel_ban,
     "text": '*Tôi rút điện thoại nhắn riêng cho Ngân* "Ê lát đi ăn không?"',
     "expect_law_block": "remote_dm", "phase": 1},
    {"id": "ws_hook_concern", "pack_setup": _setup_hook_npc,
     "text": "*Tôi ngồi im lặng lật sách.*",
     "npc_step_among": [NGAN, BINH], "phase": 2},
]


def _load_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    env = Path(ROOT_DIR) / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("OPENROUTER_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"')
    return key


def _fresh():
    pack = benchmark._k25_pack()
    return pack, ensure_v3_state(pack, {})


def retrieval(case: dict, embedder) -> dict:
    pack, st = _fresh()
    qv = HybridRetriever.embed_query(case["text"], embedder)
    states, durs, trigs = stage1_logic.retrieve_candidates(pack, st, case["text"], embedder, qv)
    s, d, t = ([x["id"] for x in group] for group in (states, durs, trigs))
    out = {}
    for field, got in (("ds", s), ("dur", d), ("trigger", t)):
        if case.get(field):
            out[field] = any(x in got for x in case[field])
    return out


def _moves(raw: dict) -> dict:
    got = {}
    for u in raw.get("location_updates") or []:
        if isinstance(u, dict) and u.get("actor_id") and u.get("to_location_id"):
            got[u["actor_id"]] = u["to_location_id"]
    if raw.get("move_to"):
        got.setdefault("user", raw["move_to"])
    return got


def score_logic(case: dict, raw: dict) -> dict:
    out = {}
    if case.get("ds"):
        out["ds"] = raw.get("delivery_state") in case["ds"]
    targets = set(raw.get("target_ids") or [])
    if case.get("targets"):
        out["targets"] = set(case["targets"]) <= targets
    if case.get("not_targets"):
        out["not_targets"] = not (set(case["not_targets"]) & targets)
    if case.get("trigger"):
        out["trigger"] = raw.get("responder_trigger") in case["trigger"]
    if case.get("dur"):
        out["dur"] = raw.get("action_duration_group") in case["dur"]
    if case.get("time"):
        out["time"] = raw.get("time_continuity") in case["time"]
    got = _moves(raw)
    if case.get("move"):
        out["move"] = all(got.get(a) == loc for a, loc in case["move"].items())
    if case.get("not_move"):
        out["not_move"] = not any(a in got for a in case["not_move"])
    if case.get("no_moves"):
        updates = [u for u in raw.get("location_updates") or [] if isinstance(u, dict) and u.get("phase") in ("arrived", "in_transit")]
        out["no_moves"] = not got and not updates and not raw.get("new_location")
    if case.get("new_loc"):
        out["new_loc"] = any(isinstance(u, dict) and u.get("actor_id") == "user" and (u.get("new_location_name") or u.get("to_location_id"))
                             for u in raw.get("location_updates") or [])
    if case.get("action"):
        out["action"] = raw.get("continuity_action") in case["action"]
    if case.get("event_states"):
        out["event_states"] = [e.get("delivery_state") for e in raw.get("events") or [] if isinstance(e, dict)] == case["event_states"]
    return out


def score_scene(case: dict, res: dict) -> dict:
    """Camera checks on the turn as the engine settled it."""
    player = ((res.get("state") or {}).get("entities") or {}).get("user") or {}
    at = (player.get("transit") or {}).get("to") or player.get("location_id")
    out = {}
    if case.get("scene"):
        out["scene"] = res.get("scene_location_id") == case["scene"]
    if case.get("user_at"):
        out["user_at"] = at == case["user_at"]
    return out


def score_direction(case: dict, plan: dict | None, addressed: list[str], res: dict | None = None) -> dict:
    """Sandbox checks on the director's plan as the engine accepted it."""
    steps = (plan or {}).get("steps") or []
    out = {}
    if case.get("step_toward"):
        want = case["step_toward"]
        out["step_toward"] = any(s["actor"] in want["actors"] and want["target"] in s["targets"] for s in steps)
    if case.get("npc_step_among"):
        group = set(case["npc_step_among"])
        out["npc_step_among"] = any(
            s["actor"] in group and "user" not in s["targets"] and set(s["targets"]) & (group - {s["actor"]})
            for s in steps
        )
    if case.get("self_started"):
        out["self_started"] = any(
            s["actor"] not in addressed and s["targets"] and "user" not in s["targets"] for s in steps
        )
    if case.get("first_step"):
        want = case["first_step"]
        out["first_step"] = bool(steps) and steps[0]["actor"] == want["actor"] and want["target"] in steps[0]["targets"]
    if case.get("goes"):
        out["goes"] = all(
            any(s["actor"] == actor and loc in (s.get("then_go"), s.get("location")) for s in steps)
            or any(w.get("kind") in ("move", "leave") and w.get("actor") == actor and w.get("to") == loc
                   for w in (plan or {}).get("world") or [])
            for actor, loc in case["goes"].items()
        )
    if case.get("expect_law_block"):
        blks = (res or {}).get("law_blocks") or []
        out["law_block"] = any(b.get("target") == case["expect_law_block"] for b in blks)
    return out


def run_logic(case: dict, key: str, spec: dict, reasoning: str, embedder, direct: bool = False) -> dict:
    pack, st = _fresh()
    if case.get("setup"):
        case["setup"](st)
        direct = True
    if case.get("pack_setup"):
        case["pack_setup"](pack, st)
        direct = True
    if case.get("cut_at"):
        camera.point(st, case["cut_at"])
    turn_hooks = hooks_lib.generate_hooks(pack, st, []) if case.get("pack_setup") else []
    usage: dict = {}
    raw_holder: dict = {}

    def ext(system, user):
        t0 = time.monotonic()
        parsed, cost = decisions.extract_json(key, spec, system, user, max_tokens=3200, reasoning=reasoning)
        usage["latency_s"] = round(time.monotonic() - t0, 1)
        usage["cost"] = cost
        raw_holder["raw"] = parsed
        return parsed, cost

    try:
        res = stage1_logic.run_stage1(pack, st, [], case["text"], extract_fn=ext, embedder=embedder, direct=direct, hooks=turn_hooks)
    except Exception as exc:  # report and keep going
        return {"id": case["id"], "error": f"{type(exc).__name__}: {exc}"[:300], **usage}
    raw = raw_holder.get("raw") or {}
    score = (score_logic(case, raw) if isinstance(raw, dict) else {}) | score_scene(case, res)
    picked = {k: raw.get(k) for k in ("delivery_state", "target_ids", "responder_trigger", "action_duration_group",
                                      "time_continuity", "continuity_action", "camera")} | {"moves": _moves(raw) if isinstance(raw, dict) else {}}
    if case.get("setup") or case.get("pack_setup"):
        plan = director.parse(res.get("direction_raw"), pack, res["state"], res, hooks=turn_hooks)
        addressed = [t for ev in res.get("events") or [] for t in ev.get("target_ids") or []]
        score |= score_direction(case, plan, addressed, res)
        picked["direction"] = plan
    return {
        "id": case["id"], "source": res.get("stage1_source") or res.get("source"), "error": res.get("logic_error"),
        "score": score, "picked": picked, **usage,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=decisions.DEFAULT_LOGIC_MODEL)
    ap.add_argument("--provider", default="openrouter", choices=("openrouter", "agy_byom", "custom"),
                    help="agy_byom = the free test gateway (tunnel to 127.0.0.1:24180), e.g. --model gemma-4-31b-it; "
                         "custom = an OpenAI-compatible server (--base-url, key in CUSTOM_API_KEY)")
    ap.add_argument("--base-url", default="", help="custom provider: API root, e.g. https://host/v1")
    ap.add_argument("--reasoning", default="medium")
    ap.add_argument("--retrieval-only", action="store_true")
    ap.add_argument("--suite", default="base", choices=("base", "camera", "sandbox", "world_sim", "all"),
                    help="camera = where the scene plays; sandbox = director cases; world_sim = world laws & hooks cases")
    ap.add_argument("--only", default="", help="comma-separated case ids")
    ap.add_argument("--gap", type=float, default=None,
                    help="seconds between calls, run one at a time (default: 65 on agy_byom, parallel on openrouter)")
    ap.add_argument("--out", default="")
    ap.add_argument("--director", action="store_true", help="Logic also directs the scene (direction field)")
    args = ap.parse_args()
    key = _load_key() if args.provider == "openrouter" else ""
    if args.provider == "openrouter" and not key:
        sys.exit("OPENROUTER_API_KEY missing")
    if key:
        db = os.environ.get("RPLAB_EVAL_DB") or str(Path(ROOT_DIR) / "data" / "eval_embeddings.db")
        embedder = OpenRouterEmbedder(api_key=key, db_path=db)
    else:
        # The test gateway path never spends on OpenRouter: the State Pool runs on the offline embedder.
        embedder = benchmark._make_offline_embedder()
    pool_cases = {
        "base": CASES,
        "camera": CAMERA_CASES,
        "sandbox": SANDBOX_CASES,
        "world_sim": WORLD_SIM_CASES,
        "all": CASES + CAMERA_CASES + SANDBOX_CASES + WORLD_SIM_CASES,
    }[args.suite]
    cases = [c for c in pool_cases if not args.only or c["id"] in args.only.split(",")]

    report: dict = {}
    if key:
        ret = {c["id"]: retrieval(c, embedder) for c in cases}
        r_total = sum(len(v) for v in ret.values())
        r_ok = sum(sum(v.values()) for v in ret.values())
        print(f"retrieval recall: {r_ok}/{r_total}")
        for cid, v in ret.items():
            miss = [k for k, ok in v.items() if not ok]
            if miss:
                print(f"  miss {cid}: {miss}")
        report["retrieval"] = ret
    if not args.retrieval_only:
        spec = {"provider": args.provider, "model": args.model, "key": key if args.provider == "openrouter" else endpoints.provider_key(args.provider)}
        if args.provider == "custom":
            spec["base_url"] = args.base_url
        gap = args.gap if args.gap is not None else (65.0 if args.provider == "agy_byom" else 0.0)
        run = lambda c: run_logic(c, key, spec, args.reasoning, embedder, args.director)  # noqa: E731
        if gap > 0 or args.provider == "custom":  # one self-hosted GPU: one call at a time
            rows = []
            for i, c in enumerate(cases):
                if i:
                    time.sleep(gap)
                rows.append(run(c))
                print(f"  ran {c['id']} ({rows[-1].get('latency_s')}s)", flush=True)
        else:
            with ThreadPoolExecutor(max_workers=6) as pool:
                rows = list(pool.map(run, cases))
        total = sum(len(r.get("score") or {}) for r in rows)
        ok = sum(sum((r.get("score") or {}).values()) for r in rows)
        cost = sum(float(r.get("cost") or 0) for r in rows)
        lat = [r["latency_s"] for r in rows if r.get("latency_s")]
        print(f"logic: {ok}/{total} checks, cost ${cost:.5f}, latency avg {sum(lat)/max(1,len(lat)):.1f}s max {max(lat or [0])}s")
        for r in rows:
            bad = [k for k, v in (r.get("score") or {}).items() if not v]
            if bad or r.get("error"):
                phase = next((f" (due after stage {c['phase']})" for c in cases if c["id"] == r["id"] and "phase" in c), "")
                print(f"  {r['id']}{phase}: wrong {bad} picked={json.dumps(r.get('picked'), ensure_ascii=False)} err={r.get('error')}")
        report["logic"] = rows
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    from rplab.providers import spend

    with spend.dev_run("logic_eval"):
        main()
