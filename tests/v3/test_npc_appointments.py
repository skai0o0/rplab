"""Characters keep their routines and their dates: schedule_hint survives the world schema, and a plan
or promise with an hour and a place (read from the prose by the memory atomizer) joins the agenda, so
the living world takes the people there on time."""

import copy
import json
import os
import shutil
import tempfile
import unittest

from rplab.domains import living_world
from rplab.domains.presence import ensure_v3_state
from rplab.epistemic import atoms as atom_lib
from rplab.epistemic import memory
from rplab.pipeline import memory_atoms
from rplab.pipeline.v3_pipeline import route_v3_turn
from rplab.schemas.world import load_world
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH, NGAN, HIEN, BINH = "duong_ngoc_anh", "kim_ngan", "nguyen_minh_hien", "nguyen_thanh_binh"


def clock(hour, minute=0, day=17):
    return {"mode": "calendar", "year": 2026, "month": 10, "day": day, "hour": hour, "minute": minute}


def _call_msg(text="Hiển ơi, 14h10 xuống căn tin, tớ đưa tài liệu nhé."):
    """Ngân on the phone to Hiển; the player does not hear it."""
    return {
        "turn_id": 2, "speaker": NGAN, "content": text, "witnesses": [NGAN, HIEN],
        "events": [{"actor_id": NGAN, "delivery_state": "voice_call", "text": text,
                    "witnesses": [NGAN, HIEN], "target_ids": [HIEN], "clock": clock(14)}],
    }


def _date(time="14:10", place="can_tin", **extra):
    """The atomizer's answer for the call (unit 1; unit 0 is the player's line before it)."""
    def fn(system_prompt, user_text):
        return {"atoms": [{"unit": 1, "kind": "plan", "actor": NGAN, "target": HIEN,
                           "summary": "Ngân hẹn Hiển 14h10 ở căn tin để đưa tài liệu.", "importance": 3,
                           "evidence": "xuống căn tin, tớ đưa tài liệu", "time": time, "day_offset": 0,
                           "place": place, **extra}]}, 0.0
    return fn


class ScheduleHint(unittest.TestCase):
    def test_world_keeps_a_valid_schedule_and_drops_the_rest(self):
        world = make_k25_pack()
        world["cast"][3]["schedule_hint"] = {"afternoon": "can_tin", "night": "nowhere", "noon": "phong_302"}
        pack, warnings = load_world(world)
        self.assertEqual(pack["cast"][3]["schedule_hint"], {"afternoon": "can_tin"})
        self.assertEqual(len([w for w in warnings if "lịch sinh hoạt" in w]), 2)
        self.assertNotIn("schedule_hint", pack["cast"][0])

    def test_the_hour_comes_and_the_character_goes(self):
        world = make_k25_pack()
        world["cast"][3]["schedule_hint"] = {"afternoon": "can_tin"}
        pack, _ = load_world(world)
        st = ensure_v3_state(pack, {"simulation_enabled": True})
        st["clock"] = clock(12, 50)
        lw = living_world.ensure_living_world(st)
        lw.update(enabled=True, last_clock=clock(12, 50))
        living_world.tick(pack, st, new_clock=clock(13, 5))
        self.assertEqual(st["entities"][BINH]["location_id"], "can_tin")


class AtomFields(unittest.TestCase):
    def setUp(self):
        self.pack = make_k25_pack()
        self.units = atom_lib.message_units(_call_msg())

    def test_payload_names_places_and_the_hour(self):
        payload = atom_lib.build_atomize_payload(self.pack, self.units)
        self.assertEqual(payload["places"]["can_tin"], "Căn Tin Khu B")
        self.assertEqual(payload["units"][0]["time"], "14:00")

    def test_a_plan_gets_its_hour_place_and_company(self):
        raw = {"atoms": [
            {"unit": 0, "kind": "plan", "actor": NGAN, "target": HIEN, "summary": "Ngân hẹn Hiển ở căn tin.",
             "time": "18:30", "day_offset": 0, "place": "can_tin", "with": [BINH, "ghost", NGAN]},
            {"unit": 0, "kind": "promise", "actor": NGAN, "target": HIEN, "summary": "Ngân hứa mang tài liệu.",
             "time": "9:00", "day_offset": 0, "place": "san_bong"},
            {"unit": 0, "kind": "conflict", "actor": NGAN, "target": HIEN, "summary": "Ngân cằn nhằn Hiển.",
             "time": "18:30", "place": "can_tin"},
        ]}
        plan, promise, conflict = atom_lib.validate_atoms(self.pack, raw, self.units)
        self.assertEqual((plan["due_clock"], plan["place_id"], plan["with"]), (clock(18, 30), "can_tin", [BINH]))
        # 9:00 the same day is already past at 14:00; the sports ground is not a place of this world.
        self.assertFalse({"due_clock", "place_id", "with"} & set(promise))
        self.assertNotIn("due_clock", conflict)

    def test_next_day(self):
        self.assertEqual(atom_lib.appointment_clock(clock(20), "7h", 1), clock(7, day=18))
        self.assertIsNone(atom_lib.appointment_clock(clock(20), "25:00", 0))

    def test_a_dated_plan_stays_open_until_its_hour(self):
        atom = {"kind": "plan", "summary": "Ngân hẹn Hiển tối nay.", "importance": 3, "turn_id": 2,
                "witnesses": [NGAN, HIEN], "clock": clock(14), "due_clock": clock(20)}
        self.assertEqual(len(atom_lib.open_threads([atom], [NGAN], clock(17))), 1)  # older than 2 h, not due yet
        self.assertEqual(atom_lib.open_threads([atom], [NGAN], clock(21, 30)), [])


