"""Logic as director: world changes, beats and camera from one Logic call (rplab/pipeline/director.py)."""

import copy
import json
import unittest

from rplab.domains import presence, spatial
from rplab.pipeline import director, stage2_responder, v3_pipeline
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH, NGAN, BINH, HIEN = "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh", "nguyen_minh_hien"


def _proposal(direction, *, targets=(ANH,), text_state="public_room"):
    return {
        "continuity_action": "continue", "delivery_state": text_state, "target_ids": list(targets),
        "responder_trigger": "direct_address_single",
        "participant_roles": [{"id": t, "role": "direct_addressee", "priority": 1, "reason": ""} for t in targets],
        "sub_zone": "main_area", "time_continuity": "sequential", "action_duration_group": "dialogue_turn",
        "duration_minutes": 2, "move_to": None, "moving_companions": [], "new_location": None, "location_updates": [],
        "events": [{"segments": ["s1"], "delivery_state": text_state, "target_ids": list(targets)}],
        "claims": [], "plans": [], "next_questions": [],
        **({"direction": direction} if direction is not None else {}),
    }


class Run:
    """One player turn through route_v3_turn with a scripted Logic answer."""

    def __init__(self, direction, text='"Ánh ơi, phần giải pháp chốt chưa?"', *, options=None, state_edit=None, force=None, **kw):
        self.pack = make_k25_pack()
        self.state = presence.ensure_v3_state(self.pack, {"simulation_enabled": True})
        if state_edit:
            state_edit(self.state)
        self.prompts = []
        proposal = _proposal(direction, **kw)

        def extract(system, user):
            self.prompts.append((system, json.loads(user)))
            return copy.deepcopy(proposal), 0.0

        self.history = [{"turn_id": 1, "speaker": "user", "content": text}]
        self.decision, self.state, _ = v3_pipeline.route_v3_turn(
            "", "", "", self.pack, self.state, self.history, source="user", new_user_turn=True,
            options={"chain_max": 2, **(options or {})}, extract_fn=extract, direct_fn=lambda p, s, h: {}, force=force,
        )

    @property
    def meta(self):
        return self.decision["v3_meta"]

    def commit(self, text='"Ừ."'):
        result, self.state = v3_pipeline.commit_v3_npc_reply(self.pack, self.state, self.history, self.decision, text)
        self.history.append({k: v for k, v in result.items() if k != "speaker_name"})
        return result

    def chain(self, speaker):
        self.decision, self.state, _ = v3_pipeline.route_v3_turn(
            "", "", "", self.pack, self.state, self.history, source="npc_chain", force=speaker,
            options={"chain_max": 2}, direct_fn=lambda p, s, h: {},
        )
        return self.decision


class PromptAndPayload(unittest.TestCase):
    def test_director_on_by_default(self):
        run = Run(None)
        system, payload = run.prompts[0]
        self.assertIn("ĐẠO DIỄN", system)
        self.assertIn("direction: Direction", system)
        self.assertEqual(payload["chain_room"], 2)
        self.assertEqual(payload["cast_state"][ANH]["rel_to_user"]["level"], 50)
        self.assertNotIn("secret", json.dumps(payload["cast_state"], ensure_ascii=False).lower())

    def test_director_off_keeps_plain_logic(self):
        run = Run({"beats": [{"actor": NGAN, "mode": "speak", "toward": "user", "note": "x"}]}, options={"use_director": False})
        system, payload = run.prompts[0]
        self.assertNotIn("ĐẠO DIỄN", system)
        self.assertNotIn("cast_state", payload)
        self.assertIsNone(run.meta["direction"])
        self.assertEqual(run.decision["speaker"], ANH)

    def test_no_direction_runs_as_before(self):
        run = Run(None)
        self.assertIsNone(run.meta["direction"])
        self.assertEqual(run.decision["speaker"], ANH)


