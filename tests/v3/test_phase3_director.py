"""V4 Phase 3: director slash commands, muting, causality checks."""

from __future__ import annotations

import copy
import unittest

from rplab.epistemic import atoms, causality
from rplab.pipeline import director_commands as dc
from rplab.pipeline import golden
from rplab.pipeline.v3_pipeline import commit_v3_npc_reply, route_v3_turn


def _scene(sid="G1"):
    pack, scenes = golden.load_golden()
    scene = next(s for s in scenes if s["id"] == sid)
    return pack, golden.initial_state(pack, scene)


class DirectorCommandParserTests(unittest.TestCase):
    def setUp(self):
        self.pack, self.state = _scene()  # clock 08:45

    def parse(self, text):
        return dc.parse_director_command(text, self.pack, self.state)

    def test_skip_durations_and_day_parts(self):
        self.assertEqual(self.parse("/skip 2 tiếng")["minutes"], 120)
        self.assertEqual(self.parse("/skip 90")["minutes"], 90)
        self.assertEqual(self.parse("/skip tối nay")["minutes"], (19 * 60) - (8 * 60 + 45))
        self.assertEqual(self.parse("/skip sáng mai")["minutes"], 1440 - 75)

    def test_skip_rejects_nonsense_and_too_long(self):
        with self.assertRaises(ValueError):
            self.parse("/skip abc")
        with self.assertRaises(ValueError):
            self.parse("/skip 3000")

    def test_move_mood_rel_fact(self):
        self.assertEqual(self.parse("/move @Vy căn tin")["changes"], {"actor_id": "vy", "location_id": "can_tin"})
        self.assertEqual(self.parse("/mood @Khánh angry")["changes"], {"actor_id": "khanh", "mood": "angry"})
        rel = self.parse("/rel @Vy @Khánh căng=80 trust=30")["changes"]
        self.assertEqual(rel, {"rel_src": "vy", "rel_dst": "khanh", "friction": 80, "trust": 30})
        self.assertEqual(self.parse("/rel @Vy level=70")["changes"]["rel_dst"], "user")
        fact = self.parse("/fact Vy giấu thư trong cặp @Vy @Hân")["changes"]
        self.assertEqual(fact, {"fact": "Vy giấu thư trong cặp", "known_by": ["vy", "han"]})

    def test_unknown_names_and_places_are_reported(self):
        with self.assertRaisesRegex(ValueError, "nhân vật"):
            self.parse("/move @Ai căn tin")
        with self.assertRaisesRegex(ValueError, "địa điểm"):
            self.parse("/move @Vy sao Hỏa")


class MuteTests(unittest.TestCase):
    def test_muted_npc_hears_but_does_not_answer(self):
        pack, state = _scene()
        dc.apply_mute(state, ["vy"], True)
        history = [{"turn_id": 1, "speaker": "user", "content": '"Vy ơi, nay học gì?"'}]
        dec, _, _ = route_v3_turn("", "", None, pack, state, history, new_user_turn=True,
                                  options={"use_logic_llm": False})
        self.assertNotEqual(dec["speaker"], "vy")
        self.assertIn("vy", dec["v3_meta"]["stage2_viewers"])  # still a witness

    def test_unmute(self):
        state = {"director_muted": ["vy", "han"]}
        self.assertEqual(dc.apply_mute(state, ["vy"], False)["director_muted"], ["han"])


