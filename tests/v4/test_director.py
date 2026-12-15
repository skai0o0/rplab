"""Logic as director: world changes and a script of beats from one Logic call (rplab/pipeline/director.py)."""

import copy
import json
import unittest

from rplab.domains import presence
from rplab.pipeline import director, v3_pipeline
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

    @property
    def queue(self):
        return [q["id"] for q in self.state["v3_turn_queue"]["pending_responders"]]

    def where(self, cid):
        return self.state["entities"][cid]["location_id"]

    def commit(self, text='"Ừ."'):
        result, self.state = v3_pipeline.commit_v3_npc_reply(self.pack, self.state, self.history, self.decision, text)
        self.history.append({k: v for k, v in result.items() if k != "speaker_name"})
        return result

    def chain(self, speaker=None):
        speaker = speaker or self.history[-1]["handoff"]["next_speaker"]
        self.decision, self.state, _ = v3_pipeline.route_v3_turn(
            "", "", "", self.pack, self.state, self.history, source="npc_chain", force=speaker,
            options={"chain_max": 2}, direct_fn=lambda p, s, h: {},
        )
        return self.decision



def beat(actor, at="phong_302", via="in_person", to=("user",), note="", mode="speak", then_go=None, with_=()):
    return {"actor": actor, "at": at, "via": via, "to": list(to), "mode": mode, "note": note,
            "then_go": then_go, "with": list(with_)}


def campus(st):
    """K25 with a real map: the canteen is 10 minutes from room 302, its water counter one minute from it.
    Bình waits at the counter."""
    locs = st["locations"]
    locs["can_tin"]["adjacent"] = [{"to": "phong_302", "travel_min": 10}]
    locs["quay_nuoc"] = {"id": "quay_nuoc", "name": "Quầy Nước", "parent": "can_tin", "travel_min": 1}
    st["entities"][BINH]["location_id"] = "quay_nuoc"


class PromptAndPayload(unittest.TestCase):
    def test_director_on_by_default(self):
        run = Run(None)
        system, payload = run.prompts[0]
        self.assertIn("ĐẠO DIỄN", system)
        self.assertIn("script: Beat[]", system)
        self.assertEqual(payload["max_beats"], 6)
        self.assertEqual(payload["cast_state"][HIEN]["location_id"], "can_tin")
        self.assertEqual(payload["cast_state"][ANH]["rel_to_user"]["level"], 50)
        self.assertNotIn("secret", json.dumps(payload["cast_state"], ensure_ascii=False).lower())

    def test_director_off_keeps_plain_logic(self):
        run = Run({"script": [beat(NGAN)]}, options={"use_director": False})
        system, payload = run.prompts[0]
        self.assertNotIn("ĐẠO DIỄN", system)
        self.assertNotIn("cast_state", payload)
        self.assertIsNone(run.meta["direction"])
        self.assertEqual(run.decision["speaker"], ANH)

    def test_script_off_keeps_world_changes_only(self):
        run = Run({"world": [{"kind": "mood", "actor": ANH, "mood": "angry", "why": "x"}],
                   "script": [beat(NGAN), beat(ANH)]}, options={"director_script": False})
        system, payload = run.prompts[0]
        self.assertIn("ĐẠO DIỄN", system)
        self.assertNotIn("script: Beat[]", system)
        self.assertNotIn("max_beats", payload)
        self.assertEqual(run.state["entities"][ANH]["mood"], "angry")
        self.assertEqual(run.meta["direction"]["script"], [])
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertNotEqual(run.decision["speaker_why"], "director")
        self.assertNotIn("scripted", run.state["v3_turn_queue"])

    def test_no_direction_runs_as_before(self):
        run = Run(None)
        self.assertIsNone(run.meta["direction"])
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertNotIn("scripted", run.state["v3_turn_queue"])


