"""What a character was asked to do stays owed until it is done (rplab/world/commitments.py).

Live run 2026-12-17: the player asked Vy to count the chairs; Vy said she would, never did, and five
lines later, asked about it, answered "Xong rồi, 45 cái ghế". Logic only saw the last four messages and
nothing in the Writer's prompt said the task was still owed.
"""

import copy
import json
import unittest

from rplab.domains import presence
from rplab.pipeline import director, orchestrator, stage1_logic, v3_pipeline
from rplab.world import commitments
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH, NGAN = "duong_ngoc_anh", "kim_ngan"
ASK = '"Ánh ơi, lát rảnh thì đếm lại số ghế trong phòng giúp mình nha."'
CLOCK = {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0}


def _new(owner=ANH, task="đếm lại số ghế trong phòng", quote="đếm lại số ghế trong phòng giúp mình", **kw):
    return {"op": "new", "owner": owner, "for": kw.pop("for_", "user"), "task": task, "due_hours": kw.pop("due_hours", None),
            "evidence_quote": quote, **kw}


def _events(witnesses=("user", ANH, NGAN), text=ASK):
    return [{"text": text, "witnesses": list(witnesses), "delivery_state": "public_room"}]


class Module(unittest.TestCase):
    def setUp(self):
        self.pack = make_k25_pack()
        self.state = {"clock": dict(CLOCK)}

    def apply(self, ops, *, text=ASK, events=None, history=(), turn_id=1, clock=None):
        return commitments.apply_logic(self.state, self.pack, ops, user_text=text, events=events or _events(text=text),
                                       history=list(history), turn_id=turn_id, clock=clock or self.state["clock"])

    def test_a_request_in_the_players_words_becomes_an_owed_task(self):
        out = self.apply([_new()])
        [c] = self.state["commitments"]
        self.assertEqual((c["id"], c["owner"], c["requester"], c["status"]), ("c1", ANH, "user", "open"))
        self.assertEqual(out["changes"][0]["id"], "c1")
        self.assertIn(ANH, c["witnesses"])
        self.assertIn(NGAN, c["witnesses"], "everyone who heard the request knows about it")

    def test_a_task_needs_the_request_in_the_players_message(self):
        out = self.apply([_new(quote="mua giùm mình ly trà sữa")])
        self.assertEqual(self.state.get("commitments") or [], [])
        self.assertTrue(out["dropped"])

    def test_no_task_for_someone_who_did_not_hear_it(self):
        out = self.apply([_new()], events=_events(witnesses=("user", NGAN)))
        self.assertEqual(self.state.get("commitments") or [], [])
        self.assertIn("không nghe", out["dropped"][0])

    def test_the_same_task_is_not_owed_twice(self):
        self.apply([_new()])
        out = self.apply([_new(task="đếm lại số ghế")], turn_id=3)
        self.assertEqual(len(self.state["commitments"]), 1)
        self.assertIn("trùng", out["dropped"][0])

    def test_answers_move_the_status_only_with_the_owners_words(self):
        self.apply([_new()])
        history = [{"turn_id": 1, "speaker": "user", "content": ASK},
                   {"turn_id": 2, "speaker": ANH, "content": '*Ánh gật đầu.* "Ok, để mình đếm cho."'},
                   {"turn_id": 3, "speaker": "user", "content": '"Trời nóng ghê."'}]
        bad = self.apply([{"op": "update", "id": "c1", "status": "accepted", "evidence_quote": "để tớ làm liền"}],
                         text='"Trời nóng ghê."', history=history, turn_id=3)
        self.assertEqual(self.state["commitments"][0]["status"], "open")
        self.assertTrue(bad["dropped"])
        self.apply([{"op": "update", "id": "c1", "status": "accepted", "evidence_quote": "để mình đếm cho"}],
                   text='"Trời nóng ghê."', history=history, turn_id=3)
        self.assertEqual(self.state["commitments"][0]["status"], "accepted")

    def test_logic_sees_the_owners_answer_even_when_its_history_clips_it(self):
        self.apply([_new()])
        reply = ("*Ánh đang xếp tài liệu, nghe vậy thì chống nạnh nhìn Nem một lúc lâu, lắc đầu ngán ngẩm rồi mới đặt xấp giấy "
                 "xuống bàn.* " * 6 + '"Trời, việc gì cũng tới tay mình." *Ánh thở dài.* "Thôi được, lát mình đếm cho."')
        history = [{"turn_id": 1, "speaker": "user", "content": ASK}, {"turn_id": 2, "speaker": ANH, "content": reply},
                   {"turn_id": 3, "speaker": "user", "content": '"Nóng ghê."'}]
        [item] = commitments.logic_payload(self.state, history)
        self.assertEqual(item["owner_said"], "Trời, việc gì cũng tới tay mình. / Thôi được, lát mình đếm cho.")
        self.apply([{"op": "update", "id": "c1", "status": "accepted", "evidence_quote": "Thôi được, lát mình đếm cho"}],
                   text='"Nóng ghê."', history=history, turn_id=3)
        self.assertNotIn("owner_said", commitments.logic_payload(self.state, history)[0], "once answered, the reply is not repeated")

    def test_a_claim_of_done_in_the_owners_reply_counts_only_through_logic_and_its_quote(self):
        self.apply([_new()])
        out = self.apply([{"op": "update", "id": "c1", "status": "done", "evidence_quote": "xong rồi nha"}],
                         text='"Vụ lúc nãy sao rồi?"', history=[], turn_id=5)
        self.assertEqual(self.state["commitments"][0]["status"], "open")
        self.assertTrue(out["dropped"])

    def test_the_player_cancels_or_confirms(self):
        self.apply([_new()])
        text = '"Thôi khỏi đếm nha Ánh, thầy đếm rồi."'
        self.apply([{"op": "update", "id": "c1", "status": "cancelled", "evidence_quote": "Thôi khỏi đếm nha Ánh"}],
                   text=text, turn_id=3)
        c = self.state["commitments"][0]
        self.assertEqual((c["status"], c["closed_by"], c["closed_turn"]), ("cancelled", "player", 3))
        self.assertEqual(commitments.logic_payload(self.state), [])

    def test_open_tasks_expire_in_game_time(self):
        self.apply([_new()])
        later = dict(CLOCK, day=18, hour=15)
        self.apply([], clock=later, turn_id=40)
        self.assertEqual(self.state["commitments"][0]["status"], "expired")

    def test_a_dated_task_stays_open_until_well_past_its_hour(self):
        self.apply([_new(due_hours=30)])
        self.apply([], clock=dict(CLOCK, day=18, hour=15), turn_id=40)
        self.assertEqual(self.state["commitments"][0]["status"], "open")
        self.assertEqual(self.state["commitments"][0]["due_clock"]["hour"], 20)

    def test_the_player_can_owe_a_character_too(self):
        text = '"Ngân ơi, chiều mình mua bánh tráng trộn cho cậu nha."'
        self.apply([_new(owner="user", for_=NGAN, task="mua bánh tráng trộn cho Ngân", quote="chiều mình mua bánh tráng trộn cho cậu")],
                   text=text, events=_events(text=text))
        block = commitments.writer_block(self.pack, self.state, NGAN, current_turn=2)
        self.assertIn("Nem hứa với Kim Ngân", block)

    def test_writer_block_is_for_who_knows_and_says_not_done_yet(self):
        self.apply([_new()], events=_events(witnesses=("user", ANH)))
        self.state["commitments"][0]["status"] = "accepted"
        block = commitments.writer_block(self.pack, self.state, ANH, current_turn=4)
        self.assertIn("[VIỆC ĐANG NỢ", block)
        self.assertIn("đếm lại số ghế trong phòng. CHƯA LÀM.", block)
        self.assertIn("không bịa kết quả", block)
        self.assertEqual(commitments.writer_block(self.pack, self.state, NGAN, current_turn=4), "")
        self.assertEqual(commitments.writer_block(self.pack, self.state, "nguoi_dan_truyen", current_turn=4), "")

    def test_a_finished_task_stays_shown_for_a_while(self):
        self.apply([_new()])
        step = {"actor": ANH, "action_type": "work_on", "commitment": "c1"}
        commitments.on_step_commit(self.state, step, ANH, turn_id=6, text='*Ánh đếm một lượt.* "Mười hai cái."')
        self.assertIn("ĐÃ XONG (lượt #6)", commitments.writer_block(self.pack, self.state, ANH, current_turn=8))
        self.assertEqual(commitments.writer_block(self.pack, self.state, ANH, current_turn=40), "")

    def test_a_relayed_order_reaches_the_owner(self):
        self.apply([_new(owner=NGAN, task="mang thêm ghế vào phòng", quote="mang thêm ghế vào phòng")],
                   text='"Ánh nhắn Ngân mang thêm ghế vào phòng giúp mình."', events=_events(witnesses=("user", ANH, NGAN)))
        c = self.state["commitments"][0]
        c["witnesses"] = ["user", ANH]
        commitments.on_step_commit(self.state, {"actor": ANH, "action_type": "relay_order", "targets": [NGAN]}, ANH,
                                   turn_id=2, text='"Ngân ơi, mang thêm ghế vào phòng nha."')
        self.assertIn(NGAN, c["witnesses"])


