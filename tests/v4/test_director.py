"""Logic as director: world events and a queue of steps from one Logic call (rplab/pipeline/director.py)."""

import copy
import json
import unittest

from rplab.domains import presence
from rplab.epistemic import continuity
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


def step(actor, location="phong_302", via="in_person", targets=("user",), action="reply", mode="speak", then_go=None, with_=()):
    return {"actor": actor, "location": location, "via": via, "targets": list(targets), "mode": mode,
            "action_type": action, "then_go": then_go, "with": list(with_)}


def plan(*steps, world=()):
    return {"world_events": list(world), "steps": [dict(s, step_id=i + 1) for i, s in enumerate(steps)]}


def campus(st):
    """K25 with a real map: the canteen is 10 minutes from room 302, its water counter one minute from it.
    Bình waits at the counter."""
    locs = st["locations"]
    locs["can_tin"]["adjacent"] = [{"to": "phong_302", "travel_min": 10}]
    locs["quay_nuoc"] = {"id": "quay_nuoc", "name": "Quầy Nước", "parent": "can_tin", "travel_min": 1}
    st["entities"][BINH]["location_id"] = "quay_nuoc"


class Run:
    """One player turn through route_v3_turn with a scripted Logic answer."""

    def __init__(self, direction, text='"Ánh ơi, phần giải pháp chốt chưa?"', *, options=None, state_edit=None, force=None,
                 direct_fn=None, **kw):
        self.pack = make_k25_pack()
        self.direct_fn = direct_fn or (lambda p, s, h: {})
        self.state = presence.ensure_v3_state(self.pack, {})
        if state_edit:
            state_edit(self.state)
        self.prompts = []
        self.options = {"chain_max": 2, **(options or {})}
        proposal = _proposal(direction, **kw)

        def extract(system, user):
            self.prompts.append((system, json.loads(user)))
            return copy.deepcopy(proposal), 0.0

        self.history = [{"turn_id": 1, "speaker": "user", "content": text}]
        self.decision, self.state, _ = v3_pipeline.route_v3_turn(
            "", "", "", self.pack, self.state, self.history, source="user", new_user_turn=True,
            options=self.options, extract_fn=extract, direct_fn=self.direct_fn, force=force,
        )

    @property
    def meta(self):
        return self.decision["v3_meta"]

    @property
    def script(self):
        return [s["actor"] for s in (self.meta["direction"] or {}).get("steps") or []]

    @property
    def queue(self):
        """Actors of the steps still to play."""
        q = self.state.get("script_queue") or {}
        return [s["actor"] for s in (q.get("steps") or [])[int(q.get("cursor") or 0):]]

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
            options=self.options, direct_fn=self.direct_fn,
        )
        return self.decision


class PromptAndPayload(unittest.TestCase):
    def test_director_on_by_default(self):
        run = Run(None)
        system, payload = run.prompts[0]
        self.assertIn("ĐẠO DIỄN", system)
        self.assertIn("steps: Step[]", system)
        self.assertIn("action_type:", system)
        self.assertNotIn("note:", system)
        self.assertEqual(payload["max_steps"], 6)
        self.assertEqual(payload["cast_state"][HIEN]["location_id"], "can_tin")
        self.assertNotIn("secret", json.dumps(payload["cast_state"], ensure_ascii=False).lower())

    def test_director_off_keeps_plain_logic(self):
        run = Run(plan(step(NGAN)), options={"use_director": False})
        system, payload = run.prompts[0]
        self.assertNotIn("ĐẠO DIỄN", system)
        self.assertNotIn("cast_state", payload)
        self.assertIsNone(run.meta["direction"])
        self.assertEqual(run.decision["speaker"], ANH)

    def test_script_off_keeps_world_events_only(self):
        run = Run(plan(step(NGAN), step(ANH), world=[{"kind": "mood", "actor": ANH, "mood": "angry"}]),
                  options={"director_script": False})
        system, payload = run.prompts[0]
        self.assertIn("ĐẠO DIỄN", system)
        self.assertNotIn("steps: Step[]", system)
        self.assertNotIn("max_steps", payload)
        self.assertEqual(run.state["entities"][ANH]["mood"], "angry")
        self.assertEqual(run.script, [])
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertNotIn("script_queue", run.state)

    def test_no_direction_runs_as_before(self):
        run = Run(None)
        self.assertIsNone(run.meta["direction"])
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertNotIn("script_queue", run.state)


