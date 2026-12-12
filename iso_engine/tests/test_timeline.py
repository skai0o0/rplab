import copy
import json
import unittest

from iso_engine import timeline


def fixture():
    pack = {"user": {"name": "Nem"}, "characters": {"vy": {"meta": {"name": "Vy"}},
            "tuan": {"meta": {"name": "Tuấn"}}},
            "relationships": {"edges": {"vy": {"user": {"level": 60, "trust": 25, "lock": True}}}}}
    state = {"simulation_enabled": True, "simulation_revision": 5,
             "clock": {"mode": "day_counter", "day": 1, "hour": 8, "minute": 0},
             "locations": {"home": {"name": "Nhà"}, "yard": {"name": "Sân"}},
             "entities": {"user": {"location_id": "home"}, "vy": {"location_id": "home", "mood": "normal"},
                          "tuan": {"location_id": "yard", "mood": "normal"}},
             "relationships": {"edges": {}}, "hard_memory": [{"id": "secret", "text": "BÍ MẬT", "known_by": ["vy"]}]}
    return pack, state


def event(speaker, text, witnesses, kind="speech"):
    return {"actor_id": speaker, "kind": kind, "text": text, "witnesses": witnesses}


class TimelineTests(unittest.TestCase):
    def test_player_view_allowlist_and_event_scope(self):
        pack, state = fixture()
        state["background"] = {"log": [{"text": "Thấy được", "witnesses": ["user", "vy"]},
                                       {"text": "SECRET_LOG", "witnesses": ["vy"]}]}
        history = [{"speaker": "user", "content": "Tin cũ của tôi", "events": []},
                   {"speaker": "user", "content": "/god BÍ MẬT"},
                   {"speaker": "vy", "content": "HIDDEN_LEGACY", "witnesses": ["user"]},
                   {"speaker": "vy", "events": [event("vy", "Chào Nem", ["user", "vy"]),
                                                   event("vy", "SECRET_EVENT", ["vy", "tuan"])]},
                   {"speaker": "tuan", "events": [event("tuan", "SECRET_THOUGHT", ["user"], "thought")]},
                   {"speaker": "toan_canh", "events": [event("toan_canh", "Trời sáng.", ["user"])]}]
        session = {"id": "s", "title": "Buổi sáng", "pack": pack, "state": state, "history": history, "trace": "SECRET_TRACE"}
        view = timeline.player_view(session)
        self.assertEqual(set(view), {"session_id", "title", "simulation_revision", "clock", "location", "participants", "history", "observations"})
        self.assertEqual(view["participants"], ["Vy"])
        self.assertEqual(view["location"], "Nhà")
        self.assertEqual(view["history"], [{"speaker": "Nem", "content": "Tin cũ của tôi"},
                                            {"speaker": "Vy", "content": "Chào Nem"},
                                            {"speaker": "Người dẫn chuyện", "content": "Trời sáng."}])
        self.assertEqual(view["observations"], ["Thấy được"])
        payload = json.dumps(view, ensure_ascii=False)
        for secret in ("BÍ MẬT", "SECRET", "HIDDEN_LEGACY", "witnesses", "trace"):
            self.assertNotIn(secret, payload)

    def test_editor_preserves_state_and_locked_relationship_fields(self):
        pack, state = fixture()
        before = copy.deepcopy((pack, state))
        changed, diff = timeline.edit(pack, state, {"actor_id": "vy", "location_id": "yard", "mood": "anxious",
                                                   "activity": "Đọc sách", "target_id": "user", "level": 80,
                                                   "fact": "Ghi chú mới", "known_by": ["vy"]})
        self.assertEqual((pack, state), before)
        self.assertEqual(changed["simulation_revision"], 5)
        edge = changed["relationships"]["edges"]["vy"]["user"]
        self.assertEqual((edge["level"], edge["trust"], edge["lock"]), (80, 25, True))
        self.assertEqual(changed["hard_memory"][-1]["known_by"], ["vy"])
        self.assertTrue({"location_id", "mood", "activity", "level", "fact", "known_by"}.issubset({x["field"] for x in diff}))

    def test_clock_and_teleport_cancel_pending_without_replay(self):
        pack, state = fixture()
        state["entities"]["vy"]["transit"] = {"from": "home", "to": "yard", "background_task": "a"}
        state["background"] = {"last_clock": copy.deepcopy(state["clock"]), "seen": ["a"],
                               "queue": [{"id": "a", "actor_id": "vy", "phase": "arrive", "due": {**state["clock"], "minute": 5}},
                                         {"id": "b", "actor_id": "vy", "phase": "depart", "due": {**state["clock"], "minute": 40}}]}
        changed, diff = timeline.edit(pack, state, {"hour": 8, "minute": 30})
        self.assertEqual([x["id"] for x in changed["background"]["queue"]], ["b"])
        self.assertNotIn("transit", changed["entities"]["vy"])
        self.assertEqual(changed["background"]["last_clock"], changed["clock"])
        self.assertIn("pending", [x["field"] for x in diff])
        rewound, _ = timeline.edit(pack, changed, {"minute": 0})
        self.assertEqual(rewound["background"]["seen"], ["a"])
        teleported, _ = timeline.edit(pack, state, {"actor_id": "vy", "location_id": "yard"})
        self.assertNotIn("transit", teleported["entities"]["vy"])
        self.assertEqual([x["id"] for x in teleported["background"]["queue"]], ["b"])

    def test_invalid_edits_do_not_modify_source(self):
        pack, state = fixture()
        before = copy.deepcopy(state)
        for changes in ({"simulation_revision": 9}, {"actor_id": "vy"}, {"actor_id": "vy", "mood": "secret"},
                        {"actor_id": "vy", "level": 99}, {"actor_id": "vy", "target_id": "user", "level": True},
                        {"fact": "x", "known_by": ["all", "vy"]}, {"fact": "x", "known_by": ["missing"]},
                        {"hour": 24}, {"actor_id": "unknown", "activity": "x"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                timeline.edit(pack, state, changes)
        self.assertEqual(state, before)


if __name__ == "__main__":
    unittest.main()