class Beats(unittest.TestCase):
    def test_beats_pick_speaker_queue_and_note(self):
        run = Run({"world": [], "camera": {"shot": "stay"}, "beats": [
            {"actor": ANH, "mode": "speak", "toward": "user", "note": "trả lời thẳng nhưng hơi gắt vì bị hối"},
            {"actor": NGAN, "mode": "act", "toward": ANH, "note": "lườm Ánh vì phần đó Ngân làm"},
        ]})
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual(run.decision["speaker_why"], "director")
        self.assertIn("hơi gắt", run.decision["director_note"])
        queue = run.state["v3_turn_queue"]["pending_responders"]
        self.assertEqual([q["id"] for q in queue], [NGAN])
        self.assertNotIn(NGAN, [a["id"] for a in run.decision["_ambient"]])
        # Ngân's beat waits on the queue and reaches her own chain turn.
        handoff = run.commit()["handoff"]
        self.assertEqual(handoff["next_speaker"], NGAN)
        dec = run.chain(NGAN)
        self.assertIn("không nói thành lời", dec["director_note"])
        self.assertIn("lườm Ánh", dec["director_note"])
        self.assertEqual(dec["reaction_toward"], ANH)

    def test_director_can_reorder_who_answers(self):
        run = Run({"beats": [{"actor": BINH, "mode": "speak", "toward": "user", "note": "chen ngang trêu"},
                             {"actor": ANH, "mode": "speak", "toward": "user", "note": "đáp"}]})
        self.assertEqual(run.decision["speaker"], BINH)
        self.assertEqual([q["id"] for q in run.state["v3_turn_queue"]["pending_responders"]], [ANH])

    def test_someone_who_did_not_hear_cannot_take_a_beat(self):
        run = Run({"beats": [{"actor": HIEN, "mode": "speak", "toward": "user", "note": "đáp"}]})
        self.assertEqual(run.decision["speaker"], ANH)  # Hiền is in the canteen: responder's choice stands
        self.assertEqual(run.meta["direction"]["beats_used"], [])

    def test_muted_character_never_takes_a_beat(self):
        run = Run({"beats": [{"actor": NGAN, "mode": "speak", "toward": "user", "note": "đáp"}]},
                  state_edit=lambda st: st.__setitem__("director_muted", [NGAN]))
        self.assertNotEqual(run.decision["speaker"], NGAN)

    def test_forced_speaker_stays_first(self):
        run = Run({"beats": [{"actor": NGAN, "mode": "speak", "toward": "user", "note": "a"},
                             {"actor": ANH, "mode": "speak", "toward": "user", "note": "b"}]}, force=ANH)
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual([q["id"] for q in run.state["v3_turn_queue"]["pending_responders"]], [NGAN])

    def test_beats_capped_by_chain_room(self):
        beats = [{"actor": c, "mode": "speak", "toward": "user", "note": ""} for c in (ANH, NGAN, BINH)]
        run = Run({"beats": beats}, options={"chain_max": 1})
        self.assertEqual(len(run.meta["direction"]["beats"]), 2)