class WriterGetsNoAttitude(unittest.TestCase):
    def test_writer_line_is_mechanical(self):
        raw = plan(step(ANH))
        raw["steps"][0]["note"] = "từ chối thẳng thừng, khinh bỉ"  # a field outside the contract
        run = Run(raw)
        note = run.decision["director_note"]
        self.assertNotIn("Ý đồ", note)
        self.assertNotIn("khinh bỉ", note)
        self.assertIn("Việc của nhịp này", note)
        self.assertIn("tự quyết theo tính cách", note)

    def test_unknown_action_type_becomes_react(self):
        run = Run(plan(step(ANH), dict(step(NGAN), action_type="refuse_rudely")))
        self.assertEqual(run.meta["direction"]["steps"][1]["action_type"], "react")
        self.assertTrue(any("action_type lạ" in d for d in run.meta["direction"]["dropped"]))


class SpokenToMayAnswer(unittest.TestCase):
    """The plan never silences the person the player just spoke to (live: Gemma as Logic planned 'act'
    for 45% of the questions, and the writer dropped the answer it had drafted)."""

    def _first(self, *steps, **kw):
        run = Run(plan(*steps), **kw)
        return run, run.meta["direction"]["steps"][0]

    def test_a_question_gets_a_spoken_step(self):
        run, first = self._first(step(ANH, action="react", mode="act"))
        self.assertEqual((first["mode"], first["action_type"], first["targets"]), ("speak", "reply", ["user"]))
        note = run.decision["director_note"]
        self.assertIn("đáp lại Nem", note)
        self.assertNotIn("không nói thành lời", note)

    def test_without_targets_the_answer_goes_to_the_player(self):
        _, first = self._first(step(ANH, action="observe", mode="act", targets=()))
        self.assertEqual((first["mode"], first["action_type"], first["targets"]), ("speak", "reply", ["user"]))

    def test_a_text_is_never_answered_by_a_wordless_text(self):
        _, first = self._first(step(HIEN, location="can_tin", via="text", action="react", mode="act"),
                               text='*Tôi nhắn tin cho Hiển.* "Mày đang ở đâu đó?"', targets=(HIEN,), text_state="remote_dm")
        self.assertEqual((first["actor"], first["via"], first["mode"], first["action_type"]), (HIEN, "text", "speak", "reply"))

    def test_an_act_toward_someone_may_still_be_answered_in_words(self):
        # Nothing was said: the step stays a reaction, but the character is free to speak.
        _, first = self._first(step(ANH, action="react", mode="act"), text="*Tôi đặt lon nước xuống trước mặt Ánh.*")
        self.assertEqual((first["mode"], first["action_type"]), ("speak", "react"))

    def test_only_the_first_step_of_the_addressee_changes(self):
        run = Run(plan(step(ANH), step(NGAN, action="observe", mode="act", targets=(ANH,)),
                       step(ANH, action="prepare", mode="act", targets=())))
        steps = run.meta["direction"]["steps"]
        self.assertEqual([(s["actor"], s["mode"]) for s in steps], [(ANH, "speak"), (NGAN, "act"), (ANH, "act")])