class Script(unittest.TestCase):
    def test_script_picks_speaker_queue_and_note(self):
        run = Run({"world": [], "script": [
            beat(ANH, note="trả lời thẳng nhưng hơi gắt vì bị hối"),
            beat(NGAN, to=(ANH,), mode="act", note="lườm Ánh vì phần đó Ngân làm"),
        ]})
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual(run.decision["speaker_why"], "director")
        self.assertIn("hơi gắt", run.decision["director_note"])
        self.assertEqual(run.queue, [NGAN])
        self.assertNotIn(NGAN, [a["id"] for a in run.decision["_ambient"]])
        self.assertEqual(run.commit()["handoff"]["next_speaker"], NGAN)
        dec = run.chain()
        self.assertIn("không nói thành lời", dec["director_note"])
        self.assertIn("lườm Ánh", dec["director_note"])
        self.assertEqual(dec["reaction_toward"], ANH)
        self.assertEqual(run.commit()["handoff"]["stop_reason"], "script_complete")

    def test_director_can_reorder_who_answers(self):
        run = Run({"script": [beat(NGAN, note="chen ngang trêu"), beat(ANH, note="đáp")]})
        self.assertEqual(run.decision["speaker"], NGAN)
        self.assertEqual(run.queue, [ANH])

    def test_someone_who_did_not_hear_cannot_take_a_beat(self):
        run = Run({"script": [beat(HIEN, at="can_tin", note="đáp")]})
        self.assertEqual(run.decision["speaker"], ANH)  # Hiền is in the canteen: responder's choice stands
        self.assertEqual([b["actor"] for b in run.meta["direction"]["script"]], [ANH])
        self.assertTrue(any("chưa nhận được tin" in d for d in run.meta["direction"]["dropped"]))

    def test_muted_character_never_takes_a_beat(self):
        run = Run({"script": [beat(NGAN)]}, state_edit=lambda st: st.__setitem__("director_muted", [NGAN]))
        self.assertNotEqual(run.decision["speaker"], NGAN)

    def test_forced_speaker_stays_first(self):
        run = Run({"script": [beat(NGAN, note="a"), beat(ANH, note="b")]}, force=ANH)
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertIn("b", run.decision["director_note"])
        self.assertEqual(run.queue, [NGAN])

    def test_direct_addressee_left_out_gets_a_beat_first(self):
        run = Run({"script": [beat(NGAN, note="xen vào")]})
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual(run.queue, [NGAN])

    def test_one_character_takes_several_beats(self):
        run = Run({"script": [beat(ANH, note="đáp"), beat(NGAN, to=(ANH,), note="cãi"), beat(ANH, to=(NGAN,), note="cãi lại")]})
        self.assertEqual(run.queue, [NGAN, ANH])
        run.commit()
        run.chain()
        self.assertEqual(run.commit()["handoff"]["next_speaker"], ANH)
        self.assertIn("cãi lại", run.chain(ANH)["director_note"])

    def test_script_runs_past_chain_max(self):
        run = Run({"script": [beat(c) for c in (ANH, NGAN, ANH, NGAN)]}, options={"chain_max": 1})
        self.assertEqual(run.queue, [NGAN, ANH, NGAN])
        for _ in range(3):
            handoff = run.commit()["handoff"]
            self.assertTrue(handoff["next_speaker"])
            self.assertTrue(handoff["scripted"])
            run.chain()
        self.assertIsNone(run.commit()["handoff"]["next_speaker"])

    def test_chain_off_means_no_script(self):
        run = Run({"script": [beat(NGAN), beat(ANH)]}, options={"chain_max": 0})
        self.assertNotEqual(run.decision["speaker_why"], "director")

    def test_script_capped(self):
        run = Run({"script": [beat(c) for c in (ANH, NGAN) * 5]})
        self.assertEqual(len(run.meta["direction"]["script"]), 6)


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

    def test_far_arrival_sets_off_in_transit(self):
        run = Run({"world": [{"kind": "arrive", "actor": HIEN, "why": "được gọi lên"}]}, state_edit=campus)
        ent = run.state["entities"][HIEN]
        self.assertEqual(ent["presence_mode"], "in_transit")
        self.assertEqual(ent["transit"]["to"], "phong_302")

    def test_near_arrival_is_there_at_once(self):
        def edit(st):
            campus(st)
            st["locations"]["can_tin"]["adjacent"] = [{"to": "phong_302", "travel_min": 2}]
        run = Run({"world": [{"kind": "arrive", "actor": HIEN, "why": "x"}],
                   "script": [beat(ANH), beat(HIEN, note="vừa vào đã hỏi")]}, state_edit=edit)
        self.assertEqual(run.where(HIEN), "phong_302")
        self.assertEqual(run.queue, [HIEN])

    def test_arrive_for_someone_present_is_dropped(self):
        run = Run({"world": [{"kind": "arrive", "actor": ANH, "why": "x"}]})
        self.assertEqual(run.meta["direction"]["world"], [])
        self.assertTrue(run.meta["direction"]["dropped"])

    def test_leave_of_someone_with_a_beat_waits_for_the_beat(self):
        run = Run({"world": [{"kind": "leave", "actor": NGAN, "to": "can_tin", "why": "dỗi"}],
                   "script": [beat(ANH), beat(NGAN, note="buông một câu rồi đi")]}, state_edit=campus)
        self.assertEqual(run.where(NGAN), "phong_302")
        run.commit()
        dec = run.chain()
        self.assertIn("rời đi tới Căn Tin", dec["director_note"])
        run.commit('"Tự mà làm."')
        self.assertEqual(run.state["entities"][NGAN]["presence_mode"], "in_transit")