def _proposal(*, ops=(), direction=None, targets=(ANH,)):
    return {
        "continuity_action": "continue", "delivery_state": "public_room", "target_ids": list(targets),
        "responder_trigger": "direct_address_single",
        "participant_roles": [{"id": t, "role": "direct_addressee", "priority": 1, "reason": ""} for t in targets],
        "sub_zone": "main_area", "time_continuity": "sequential", "action_duration_group": "dialogue_turn",
        "duration_minutes": 2, "move_to": None, "moving_companions": [], "new_location": None, "location_updates": [],
        "events": [{"segments": ["s1"], "delivery_state": "public_room", "target_ids": list(targets)}],
        "claims": [], "plans": [], "commitments": list(ops), "next_questions": [],
        **({"direction": direction} if direction is not None else {}),
    }


def _work_step(actor=ANH, cid="c1"):
    return {"step_id": 1, "actor": actor, "location": "phong_302", "via": "in_person", "targets": ["user"], "mode": "speak",
            "action_type": "work_on", "then_go": None, "with": [], "commitment": cid}


class Session:
    """Player turns through route_v3_turn with scripted Logic answers, as test_director.Run does."""

    def __init__(self):
        self.pack = make_k25_pack()
        self.state = presence.ensure_v3_state(self.pack, {})
        self.history: list[dict] = []
        self.payloads: list[dict] = []
        self.options = {"chain_max": 2}

    def say(self, text, proposal):
        def extract(system, user):
            self.payloads.append(json.loads(user))
            return copy.deepcopy(proposal), 0.0

        self.history.append({"turn_id": len(self.history) + 1, "speaker": "user", "content": text})
        self.decision, self.state, _ = v3_pipeline.route_v3_turn(
            "", "", "", self.pack, self.state, self.history, source="user", new_user_turn=True,
            options=self.options, extract_fn=extract, direct_fn=lambda p, s, h: {},
        )
        return self.decision

    def reply(self, text):
        result, self.state = v3_pipeline.commit_v3_npc_reply(self.pack, self.state, self.history, self.decision, text)
        self.history.append({k: v for k, v in result.items() if k != "speaker_name"})
        return result

    def writer_prompt(self):
        messages, _, _ = orchestrator.compile_turn(self.pack, self.state, self.history, self.decision, [], self.options)
        return "\n".join(m["content"] for m in messages if isinstance(m.get("content"), str))