class Queue(unittest.TestCase):
    def test_steps_pick_speaker_and_fill_the_queue(self):
        run = Run(plan(step(ANH), step(NGAN, targets=(ANH,), action="observe", mode="act")))
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual(run.decision["speaker_why"], "director")
        q = run.state["script_queue"]
        self.assertEqual((q["cursor"], q["status"]), (1, "running"))
        self.assertEqual(run.queue, [NGAN])
        self.assertTrue(all(s.get("label") for s in q["steps"]))
        self.assertNotIn(NGAN, [a["id"] for a in run.decision["_ambient"]])
        handoff = run.commit()["handoff"]
        self.assertEqual((handoff["next_speaker"], handoff["scripted"], handoff["step_index"]), (NGAN, True, 1))
        dec = run.chain()
        self.assertIn("không nói thành lời", dec["director_note"])
        self.assertEqual(dec["reaction_toward"], ANH)
        handoff = run.commit()["handoff"]
        self.assertEqual(handoff["stop_reason"], "script_complete")
        self.assertEqual(run.state["script_queue"]["status"], "done")

    def test_queue_event_lists_what_is_left(self):
        run = Run(plan(step(ANH), step(NGAN), step(ANH)))
        ev = director.queue_event(run.state, active=0)
        self.assertEqual([s["index"] for s in ev["steps"]], [0, 1, 2])
        self.assertEqual(ev["active_step"], 0)
        run.commit()
        ev = director.queue_event(run.state)
        self.assertEqual([s["index"] for s in ev["steps"]], [1, 2])
        self.assertIn("Ngân · Phòng Học Nhóm 302", ev["steps"][0]["label"])

    def test_director_can_reorder_who_answers(self):
        run = Run(plan(step(NGAN), step(ANH)))
        self.assertEqual(run.decision["speaker"], NGAN)
        self.assertEqual(run.queue, [ANH])

    def test_someone_who_did_not_hear_cannot_take_a_step(self):
        run = Run(plan(step(HIEN, location="can_tin")))
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual(run.script, [ANH])  # the engine's own step for the addressee
        self.assertTrue(any("chưa nhận được tin" in d for d in run.meta["direction"]["dropped"]))

    def test_muted_character_never_takes_a_step(self):
        run = Run(plan(step(NGAN)), state_edit=lambda st: st.__setitem__("director_muted", [NGAN]))
        self.assertNotEqual(run.decision["speaker"], NGAN)

    def test_forced_speaker_stays_first(self):
        run = Run(plan(step(NGAN), step(ANH, action="relay_order")), force=ANH)
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual(run.queue, [NGAN])

    def test_direct_addressee_left_out_gets_a_step_first(self):
        run = Run(plan(step(NGAN)))
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual(run.queue, [NGAN])

    def test_one_character_takes_several_steps(self):
        run = Run(plan(step(ANH), step(NGAN, targets=(ANH,)), step(ANH, targets=(NGAN,))))
        self.assertEqual(run.queue, [NGAN, ANH])
        run.commit()
        run.chain()
        self.assertEqual(run.commit()["handoff"]["next_speaker"], ANH)
        self.assertEqual(run.chain(ANH)["reaction_toward"], NGAN)

    def test_script_runs_past_chain_max(self):
        run = Run(plan(*(step(c) for c in (ANH, NGAN, ANH, NGAN))), options={"chain_max": 1})
        self.assertEqual(run.queue, [NGAN, ANH, NGAN])
        for _ in range(3):
            self.assertTrue(run.commit()["handoff"]["next_speaker"])
            run.chain()
        self.assertIsNone(run.commit()["handoff"]["next_speaker"])

    def test_chain_off_means_no_script(self):
        run = Run(plan(step(NGAN), step(ANH)), options={"chain_max": 0})
        self.assertNotEqual(run.decision["speaker_why"], "director")

    def test_script_capped(self):
        run = Run(plan(*(step(c) for c in (ANH, NGAN) * 5)))
        self.assertEqual(len(run.script), 6)

    def test_new_player_message_drops_the_old_queue(self):
        run = Run(plan(step(ANH), step(NGAN)))
        run.commit()
        run.history.append({"turn_id": 9, "speaker": "user", "content": '"Thôi khỏi."'})
        run.decision, run.state, _ = v3_pipeline.route_v3_turn(
            "", "", "", run.pack, run.state, run.history, source="user", new_user_turn=True,
            options={"chain_max": 2}, extract_fn=lambda s, u: (_proposal(None), 0.0), direct_fn=lambda p, s, h: {},
        )
        self.assertNotIn("script_queue", run.state)


class StepOutsideThePrivateFrame(unittest.TestCase):
    """The player whispers to Ánh; Ngân, in the same room but outside the whisper, has the next step.
    Her step plays: the frame of the last message does not decide who may take a scripted step."""

    def test_bystander_step_plays(self):
        run = Run(plan(step(ANH), step(NGAN, targets=("user", ANH), action="react", mode="act")),
                  text_state="private_whisper")
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual(run.commit()["handoff"]["next_speaker"], NGAN)
        dec = run.chain()
        self.assertEqual(dec["speaker"], NGAN)
        self.assertEqual(dec["v3_meta"]["director_beat"]["index"], 1)
        self.assertIn(NGAN, run.commit()["witnesses"])


class PauseContinueRetry(unittest.TestCase):
    """Each message is saved with the state from just before it, so that state holds its step's cursor."""

    def test_continue_after_a_stop_plays_the_waiting_step(self):
        run = Run(plan(step(ANH), step(NGAN), step(ANH)))
        run.commit()
        before_step_1 = copy.deepcopy(run.state)
        run.chain()  # step 1 starts ... and is stopped: its state is thrown away
        run.state = before_step_1
        run.state["script_queue"]["status"] = "paused"
        run.history = run.history[:2]
        dec = run.chain(NGAN)
        self.assertEqual(dec["v3_meta"]["director_beat"]["index"], 1)
        self.assertEqual(run.state["script_queue"]["status"], "running")
        self.assertEqual(run.commit()["handoff"]["next_speaker"], ANH)

    def test_redo_from_a_step_replays_it_and_keeps_going(self):
        run = Run(plan(step(ANH), step(NGAN), step(ANH)))
        run.commit()
        snapshot = copy.deepcopy(run.state)  # what the server saves with step 1's message
        history_before = copy.deepcopy(run.history)
        run.chain()
        run.commit('"Lần một."')
        run.chain()
        run.commit()
        self.assertEqual(run.state["script_queue"]["status"], "done")
        # Redo step 1: back to its snapshot, same speaker, then the rest follows.
        run.state, run.history = snapshot, history_before
        dec = run.chain(NGAN)
        self.assertEqual(dec["v3_meta"]["director_beat"]["index"], 1)
        self.assertEqual(run.commit('"Lần hai."')["handoff"]["next_speaker"], ANH)

    def test_a_forced_speaker_does_not_eat_a_step(self):
        run = Run(plan(step(ANH), step(NGAN)))
        run.commit()
        dec = run.chain(ANH)  # someone else was forced in (/say)
        self.assertNotIn("director_beat", dec["v3_meta"])
        self.assertEqual(run.commit()["handoff"]["next_speaker"], NGAN)