class CausalityTests(unittest.TestCase):
    def test_consistent_turn_has_no_issues(self):
        pack, state = _scene()
        history = [{"turn_id": 1, "speaker": "user", "content": '"Chào mọi người!"'}]
        dec, state, _ = route_v3_turn("", "", None, pack, state, history, new_user_turn=True,
                                      options={"use_logic_llm": False})
        commit_v3_npc_reply(pack, state, history, dec, '"Chào Nem!"')
        self.assertEqual(dec["v3_meta"]["causality"], [])

    def test_bad_location_and_backward_clock_are_reported(self):
        pack, state = _scene()
        before = copy.deepcopy(state["clock"])
        state["entities"]["vy"]["location_id"] = "khong_ton_tai"
        state["clock"]["hour"] = 7
        rules = {i["rule"] for i in causality.check_state(pack, state, clock_before=before)}
        self.assertEqual(rules, {"unknown_location", "clock_went_back"})

    def test_memory_atoms_from_the_future_are_not_recalled(self):
        now = {"mode": "calendar", "year": 2027, "month": 9, "day": 15, "hour": 8, "minute": 45}
        later = dict(now, hour=10)
        base = {"summary": "x", "witnesses": ["vy"], "source_hash": "h", "kind": "promise", "importance": 3}
        items = atoms.atoms_to_search_items([dict(base, clock=now), dict(base, summary="y", clock=later)], now)
        self.assertEqual([i["summary"] for i in items], ["x"])



class DirectorEndpointTests(unittest.TestCase):
    """/api/group/director end to end on a temporary SQLite session."""

    def setUp(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from web import server

        self.server, self.json = server, json
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        db_path = str(Path(self.temp.name) / "d.db")
        for p in (patch.object(server.db, "DB_PATH", db_path), patch.object(server.prompts, "TRACES_DIR", self.temp.name)):
            p.start()
            self.addCleanup(p.stop)
        server.db.init_db(db_path)
        pack, _ = golden.load_golden()
        created = self._post("/api/group/simulation/create", {"pack": pack})
        self.sid = created["body"]["session_id"]
        self.state = created["body"]["state"]

    def _post(self, path, payload):
        h = object.__new__(self.server.Handler)
        h.path = path
        h._body = lambda: self.json.dumps(payload, ensure_ascii=False).encode("utf-8")
        out = {}
        h._json = lambda body, code=200: out.update(body=body, code=code)
        h.do_POST()
        return out

    def _cmd(self, text):
        res = self._post("/api/group/director", {
            "session_id": self.sid, "simulation_revision": self.state.get("simulation_revision", 0), "command": text,
        })
        if res["code"] == 200:
            self.state = res["body"]["state"]
        return res

    def test_move_skip_mute_and_errors(self):
        res = self._cmd("/move @Vy thư viện")
        self.assertEqual(res["code"], 200, res)
        self.assertEqual(self.state["entities"]["vy"]["location_id"], "thu_vien")

        before = self.state["clock"]["hour"] * 60 + self.state["clock"]["minute"]
        res = self._cmd("/skip 2 tiếng")
        self.assertEqual(res["code"], 200, res)
        after = self.state["clock"]["hour"] * 60 + self.state["clock"]["minute"]
        self.assertEqual((after - before) % 1440, 120)

        self.assertEqual(self._cmd("/mute @Khánh")["code"], 200)
        self.assertEqual(self.state["director_muted"], ["khanh"])

        self.assertEqual(self._cmd("/move @Vy sao Hỏa")["code"], 400)

    def test_goto_cuts_the_scene_and_keeps_it_in_the_saved_session(self):
        here = self.state["entities"]["user"]["location_id"]
        self.assertEqual(self._cmd("/move @Vy thư viện")["code"], 200)
        self.assertEqual(self._cmd("/goto @Vy")["code"], 200)
        saved = self.server.db.get_session(self.sid)["state"]
        self.assertEqual(saved["camera"]["location_id"], "thu_vien")
        self.assertEqual(saved["v3_turn_queue"]["scene_location_id"], "thu_vien")  # "continue" plays there too
        self.assertEqual(saved["entities"]["user"]["location_id"], here)

        self.assertEqual(self._cmd("/goto sao Hỏa")["code"], 400)
        self.assertEqual(self._cmd("/goto")["code"], 200)
        self.assertNotIn("camera", self.server.db.get_session(self.sid)["state"])


if __name__ == "__main__":
    unittest.main()