class WorldChanges(unittest.TestCase):
    def test_mood_and_bond_go_through_the_bank(self):
        run = Run({"world": [
            {"kind": "mood", "actor": ANH, "mood": "angry", "why": "bị hối"},
            {"kind": "mood", "actor": NGAN, "mood": "furious", "why": "x"},
            {"kind": "bond", "actor": ANH, "toward": "user", "axis": "friction", "dir": "up", "why": "bị hối"},
        ]})
        self.assertEqual(run.state["entities"][ANH]["mood"], "angry")
        self.assertEqual(run.state["relationships"]["edges"][ANH]["user"]["friction"], 4)
        self.assertTrue(any("furious" in d for d in run.meta["direction"]["dropped"]))

    def test_happening_is_witnessed_where_the_player_is(self):
        run = Run({"world": [{"kind": "happening", "text": "Đèn phòng chập chờn rồi tắt phụt"}]})
        evs = [e for e in run.history[0]["events"] if e.get("kind") == "director_event"]
        self.assertEqual(len(evs), 1)
        self.assertIn(ANH, evs[0]["witnesses"])
        self.assertNotIn(HIEN, evs[0]["witnesses"])
        self.assertIn("Đèn phòng chập chờn", run.decision["director_note"])

    def test_arrival_respects_travel_time(self):
        pack = make_k25_pack()
        st = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        travel = spatial.travel_time(st["locations"], "can_tin", "phong_302")
        run = Run({"world": [{"kind": "arrive", "actor": HIEN, "why": "được gọi lên"}],
                   "beats": [{"actor": HIEN, "mode": "speak", "toward": "user", "note": "vừa vào đã hỏi"}]})
        ent = run.state["entities"][HIEN]
        if travel is not None and travel <= 3:
            self.assertEqual(ent["location_id"], "phong_302")
            self.assertEqual(run.decision["speaker"], HIEN)
        else:
            self.assertEqual(ent["presence_mode"], "in_transit")
            self.assertEqual(ent["transit"]["to"], "phong_302")
            self.assertNotEqual(run.decision["speaker"], HIEN)

    def test_arrive_for_someone_present_is_dropped(self):
        run = Run({"world": [{"kind": "arrive", "actor": ANH, "why": "x"}]})
        self.assertEqual(run.meta["direction"]["world"], [])
        self.assertTrue(run.meta["direction"]["dropped"])


class LeaveAndCut(unittest.TestCase):
    DIRECTION = {
        "world": [{"kind": "leave", "actor": BINH, "to": "can_tin", "why": "dỗi bỏ xuống căn tin"}],
        "beats": [{"actor": BINH, "mode": "speak", "toward": "user", "note": "buông một câu dỗi rồi đi"}],
        "camera": {"shot": "cut", "location": "can_tin", "focus": BINH, "why": "Bình xuống căn tin gặp Hiền"},
    }

    def test_leaver_speaks_first_then_leaves_and_the_camera_follows(self):
        run = Run(self.DIRECTION, text='"Bình, ông làm phần này sai bét rồi."', targets=(BINH,))
        self.assertEqual(run.decision["speaker"], BINH)
        self.assertEqual(run.state["entities"][BINH]["location_id"], "phong_302")  # still here for his line
        handoff = run.commit('"Thôi, tự mà làm."')["handoff"]
        self.assertEqual(run.state["entities"][BINH]["location_id"], "can_tin")
        self.assertEqual(handoff["next_speaker"], BINH)
        dec = run.chain(BINH)
        self.assertEqual(dec["v3_meta"]["director_beat"]["scene_location_id"], "can_tin")
        self.assertIn("Cảnh cắt", dec["director_note"])
        self.assertIn(HIEN, dec["v3_meta"]["stage2_viewers"])
        reply = run.commit('*Bình ngồi phịch xuống cạnh Hiền.* "Mệt ghê."')
        self.assertNotIn("user", reply["witnesses"])
        self.assertIn(HIEN, reply["witnesses"])

    def test_cut_to_the_players_own_place_is_dropped(self):
        run = Run({"camera": {"shot": "cut", "location": "phong_302", "focus": ANH, "why": "x"}})
        self.assertEqual(run.meta["direction"]["camera"]["shot"], "stay")

    def test_cut_needs_its_focus_there(self):
        run = Run({"camera": {"shot": "cut", "location": "can_tin", "focus": NGAN, "why": "x"}})
        self.assertEqual(run.meta["direction"]["camera"]["shot"], "stay")

    def test_cut_to_someone_already_there(self):
        run = Run({"camera": {"shot": "cut", "location": "can_tin", "focus": HIEN, "why": "Hiền đọc tin nhắn"}})
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual([q["id"] for q in run.state["v3_turn_queue"]["pending_responders"]], [HIEN])
        self.assertEqual(run.commit()["handoff"]["next_speaker"], HIEN)