class WorldEvents(unittest.TestCase):
    def test_mood_and_bond_go_through_the_bank(self):
        run = Run(plan(world=[
            {"kind": "mood", "actor": ANH, "mood": "angry"},
            {"kind": "mood", "actor": NGAN, "mood": "furious"},
            {"kind": "bond", "actor": ANH, "toward": "user", "axis": "friction", "dir": "up"},
        ]))
        self.assertEqual(run.state["entities"][ANH]["mood"], "angry")
        self.assertEqual(run.state["relationships"]["edges"][ANH]["user"]["friction"], 4)
        self.assertTrue(any("furious" in d for d in run.meta["direction"]["dropped"]))

    def test_happening_is_witnessed_where_the_player_is(self):
        run = Run(plan(world=[{"kind": "happening", "text": "Đèn phòng chập chờn rồi tắt phụt"}]))
        evs = [e for e in run.history[0]["events"] if e.get("kind") == "director_event"]
        self.assertEqual(len(evs), 1)
        self.assertIn(ANH, evs[0]["witnesses"])
        self.assertNotIn(HIEN, evs[0]["witnesses"])
        self.assertIn("Đèn phòng chập chờn", run.decision["director_note"])

    def test_far_arrival_sets_off_in_transit(self):
        run = Run(plan(world=[{"kind": "arrive", "actor": HIEN}]), state_edit=campus)
        ent = run.state["entities"][HIEN]
        self.assertEqual((ent["presence_mode"], ent["transit"]["to"]), ("in_transit", "phong_302"))

    def test_near_arrival_is_there_at_once(self):
        def edit(st):
            campus(st)
            st["locations"]["can_tin"]["adjacent"] = [{"to": "phong_302", "travel_min": 2}]
        run = Run(plan(step(ANH), step(HIEN), world=[{"kind": "arrive", "actor": HIEN}]), state_edit=edit)
        self.assertEqual(run.where(HIEN), "phong_302")
        self.assertEqual(run.queue, [HIEN])

    def test_move_elsewhere(self):
        run = Run(plan(world=[{"kind": "move", "actor": BINH, "to": "can_tin"}]), state_edit=campus)
        self.assertEqual(run.where(BINH), "can_tin")

    def test_arrive_for_someone_present_is_dropped(self):
        run = Run(plan(world=[{"kind": "arrive", "actor": ANH}]))
        self.assertEqual(run.meta["direction"]["world"], [])
        self.assertTrue(run.meta["direction"]["dropped"])

    def test_leave_of_someone_with_a_step_waits_for_the_step(self):
        run = Run(plan(step(ANH), step(NGAN, action="react"), world=[{"kind": "leave", "actor": NGAN, "to": "can_tin"}]),
                  state_edit=campus)
        self.assertEqual(run.where(NGAN), "phong_302")
        run.commit()
        dec = run.chain()
        self.assertIn("rời đi tới Căn Tin", dec["director_note"])
        run.commit('"Tự mà làm."')
        self.assertEqual(run.state["entities"][NGAN]["presence_mode"], "in_transit")


class ChainOfOrders(unittest.TestCase):
    """The player tells Ánh to have Hiền (canteen) bring Bình (water counter) up: one queue plays it all."""

    TEXT = '"Ánh gọi Hiền dưới căn tin, bảo nó dắt Bình lên đây cho tôi."'
    STEPS = [
        step(ANH),
        step(ANH, via="call", targets=(HIEN,), action="relay_order"),
        step(HIEN, location="can_tin", via="call", targets=(ANH,)),
        step(HIEN, location="quay_nuoc", targets=(BINH,), action="summon"),
        step(BINH, location="quay_nuoc", targets=(HIEN,), action="react", then_go="phong_302", with_=(HIEN,)),
    ]

    def _run(self, steps=None):
        return Run(plan(*copy.deepcopy(steps or self.STEPS)), text=self.TEXT, state_edit=campus)

    def test_whole_chain_passes(self):
        run = self._run()
        self.assertEqual(len(run.script), 5, run.meta["direction"]["dropped"])
        self.assertEqual(run.decision["speaker"], ANH)
        self.assertEqual(run.queue, [ANH, HIEN, HIEN, BINH])
        labels = [s["label"] for s in run.state["script_queue"]["steps"]]
        self.assertEqual(labels[1], "Ngọc Ánh · gọi điện → truyền lệnh cho Minh Hiển")
        self.assertEqual(labels[3], "Minh Hiển · Quầy Nước → gọi Thanh Bình ra")

    def test_it_plays_step_by_step(self):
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
        steps = self.STEPS[:3] + [step(HIEN, location="can_tin", targets=(BINH,), action="summon")]
        run = self._run(steps)
        self.assertEqual(run.meta["direction"]["steps"][3]["location"], "quay_nuoc")
        self.assertEqual(run.meta["direction"]["steps"][3]["targets"], [BINH])

    def test_news_cannot_jump_the_queue(self):
        run = self._run([self.STEPS[0], self.STEPS[4], self.STEPS[1]])  # Bình acts before anyone told him
        self.assertEqual(run.script, [ANH, ANH])
        self.assertTrue(any("chưa nhận được tin" in d for d in run.meta["direction"]["dropped"]))

    def test_nobody_is_in_two_places(self):
        run = self._run(self.STEPS + [step(HIEN, location="phong_302")])
        self.assertEqual(len(run.script), 5)
        self.assertTrue(any("đang trên đường" in d for d in run.meta["direction"]["dropped"]))

    def test_far_walk_inside_a_step_is_dropped(self):
        run = self._run(self.STEPS[:3] + [step(HIEN, location="phong_302")])
        self.assertEqual(len(run.script), 3)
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


