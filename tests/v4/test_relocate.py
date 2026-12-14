"""Map refresh: an LLM's answer can only move known people to known places, and only what changes."""
import unittest

from rplab.domains import relocate

PACK = {"user": {"name": "Nem"}, "characters": {"anh": {"meta": {"name": "Ánh"}}, "binh": {"meta": {"name": "Bình"}}}}


def state():
    return {
        "simulation_enabled": True, "simulation_revision": 3,
        "locations": {
            "truong": {"name": "Trường"},
            "p302": {"name": "Phòng 302", "parent": "truong"},
            "wc": {"name": "Toilet nam", "parent": "truong"},
        },
        "entities": {
            "user": {"location_id": "p302", "presence_mode": "present"},
            "anh": {"location_id": "p302", "presence_mode": "present"},
            "binh": {"location_id": "truong", "presence_mode": "in_transit", "transit": {"from": "truong", "to": "p302", "remaining_min": 2}},
        },
    }


HISTORY = [
    {"speaker": "user", "content": "Ánh ơi, ra toilet nam tao nhờ tí!"},
    {"speaker": "anh", "content": "*Ánh bước vào toilet nam.*"},
]


class RelocateTest(unittest.TestCase):
    def test_prompt_lists_places_people_and_chat(self):
        p = relocate.build_prompt(PACK, state(), HISTORY)
        self.assertIn("- wc: Trường > Toilet nam", p)
        self.assertIn("- anh = Ánh: p302 | Trường > Phòng 302", p)
        self.assertIn("(đang đi tới p302)", p)
        self.assertIn("[Ánh] *Ánh bước vào toilet nam.*", p)

    def test_only_valid_changing_moves_are_applied(self):
        answer = {"moves": [
            {"id": "anh", "location": "wc", "evidence": "Ánh bước vào toilet nam"},
            {"id": "user", "location": "p302"},          # already there: no change
            {"id": "ghost", "location": "wc"},           # unknown person
            {"id": "user", "location": "san_bong"},      # unknown place
            {"id": "binh", "location": "p302"},          # was only on the way: now arrived
        ]}
        s = state()
        new, changed, cost = relocate.relocate(PACK, s, HISTORY, lambda sys, user: (answer, 0.0002))
        self.assertEqual([c["id"] for c in changed], ["anh", "binh"])
        self.assertEqual(new["entities"]["anh"]["location_id"], "wc")
        self.assertEqual(new["entities"]["binh"]["presence_mode"], "present")
        self.assertNotIn("transit", new["entities"]["binh"])
        self.assertEqual(changed[0]["to_name"], "Trường > Toilet nam")
        self.assertEqual(s["entities"]["anh"]["location_id"], "p302", "input state must stay untouched")
        self.assertAlmostEqual(cost, 0.0002)

    def test_garbage_answer_changes_nothing(self):
        for answer in (None, [], {"moves": "x"}, {"moves": [None, 3]}):
            _, changed, _ = relocate.relocate(PACK, state(), HISTORY, lambda s, u, a=answer: (a, 0))
            self.assertEqual(changed, [])


if __name__ == "__main__":
    unittest.main()