class ThroughTheTurn(unittest.TestCase):
    def test_the_task_outlives_logics_history_window_and_reaches_the_writer(self):
        s = Session()
        s.say(ASK, _proposal(ops=[_new(quote="đếm lại số ghế trong phòng giúp mình")]))
        self.assertEqual(s.decision["v3_meta"]["commitments"]["changes"][0]["id"], "c1")
        s.reply('*Ánh gật gù.* "Ok, lát mình đếm cho."')
        # Logic reads every message no summary covers yet (up to HISTORY_MAX): talk long enough for the
        # request to leave its window.
        for i in range(stage1_logic.HISTORY_MAX // 2 + 1):
            s.say(('"Nóng ghê."', '"Ăn trưa chưa mọi người?"', '"Slide xong chưa?"')[i % 3], _proposal())
            s.reply('"Ừ."')
        payload = s.payloads[-1]
        self.assertNotIn("đếm lại số ghế", json.dumps(payload["recent_user_history"], ensure_ascii=False))
        self.assertEqual([c["id"] for c in payload["open_commitments"]], ["c1"])
        s.say('"Ánh ơi, vụ lúc nãy sao rồi?"', _proposal())
        prompt = s.writer_prompt()
        self.assertIn("[VIỆC ĐANG NỢ", prompt)
        self.assertIn("đếm lại số ghế trong phòng", prompt.split("[VIỆC ĐANG NỢ", 1)[1])

    def test_a_work_on_step_does_the_task_and_closes_it(self):
        s = Session()
        s.say(ASK, _proposal(ops=[_new(quote="đếm lại số ghế trong phòng giúp mình")]))
        s.reply('"Ok."')
        s.say('"Ánh ơi, đếm ghế chưa?"', _proposal(direction={"world_events": [], "steps": [_work_step()]}))
        beat = s.decision["_script_beat"]
        self.assertEqual((beat["action_type"], beat["commitment"]), ("work_on", "c1"))
        self.assertIn("đếm lại số ghế trong phòng", s.decision["director_note"])
        s.reply('*Ánh đi một vòng quanh phòng, đếm từng chiếc.* "Mười hai cái nha."')
        c = commitments.get(s.state, "c1")
        self.assertEqual((c["status"], c["closed_by"]), ("done", "director"))
        self.assertEqual(s.history[-1]["v3_meta"]["commitments"]["changes"][-1]["status"], "done")

    def test_a_reply_step_that_names_the_task_is_the_owner_doing_it(self):
        s = Session()
        s.say(ASK, _proposal(ops=[_new(quote="đếm lại số ghế trong phòng giúp mình")]))
        s.reply('"Ok."')
        s.say('"Ánh ơi, vụ lúc nãy sao rồi?"', _proposal(direction={"world_events": [], "steps": [dict(_work_step(), action_type="reply")]}))
        self.assertEqual((s.decision["_script_beat"]["action_type"], s.decision["_script_beat"]["commitment"]), ("work_on", "c1"))

    def test_work_on_for_someone_elses_task_is_dropped(self):
        s = Session()
        s.say(ASK, _proposal(ops=[_new(quote="đếm lại số ghế trong phòng giúp mình")]))
        s.reply('"Ok."')
        s.say('"Ngân ơi, giúp Ánh với."', _proposal(targets=(NGAN,), direction={"world_events": [], "steps": [_work_step(actor=NGAN)]}))
        # Not her task: the step falls back to answering the player, who was talking to her.
        self.assertEqual(s.decision["_script_beat"]["action_type"], "reply")
        self.assertTrue(any("work_on" in d for d in s.decision["v3_meta"]["direction"]["dropped"]))
        self.assertEqual(commitments.get(s.state, "c1")["status"], "open")

    def test_logic_and_director_are_told_about_commitments(self):
        system = director.system_prompt(stage1_logic.STAGE1_SYSTEM_PROMPT)
        for needle in ("open_commitments", "commitments: ({ op: 'new'", "R12 commitments", "D7 việc đang nợ", "'work_on'"):
            self.assertIn(needle, system)


if __name__ == "__main__":
    unittest.main()