class Unit(unittest.TestCase):
    def test_parse_rejects_garbage(self):
        pack = make_k25_pack()
        st = presence.ensure_v3_state(pack, {})
        self.assertIsNone(director.parse("nope", pack, st, {}))
        got = director.parse({"world_events": [{"kind": "explode"}], "steps": [{"actor": "ghost"}]}, pack, st, {})
        self.assertEqual((got["world"], got["steps"]), ([], []))
        self.assertEqual(len(got["dropped"]), 2)

    def test_parse_fills_defaults_and_orders_by_step_id(self):
        pack = make_k25_pack()
        st = presence.ensure_v3_state(pack, {})
        got = director.parse({"steps": [
            {"step_id": 2, "actor": NGAN, "action_type": "observe"},
            {"step_id": 1, "actor": ANH, "targets": "user", "via": "fax", "then_go": "mars", "action_type": "reply"},
        ]}, pack, st, {})
        first = got["steps"][0]
        self.assertEqual((first["actor"], first["location"], first["via"], first["targets"], first["then_go"]),
                         (ANH, "phong_302", "in_person", ["user"], None))

    def test_call_step_with_no_one_on_the_line_is_dropped(self):
        run = Run(plan(step(ANH), step(NGAN, via="call", targets=())))
        self.assertEqual(run.queue, [])


if __name__ == "__main__":
    unittest.main()


class QueueStore(unittest.TestCase):
    """Stop pauses the saved queue at its cursor; cancel drops it; both move the revision on."""

    def setUp(self):
        import os
        import tempfile
        from rplab.storage import db
        self.db = db
        self.path = os.path.join(tempfile.mkdtemp(), "q.db")
        db.init_db(self.path)
        state = {"simulation_revision": 0,
                 "script_queue": {"id": "q1", "steps": [{"actor": ANH}, {"actor": NGAN}], "cursor": 1, "status": "running"}}
        db.upsert_session("s1", "group", "t", {}, state, [], db_path=self.path)

    def test_stop_then_cancel(self):
        st = self.db.set_script_queue_status("s1", "paused", db_path=self.path)
        self.assertEqual((st["script_queue"]["status"], st["script_queue"]["cursor"], st["simulation_revision"]), ("paused", 1, 1))
        st = self.db.set_script_queue_status("s1", "cancelled", db_path=self.path)
        self.assertEqual(st["script_queue"]["status"], "cancelled")
        self.assertIsNone(self.db.set_script_queue_status("s1", "paused", db_path=self.path))

    def test_cancel_registry(self):
        from web import server
        server.cancel_turn("r-1")
        self.assertTrue(server.turn_cancelled("r-1"))
        self.assertFalse(server.turn_cancelled("r-2"))