class ChainOfOrders(unittest.TestCase):
    """The player tells Ánh to have Hiền (canteen) bring Bình (water counter) up: one script plays it all."""

    TEXT = '"Ánh gọi Hiền dưới căn tin, bảo nó dắt Bình lên đây cho tôi."'
    SCRIPT = [
        beat(ANH, note="nhận lời, rút điện thoại"),
        beat(ANH, via="call", to=(HIEN,), note="truyền lệnh"),
        beat(HIEN, at="can_tin", via="call", to=(ANH,), note="nghe máy, nhận lệnh, cúp máy"),
        beat(HIEN, at="quay_nuoc", to=(BINH,), note="gọi Bình đi theo"),
        beat(BINH, at="quay_nuoc", to=(HIEN,), note="càu nhàu rồi đi theo", then_go="phong_302", with_=(HIEN,)),
    ]

    def _run(self, script=None):
        return Run({"script": copy.deepcopy(script or self.SCRIPT)}, text=self.TEXT, state_edit=campus)

    def test_whole_chain_passes(self):
        run = self._run()
        self.assertEqual(len(run.meta["direction"]["script"]), 5, run.meta["direction"]["dropped"])
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual(run.queue, [ANH, HIEN, HIEN, BINH])

    def test_it_plays_beat_by_beat(self):
        run = self._run()
        run.commit('"Dạ, em gọi liền."')
        dec = run.chain()
        self.assertEqual(dec["speaker"], ANH)
        self.assertIn("điện thoại với", dec["director_note"])
        call = run.commit('*Ánh áp máy lên tai.* "Hiền à, lên 302 với Bình nhé."')
        ev = call["events"][0]
        self.assertEqual(ev["delivery_state"], "voice_call")
        self.assertIn(HIEN, ev["witnesses"])
        self.assertIn(NGAN, ev["witnesses"])  # beside Ánh, hears her side
        self.assertEqual(run.state["active_channel"]["channel_type"], "in_person")  # the player is not on that call

        dec = run.chain()  # Hiền answers from the canteen: a cut
        self.assertEqual(dec["speaker"], HIEN)
        self.assertIn("người chơi không có mặt", dec["director_note"])
        reply = run.commit('"Ok, tao lên liền." *Hiền cúp máy.*')
        self.assertEqual(reply["events"][0]["delivery_state"], "voice_call")
        self.assertIn(ANH, reply["events"][0]["witnesses"])

        dec = run.chain()  # Hiền walks to the counter first
        self.assertEqual(run.where(HIEN), "quay_nuoc")
        self.assertEqual(dec["reaction_toward"], BINH)
        reply = run.commit('"Bình, đi với tao, Nem gọi."')
        self.assertIn(BINH, reply["witnesses"])
        self.assertNotIn("user", reply["witnesses"])

        dec = run.chain()
        self.assertEqual(dec["speaker"], BINH)
        handoff = run.commit('"Gì nữa đây..."')["handoff"]
        for cid in (BINH, HIEN):
            ent = run.state["entities"][cid]
            self.assertEqual((ent["presence_mode"], ent["transit"]["to"]), ("in_transit", "phong_302"))
        self.assertIsNone(handoff["next_speaker"])

    def test_face_to_face_with_someone_a_few_steps_away_walks_there(self):
        script = self.SCRIPT[:3] + [beat(HIEN, at="can_tin", to=(BINH,), note="gọi Bình")]
        run = self._run(script)
        self.assertEqual(run.meta["direction"]["script"][3]["at"], "quay_nuoc")
        self.assertEqual(run.meta["direction"]["script"][3]["to"], [BINH])

    def test_news_cannot_jump_the_queue(self):
        script = [self.SCRIPT[0], self.SCRIPT[4], self.SCRIPT[1]]  # Bình acts before anyone told him
        run = self._run(script)
        self.assertEqual([b["actor"] for b in run.meta["direction"]["script"]], [ANH, ANH])
        self.assertTrue(any("chưa nhận được tin" in d for d in run.meta["direction"]["dropped"]))

    def test_nobody_is_in_two_places(self):
        script = self.SCRIPT + [beat(HIEN, at="phong_302", note="vào phòng chào")]
        run = self._run(script)
        self.assertEqual(len(run.meta["direction"]["script"]), 5)
        self.assertTrue(any("đang trên đường" in d for d in run.meta["direction"]["dropped"]))

    def test_far_walk_inside_a_beat_is_dropped(self):
        script = self.SCRIPT[:3] + [beat(HIEN, at="phong_302", note="chạy lên")]
        run = self._run(script)
        self.assertEqual(len(run.meta["direction"]["script"]), 3)
        self.assertTrue(any("chưa tới kịp" in d for d in run.meta["direction"]["dropped"]))

    def test_chain_cut_short_leaves_no_trace(self):
        run = self._run()
        run.commit()
        run.history.append({"turn_id": 9, "speaker": "user", "content": '"Thôi khỏi."'})
        run.decision, run.state, _ = v3_pipeline.route_v3_turn(
            "", "", "", run.pack, run.state, run.history, source="user", new_user_turn=True,
            options={"chain_max": 2}, extract_fn=lambda s, u: (_proposal(None), 0.0), direct_fn=lambda p, s, h: {},
        )
        self.assertEqual(run.where(HIEN), "can_tin")
        self.assertEqual(run.where(BINH), "quay_nuoc")
        self.assertNotIn("director", run.state["v3_turn_queue"])


class Unit(unittest.TestCase):
    def test_parse_rejects_garbage(self):
        pack = make_k25_pack()
        st = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        self.assertIsNone(director.parse("nope", pack, st, {}))
        plan = director.parse({"world": [{"kind": "explode"}], "script": [{"actor": "ghost"}]}, pack, st, {})
        self.assertEqual((plan["world"], plan["script"]), ([], []))
        self.assertEqual(len(plan["dropped"]), 2)

    def test_parse_fills_defaults(self):
        pack = make_k25_pack()
        st = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        plan = director.parse({"script": [{"actor": ANH, "to": "user", "via": "fax", "then_go": "mars"}]}, pack, st, {})
        b = plan["script"][0]
        self.assertEqual((b["at"], b["via"], b["to"], b["then_go"]), ("phong_302", "in_person", ["user"], None))

    def test_call_beat_with_no_one_on_the_line_is_dropped(self):
        run = Run({"script": [beat(ANH), beat(NGAN, via="call", to=())]})
        self.assertEqual(run.queue, [])


if __name__ == "__main__":
    unittest.main()