class Appointments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp, "t.db")
        self.pack = make_k25_pack()
        self.state = ensure_v3_state(self.pack, {"simulation_enabled": True})
        self.history = [{"turn_id": 1, "speaker": "user", "content": "*Tôi gõ tiếp bài.*", "witnesses": ["user", ANH, NGAN, BINH]},
                        _call_msg()]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def atomize(self, sid, fn, history=None):
        memory_atoms.run_atomize_job(sid, self.pack, self.state, history or self.history, fn, db_path=self.db_path)

    def sync(self, sid, history=None):
        return memory_atoms.sync_appointments(sid, self.state, history or self.history, db_path=self.db_path)

    def test_a_date_between_characters_takes_them_there(self):
        self.atomize("a1", _date())
        self.assertEqual(self.sync("a1"), 1)
        item = self.state["agenda"][-1]
        self.assertEqual((item["place_id"], item["with_actors"], item["witnesses"], item["status"]),
                         ("can_tin", [NGAN, HIEN], [NGAN, HIEN], "planned"))
        # The player never heard it: the director's open_plans do not show it.
        self.assertEqual(memory.active_agenda_for_viewers(self.state, ["user"]), [])
        self.assertEqual(self.sync("a1"), 0)
        self.assertEqual(len(self.state["agenda"]), 1)

        lw = living_world.ensure_living_world(self.state)
        lw.update(enabled=True, last_clock=clock(14))
        living_world.tick(self.pack, self.state, new_clock=clock(14, 15))
        self.assertEqual(self.state["entities"][NGAN]["location_id"], "can_tin")

    def test_edit_cancels_it_and_a_closing_message_completes_it(self):
        self.atomize("a2", _date())
        self.sync("a2")
        edited = [self.history[0], _call_msg("Hiển ơi, thôi khỏi, tớ gửi mail rồi.")]
        self.sync("a2", edited)
        self.assertEqual(self.state["agenda"][-1]["status"], "cancelled")
        self.sync("a2")
        self.assertEqual(self.state["agenda"][-1]["status"], "planned")

        done = {"turn_id": 3, "speaker": HIEN, "content": "Nhận tài liệu rồi, cảm ơn nha.", "witnesses": [NGAN, HIEN]}
        history = self.history + [done]
        self.atomize("a2", lambda *_: ({"atoms": [], "threads": [{"thread": 0, "status": "done", "unit": 0}]}, 0.0), history)
        self.sync("a2", history)
        self.assertEqual(self.state["agenda"][-1]["status"], "done")

    def test_unreadable_atoms_change_nothing(self):
        self.atomize("a3", _date())
        self.sync("a3")
        self.assertEqual(memory.sync_atom_appointments(self.state, None), 0)
        self.assertEqual(self.state["agenda"][-1]["status"], "planned")

    def test_no_time_or_no_place_is_no_appointment(self):
        self.atomize("a4", _date(time=None))
        self.atomize("a5", _date(place=None))
        self.assertEqual(self.sync("a4") + self.sync("a5"), 0)

    def test_the_players_own_plan_is_not_doubled(self):
        self.state["agenda"].append({"text": "Ngân xuống căn tin lấy tài liệu", "place_id": "can_tin", "with_actors": [NGAN],
                                     "due_clock": clock(14, 15), "status": "planned", "witnesses": ["user", NGAN]})
        self.atomize("a6", _date())
        self.assertEqual(self.sync("a6"), 0)

    def test_the_turn_syncs_before_the_world_moves(self):
        self.atomize("a7", _date())
        history = self.history + [{"turn_id": 3, "speaker": "user", "content": "*Tôi gõ tiếp phần mở đầu.*"}]
        _, st, _ = route_v3_turn(
            "", "", "", self.pack, copy.deepcopy(self.state), history, new_user_turn=True, session_id="a7",
            db_path=self.db_path, options={"use_logic_llm": False}, direct_fn=lambda p, s, h: {},
        )
        self.assertTrue(any(it.get("atom_key") for it in st["agenda"]))


if __name__ == "__main__":
    unittest.main()