class PovBlock(unittest.TestCase):
    """The writer sees the scene from the speaker's side: people around, bonds in words, drive."""

    def test_block_in_words_and_reaches_the_writer(self):
        from rplab.pipeline import compiler, pov
        run = Run(plan(step(ANH)))
        st = run.state
        st["entities"][ANH]["mood"] = "flustered"
        st["relationships"]["edges"][ANH][NGAN] = {"level": 90, "trust": 30, "friction": 70, "tag": "bạn cùng phòng hay soi mói"}
        hist = run.history + [
            {"turn_id": 2, "speaker": NGAN, "content": '*Ngân khoanh tay đứng tựa cửa.* "Hai người nói gì đó?"',
             "witnesses": ["user", ANH, NGAN]},
            {"turn_id": 3, "speaker": "user", "content": '"Kệ nó."', "witnesses": ["user", ANH, NGAN]},
        ]
        block = pov.pov_block(run.pack, st, hist, {"reaction_toward": "user"}, speaker=ANH, around=["user", NGAN])
        self.assertIn("rất thân, không tin lắm, đang căng thẳng", block)
        self.assertIn("bạn cùng phòng hay soi mói", block)
        self.assertIn("Vừa rồi: Ngân khoanh tay đứng tựa cửa.", block)
        self.assertIn("bối rối", block)
        self.assertNotRegex(block, r"\d+/100")
        sections = v3_pipeline.build_v3_context_sections(run.pack, st, hist, {**run.decision, "speaker": ANH})
        self.assertIn("GÓC NHÌN CỦA", sections["pov_block"])
        msgs = compiler.compile_context_4zones(run.pack, st, hist, {**run.decision, "speaker": ANH}, v3_pack=sections)
        self.assertIn("GÓC NHÌN CỦA", msgs[-1]["content"])

    def test_bond_words(self):
        from rplab.pipeline import pov
        self.assertEqual(pov.bond_words({"level": 50, "trust": 50, "friction": 0}), "quen biết")
        self.assertEqual(pov.bond_words(None), "chưa có quan hệ rõ")


class EmbedQueryMemo(unittest.TestCase):
    """The same query is embedded once per process (each round trip is 1.5-2.5 s)."""

    def test_network_embedder_asks_once(self):
        from rplab.epistemic import embeddings as emb
        calls = []
        e = emb.OpenRouterEmbedder(api_key="k", model="memo-test-model")
        e.embed_texts = lambda texts: calls.append(texts) or [[1.0, 0.0]]
        emb._QUERY_MEMO.clear()
        self.assertEqual(emb.HybridRetriever.embed_query("tình huống hiện tại", e), [1.0, 0.0])
        self.assertEqual(emb.HybridRetriever.embed_query(" tình huống hiện tại ", e), [1.0, 0.0])
        self.assertEqual(len(calls), 1)
        emb._QUERY_MEMO.clear()


class SecretWatcher(unittest.TestCase):
    """The player and Ánh are alone in a secluded spot; Ngân, there too, has an observe step. She is
    secretly watching: from then on she sees and hears them, and they do not know she is there.
    (Live bug: Mai kept reacting to what she saw three turns earlier, everything after was a cue.)"""

    def setUp(self):
        self.run = Run(plan(step(ANH), step(NGAN, targets=("user", ANH), action="react", mode="act")),
                       text_state="intimate_secluded")
        self.user_ev = self.run.history[0]["events"][-1]
        self.run.commit()
        self.dec = self.run.chain()

    def test_watcher_sees_and_the_watched_do_not_know(self):
        run = self.run
        self.assertNotIn(NGAN, self.user_ev["witnesses"])  # not watching yet
        self.assertEqual(self.dec["speaker"], NGAN)
        watch = run.commit('*Ngân nép sau tảng đá, nín thở.*')
        self.assertEqual(watch["witnesses"], [NGAN, "user"])  # Ánh does not see her
        # The private frame stays; what Ánh and the player do next reaches Ngân in full.
        self.assertEqual(run.state["interaction_frame"]["state_id"], "intimate_secluded")
        w, o, _ = continuity.compute_reception(run.pack, run.state, "intimate_secluded", "user", [ANH])
        self.assertIn(NGAN, w)
        self.assertNotIn(NGAN, o)
        # Ánh's writer is not told Ngân is with her; Ngân's writer is told she is watching.
        anh = v3_pipeline.build_v3_context_sections(run.pack, run.state, run.history, {**run.decision, "speaker": ANH})
        self.assertNotIn("Ngân", anh["world_awareness"])
        self.assertNotIn(NGAN, anh["local_others"])
        ngan = v3_pipeline.build_v3_context_sections(run.pack, run.state, run.history, {**run.decision, "speaker": NGAN})
        self.assertIn("đang lén nhìn", ngan["world_awareness"])

    def test_watching_ends_with_the_frame(self):
        run = self.run
        run.commit('*Ngân nép sau tảng đá.*')
        run.state["entities"][ANH]["location_id"] = "can_tin"
        presence.prune_watchers(run.state, continuity.get_active_frame(run.pack, run.state))
        self.assertNotIn("watchers", run.state)