class RemoteAndHeld(unittest.TestCase):
    DM = '*Tôi rút điện thoại nhắn cho Hiền* "Mày lên phòng 302 ngay, có chuyện gấp"'
    DIRECTION = {
        "world": [{"kind": "arrive", "actor": HIEN, "why": "được gọi lên gấp"}],
        "beats": [{"actor": ANH, "mode": "speak", "toward": "user", "note": "tò mò hỏi đang nhắn ai"}],
        "camera": {"shot": "cut", "location": "can_tin", "focus": HIEN, "why": "Hiền đọc tin rồi bỏ dở bữa"},
    }

    def _run(self):
        return Run(self.DIRECTION, text=self.DM, targets=(HIEN,), text_state="remote_dm")

    def test_texted_person_answers_first_then_the_room_then_the_cut(self):
        run = self._run()
        self.assertEqual(run.decision["speaker"], HIEN)  # addressed directly: the engine keeps their beat
        queue = run.state["v3_turn_queue"]["pending_responders"]
        self.assertEqual([q["id"] for q in queue], [ANH, HIEN])
        self.assertEqual(queue[-1]["role"], "director_cut")
        self.assertEqual(run.state["entities"][HIEN]["location_id"], "can_tin")  # replies from where he is

    def test_arrival_waits_for_the_last_turn_where_they_are(self):
        run = self._run()
        handoff = run.commit('"Ừ lên liền."')["handoff"]
        self.assertEqual(run.state["entities"][HIEN]["location_id"], "can_tin")
        self.assertNotEqual(run.state["entities"][HIEN].get("presence_mode"), "in_transit")
        self.assertEqual(handoff["next_speaker"], ANH)
        run.chain(ANH)
        self.assertEqual(run.commit('"Nhắn ai mà gấp thế?"')["handoff"]["next_speaker"], HIEN)
        dec = run.chain(HIEN)
        self.assertTrue(dec["v3_meta"]["director_beat"]["cut"])
        reply = run.commit('*Hiền đẩy khay cơm sang một bên, đứng dậy.*')
        self.assertNotIn("user", reply["witnesses"])
        ent = run.state["entities"][HIEN]
        self.assertTrue(ent["location_id"] == "phong_302" or ent.get("presence_mode") == "in_transit")

    def test_chain_cut_off_early_still_moves_people_at_the_next_turn(self):
        run = self._run()
        run.commit('"Ừ lên liền."')
        held = run.state["v3_turn_queue"]["director"]["exits"]
        self.assertIn(HIEN, held)
        run.history.append({"turn_id": 9, "speaker": "user", "content": '"Thôi kệ, làm tiếp đi."'})
        run.decision, run.state, _ = v3_pipeline.route_v3_turn(
            "", "", "", run.pack, run.state, run.history, source="user", new_user_turn=True,
            options={"chain_max": 2}, extract_fn=lambda s, u: (_proposal(None), 0.0), direct_fn=lambda p, s, h: {},
        )
        ent = run.state["entities"][HIEN]
        self.assertTrue(ent["location_id"] == "phong_302" or ent.get("presence_mode") == "in_transit")
        self.assertTrue(run.decision["v3_meta"]["director_held_moves"])


class Unit(unittest.TestCase):
    def test_parse_rejects_garbage(self):
        pack = make_k25_pack()
        st = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        self.assertIsNone(director.parse("nope", pack, st, {}))
        plan = director.parse({"world": [{"kind": "explode"}], "beats": [{"actor": "ghost"}], "camera": "x"}, pack, st, {})
        self.assertEqual((plan["world"], plan["beats"], plan["camera"]["shot"]), ([], [], "stay"))
        self.assertEqual(len(plan["dropped"]), 2)

    def test_handoff_skips_a_cut_whose_focus_moved_on(self):
        pack = make_k25_pack()
        st = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        st["v3_turn_queue"] = {"pending_responders": [{"id": HIEN, "scene_location_id": "khu_b", "reason": "cut"}],
                               "deferred_audience": [], "trigger_id": "direct_address_single"}
        hist = [{"speaker": "user", "content": "x"}, {"speaker": ANH, "content": "y"}]
        res = stage2_responder.evaluate_post_reply_handoff(pack, st, hist, {"speaker": ANH}, [])
        self.assertIsNone(res["next_speaker"])


if __name__ == "__main__":
    unittest.main()