class SideScene(unittest.TestCase):
    """Ánh pulls Ngân aside in the room the player is in: a private scene of their own, without the
    player, next to the player's frame. The player only sees two people talking in a corner."""

    def test_aside_between_two_characters(self):
        run = Run(plan(step(ANH, via="aside", targets=(NGAN,)), step(NGAN, targets=(ANH,)),
                       step(NGAN, targets=("user",))))
        first = run.commit('"Ra đây tao nói cái này."')
        self.assertEqual(first["witnesses"], [ANH, NGAN])
        self.assertEqual(run.state["side_scenes"][0]["participants"], [ANH, NGAN])
        self.assertEqual(run.state["interaction_frame"]["state_id"], "public_room")  # the player's frame stays
        self.assertIn("side_scenes", director.payload_extras(run.pack, run.state))
        # Ngân answers Ánh face to face: still between the two of them.
        dec = run.chain()
        self.assertEqual(dec["speaker"], NGAN)
        self.assertEqual(dec["v3_meta"]["director_beat"]["via"], "aside")
        self.assertEqual(sorted(run.commit('"Thật hả?"')["witnesses"]), sorted([NGAN, ANH]))
        # She turns to the player out loud: the side scene is over.
        run.chain()
        self.assertIn("user", run.commit('"Không có gì đâu."')["witnesses"])
        self.assertNotIn("side_scenes", run.state)


class LessRigidReception(unittest.TestCase):
    def test_people_around_see_the_gesture_not_the_words(self):
        from rplab.epistemic import projection
        hist = [{"turn_id": 1, "speaker": ANH, "content": "x", "events": [{
            "actor_id": ANH, "delivery_state": "private_whisper",
            "text": '*Ánh ghé sát tai Ngân, kể chuyện con Vy.* "Nó cặp với thầy."',
            "witnesses": [ANH, NGAN], "observers": [BINH]}]}]
        seen = projection.project_history(hist, [BINH], perspective="witness")[0]["content"]
        self.assertIn("Thấy: Ánh ghé sát tai Ngân.", seen)
        self.assertNotIn("Vy", seen)
        self.assertNotIn("thầy", seen)

    def test_logic_can_declare_a_watcher(self):
        run = Run(plan(step(ANH), world=[{"kind": "watch", "actor": NGAN, "watched": [ANH, "user"]}]),
                  text_state="intimate_secluded")
        self.assertEqual(presence.watchers_of(run.state, run.where(ANH), [ANH]), [NGAN])
        w, _, _ = continuity.compute_reception(run.pack, run.state, "intimate_secluded", "user", [ANH])
        self.assertIn(NGAN, w)

    def test_a_scripted_step_moves_the_clock_and_travellers(self):
        run = Run(plan(step(ANH), step(NGAN)))
        run.commit()
        run.state["entities"][BINH].update({"presence_mode": "in_transit",
                                             "transit": {"from": "can_tin", "to": "phong_302", "remaining_min": 5}})
        before = dict(run.state["clock"])
        run.chain()
        self.assertNotEqual(run.state["clock"], before)
        self.assertEqual(run.state["entities"][BINH]["transit"]["remaining_min"], 3)  # one dialogue beat: 2 min


class OffscreenPulse(unittest.TestCase):
    """Every story hour, one call moves on everyone away from the player (not someone with them)."""

    def test_one_call_for_all_absent_then_applied(self):
        from rplab.pipeline import offscreen, pov
        run = Run(plan(step(ANH)))
        st = run.state
        st["entities"][BINH]["location_id"] = "can_tin"
        st["entities"][NGAN]["location_id"] = "can_tin"
        away = offscreen.absent(run.pack, st)
        self.assertIn(BINH, away)
        self.assertNotIn(ANH, away)
        self.assertTrue(offscreen.due(run.pack, st))  # never pulsed: due at once
        calls = []

        def fake(system, user):
            calls.append(json.loads(user))
            return {"updates": [
                {"id": BINH, "doing": "Bình ngồi ăn mì, lướt điện thoại.", "continues": False, "location_id": "can_tin"},
                {"id": ANH, "doing": "bỏ đi", "location_id": "can_tin"},  # with the player: ignored
                {"id": NGAN, "doing": "Ngân về phòng tắm rửa.", "location_id": "phong_302"},  # not into the player's scene
            ]}, 0.0001
        res = offscreen.run(run.pack, st, run.history, fake)
        self.assertEqual(len(calls), 1)
        self.assertEqual({c["id"] for c in calls[0]["characters"]}, set(away))
        offscreen.apply(run.pack, st, res)
        self.assertEqual(offscreen.doing_of(st, BINH), "Bình ngồi ăn mì, lướt điện thoại.")
        self.assertEqual(offscreen.doing_of(st, ANH), "")
        self.assertEqual(st["entities"][NGAN]["location_id"], "can_tin")
        self.assertEqual(offscreen.doing_of(st, NGAN), "")
        self.assertFalse(offscreen.due(run.pack, st))  # next one in an hour
        self.assertEqual(director.payload_extras(run.pack, st)["cast_state"][BINH]["doing"], "Bình ngồi ăn mì, lướt điện thoại.")
        block = pov.pov_block(run.pack, st, run.history, {}, speaker=BINH, around=[])
        self.assertIn("ăn mì", block)


class ChainFollower(unittest.TestCase):
    """The second speaker of a chain gets a task of its own, not the first speaker's task again."""

    def test_second_step_is_told_not_to_answer_again_or_echo(self):
        from rplab.pipeline import compiler
        run = Run(plan(step(ANH), step(NGAN)))
        self.assertNotIn("vừa lên tiếng ngay trước", run.decision["director_note"])
        run.commit('*Ánh gật đầu.* "Chốt rồi, phương án hai nha. Mai nộp luôn cho thầy."')
        dec = run.chain()
        note = dec["director_note"]
        self.assertIn("đáp lại", note)
        self.assertIn("vừa lên tiếng ngay trước", note)
        self.assertIn("không đáp lại lần nữa", note)
        # The inner stance is toward the step's target (the player), not the previous speaker.
        self.assertEqual(dec["reaction_toward"], "user")
        ap = dec.get("_v3_appraisal")
        if isinstance(ap, dict):
            self.assertEqual(ap.get("toward"), "user")
        sections = v3_pipeline.build_v3_context_sections(run.pack, run.state, run.history, dec)
        msgs = compiler.compile_context_4zones(run.pack, run.state, run.history, dec, v3_pack=sections)
        z4 = msgs[-1]["content"]
        self.assertIn("Chốt rồi, phương án hai nha.", z4.split("[TRÁNH LẶP")[1])
        self.assertIn("không nói lại", z4)
        self.assertIn("chưa lên tiếng", sections["pov_block"])

    def test_only_a_watching_step_forbids_quoted_lines(self):
        ban = "không có câu thoại nào trong ngoặc kép"
        run = Run(plan(step(ANH), step(NGAN, targets=(ANH,), action="observe", mode="act")))
        run.commit()
        self.assertIn(ban, run.chain()["director_note"])
        # Any other silent step leans on action; whether there is something to say is the character's call.
        run = Run(plan(step(ANH), step(NGAN, targets=(ANH,), action="react", mode="act")))
        run.commit()
        note = run.chain()["director_note"]
        self.assertNotIn(ban, note)
        self.assertIn("nghiêng về hành động", note)

    def test_own_lines_are_listed_even_after_one_message(self):
        from rplab.pipeline import compiler
        hist = [
            {"speaker": "user", "content": '"Đi không?"'},
            {"speaker": ANH, "content": '*Ánh cười.* "Đi chứ, không là bà Thảo mắng thiệt đó."'},
            {"speaker": "user", "content": '"Ừ."'},
        ]
        block = compiler._repetition_guard(hist, ANH, "Ánh")
        self.assertIn('"Đi chứ, không là bà Thảo mắng thiệt đó."', block)
        self.assertEqual(compiler._repetition_guard(hist[:1], ANH, "Ánh"), "")

    def test_chain_previous(self):
        pack = make_k25_pack()
        hist = [{"speaker": "user", "content": "a"}, {"speaker": ANH, "content": "b"}]
        self.assertEqual(v3_pipeline._chain_previous(pack, hist, NGAN, False), ANH)
        self.assertIsNone(v3_pipeline._chain_previous(pack, hist, NGAN, True))
        self.assertIsNone(v3_pipeline._chain_previous(pack, hist, ANH, False))


class GroupTextFromLogic(unittest.TestCase):
    """A text to the group with its content in quotes reaches the group, not the room (live bug #86)."""

    MSG = '*Tôi chia bia, lạc rồi nhắn tin cho group chung, tag @Hiển và @Ánh.*\n"Đem thịt nướng vô đi mấy ní ơi! Bày xong hết rồi nè!"'

    def _validate(self, proposal, from_logic):
        pack = make_k25_pack()
        st = presence.ensure_v3_state(pack, {})
        return continuity.validate_stage1_proposal(pack, st, self.MSG, proposal, from_logic=from_logic)

    def test_logic_reading_stands(self):
        prop = {"continuity_action": "switch_state",
                "events": [{"text": self.MSG, "delivery_state": "remote_group", "target_ids": [HIEN, ANH]}]}
        res = self._validate(prop, True)
        self.assertEqual([e["delivery_state"] for e in res["events"]], ["remote_group"])
        self.assertIn(HIEN, res["events"][0]["witnesses"])  # Hiển is at the canteen and reads it

    def test_keyword_fallback_reads_a_group_text_too(self):
        res = self._validate({}, False)
        self.assertTrue(res["events"])
        self.assertTrue(all(e["delivery_state"] == "remote_group" for e in res["events"]))
        self.assertTrue(all(HIEN in e["witnesses"] for e in res["events"]))

    def test_cues(self):
        pack = make_k25_pack()
        self.assertEqual(continuity.detect_explicit_state_cues(pack, "*nhắn tin cho cả nhóm*")[0], ["remote_group"])
        self.assertEqual(continuity.detect_explicit_state_cues(pack, "*nhắn tin cho Ánh*")[0], ["remote_dm"])
