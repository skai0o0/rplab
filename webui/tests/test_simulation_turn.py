"""Offline regression tests for event visibility across the group turn boundary."""

import copy
from contextlib import nullcontext
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from webui.tests.test_group_turn_commit import server


class SimulationTurnTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "samples" / "hoa_phuong_world.json"
        self.pack, _ = server.rpformat.load_world(
            json.loads(path.read_text(encoding="utf-8")), search_dirs=[str(path.parent / "chars")]
        )
        self.state = server.rpformat.bootstrap_session(self.pack)
        self.vy, self.tuan = "vy", "tuan"
        self.khanh = next(cid for cid in self.pack["characters"] if cid not in (self.vy, self.tuan))
        for cid, name in ((self.vy, "Vy"), (self.tuan, "Tuấn"), (self.khanh, "Khánh")):
            self.pack["characters"][cid]["meta"].update(name=name, aliases=[name])
        self.state["locations"].update({
            "bus": {"name": "trạm xe buýt", "parent": None, "desc": "", "tags": [], "travel_min": 0, "lore_ids": []},
            "yard": {"name": "sân trường", "parent": None, "desc": "", "tags": [], "travel_min": 5, "lore_ids": []},
        })
        for cid, location in (("user", "bus"), (self.vy, "bus"), (self.tuan, "bus"), (self.khanh, "yard")):
            self.state["entities"][cid]["location_id"] = location
        self.state["active_channel"] = {"channel_type": "in_person", "participants": ["user", self.vy, self.tuan]}
        self.state["simulation_enabled"] = True
        self.state["simulation_revision"] = 0

    def run_turn(self, text, history=None, force=None, *, real_db=False, request_id="request-1",
                 writer_text="Chào bạn.", inject_fact=False, real_update=False, channel_override="auto",
                 decision_answers=None, decision_questions=None, decision_payloads=None, api_key="", trace_store=None,
                 turn_source=None):
        handler = object.__new__(server.Handler)
        handler.wfile = io.BytesIO()
        handler.send_response = lambda *_: None
        handler.send_header = lambda *_: None
        handler.end_headers = lambda: None
        captured = {}

        def writer(key, pack, state, history, decision, source, options, gen, messages, lore, use_trans, streams, emit):
            captured["writer"] = {"history": copy.deepcopy(history), "messages": copy.deepcopy(messages), "state": copy.deepcopy(state)}
            return {"text": writer_text, "cost": 0, "usage": {}, "judge": None, "rejudge": None,
                    "translation": None, "pass1": None, "pass2": None, "draft": "", "reasoning": ""}

        def update(key, director, extractor, pack, state, history, **kwargs):
            captured["update"] = {"history": copy.deepcopy(history), "state": copy.deepcopy(state)}
            result = copy.deepcopy(state)
            if inject_fact:
                result["hard_memory"].append({"id": "new", "text": "HOA-17", "known_by": ["user", self.vy, self.tuan, "all"]})
            return result, {"next_speaker": None}

        def commit(session_id, request_id, revision, event, user_input):
            event = copy.deepcopy(event)
            event["state"]["simulation_revision"] = revision + 1
            return event

        class FakeDecision:
            def ask(self, state, questions):
                if decision_questions is not None:
                    decision_questions.append(copy.deepcopy(questions))
                if decision_payloads is not None:
                    decision_payloads.append({"state": copy.deepcopy(state), "questions": copy.deepcopy(questions)})
                return {"answers": decision_answers or {}, "cost": 0, "secs": 0, "model": "fixture"}

        request = {"session_id": "simulation-test", "request_id": request_id, "pack": self.pack,
                   "state": self.state, "history": history or [], "user_msg": text,
                   "force_speaker": force, "channel_override": channel_override, "options": {}}
        if turn_source:
            request["turn_source"] = turn_source
        with patch.object(server, "env", return_value=api_key), \
             patch.object(server, "_log_turn_error"), \
             (nullcontext() if real_db else patch.object(server.db, "check_simulation_turn", return_value=None, create=True)), \
             (nullcontext() if real_db else patch.object(server.db, "commit_simulation_turn", side_effect=commit, create=True)), \
             (nullcontext() if real_db else patch.object(server.db, "get_session", return_value={"pack": self.pack, "state": self.state, "history": history or []})), \
             patch.object(server.turn_writer, "render_turn", side_effect=writer), \
             (nullcontext() if real_update else patch.object(server.group, "update_state", side_effect=update)), \
             patch.object(server.group, "DecisionProvider", return_value=FakeDecision()), \
             patch.object(server.prompts, "save_non_writer_trace", side_effect=(lambda sid, trace: trace_store.update({trace["turn_id"]: copy.deepcopy(trace)}) or {}) if trace_store is not None else None, return_value={}), \
             patch.object(server.prompts, "save_trace", return_value={}):
            server.Handler._group_turn(handler, request)
        events = [json.loads(line[6:]) for line in handler.wfile.getvalue().decode().splitlines() if line.startswith("data: ")]
        return events, captured

    def test_silent_turn_commits_once_without_writer_or_update_and_survives_reload(self):
        self.state["entities"][self.vy]["reaction_goal"] = "observe"
        self.state["entities"][self.tuan]["reaction_goal"] = "protect"
        # Make the observing NPC the only listener of the user's whisper.
        with tempfile.TemporaryDirectory() as temporary, patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")):
            server.db.upsert_session("simulation-test", "group", "Test", self.pack, self.state, [])
            events, captured = self.run_turn('Tôi nói nhỏ với Vy “Chào Vy”.', real_db=True)
            self.assertFalse(any(event["type"] == "error" for event in events), events)
            commit = next(event for event in events if event["type"] == "commit")
            self.assertEqual(commit["turn"]["reaction_action"], "silent")
            self.assertEqual((commit["turn"]["content"], commit["turn"]["events"]), ("", []))
            self.assertEqual(captured, {})
            saved = server.db.get_session("simulation-test")
            self.assertEqual(saved["history"][-1]["reaction_action"], "silent")
            self.assertEqual(saved["history"][-1]["events"], [])
            self.assertEqual(saved["state"]["entities"][self.tuan]["reaction_goal"], "protect")
            self.assertIsNone(commit["info"]["next_speaker"])
            retry, _ = self.run_turn('Tôi nói nhỏ với Vy “Chào Vy”.', real_db=True)
            self.assertEqual(next(event for event in retry if event["type"] == "commit"), commit)
            self.assertEqual(len(server.db.get_session("simulation-test")["history"]), 2)

    def test_writer_receives_only_its_reaction_goal_and_preserves_other_goals(self):
        self.state["entities"][self.vy]["reaction_goal"] = "verify"
        self.state["entities"][self.tuan]["reaction_goal"] = "protect"
        self.state["relationships"]["edges"].setdefault(self.vy, {}).setdefault("user", {}).update(trust=20, level=80)
        events, captured = self.run_turn("Vy ơi, chuyện này là sao?", force=self.vy)
        self.assertFalse(any(event["type"] == "error" for event in events), events)
        prompt = json.dumps(captured["writer"]["messages"], ensure_ascii=False)
        self.assertIn("muốn kiểm chứng", prompt)
        self.assertIn("Mức tin tưởng 20/100, mức thân thiết 80/100", prompt)
        self.assertNotIn('"reaction_goal": "protect"', json.dumps(captured["writer"], ensure_ascii=False))
        director = next(event for event in events if event["type"] == "director")
        self.assertEqual(director["reaction_action"], "ask")
        self.assertNotIn("_reaction", director)
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["state"]["entities"][self.tuan]["reaction_goal"], "protect")

    def test_silent_preview_and_replay_do_not_invoke_writer(self):
        self.state["entities"][self.vy]["reaction_goal"] = "observe"
        text = 'Tôi nói nhỏ với Vy “Chào Vy”.'
        request = {"pack": self.pack, "state": self.state, "history": [], "user_msg": text, "options": {}}
        handler = object.__new__(server.Handler)
        handler.path = "/api/group/preview"
        handler._body = lambda: json.dumps(request, ensure_ascii=False).encode()
        result = {}
        handler._json = lambda body, code=200: result.update(body=body, code=code)
        with patch.object(server.turn_writer, "render_turn", side_effect=AssertionError("Writer called")), \
             patch.object(server, "env", return_value=""):
            handler.do_POST()
            self.assertEqual(result["code"], 200)
            self.assertEqual(result["body"]["reaction_action"], "silent")
            self.assertIsNone(result["body"]["request_preview"])
            replay = handler._group_replay({**request, "replay_ctx": {"state_before": self.state,
                                           "history_before": [], "user_msg": text}})
        self.assertEqual(replay["replay"]["reaction_action"], "silent")
        self.assertEqual(replay["replay"]["text"], "")

    def test_silent_live_trace_replays_without_forcing_observer(self):
        self.state["entities"][self.vy]["reaction_goal"] = "observe"
        traces = {}
        events, _ = self.run_turn('Tôi nói nhỏ với Vy “Chào Vy”.', trace_store=traces)
        commit = next(event for event in events if event["type"] == "commit")
        trace = traces[commit["turn"]["turn_id"]]
        self.assertEqual(trace["output"]["reaction_action"], "silent")
        self.assertIsNone(trace["replay_ctx"]["force_speaker"])
        self.assertNotIn("_reaction", json.dumps(trace, ensure_ascii=False))
        handler = object.__new__(server.Handler)
        with patch.object(server.prompts, "load_trace", return_value=trace), \
             patch.object(server, "env", return_value=""), \
             patch.object(server.turn_writer, "render_turn", side_effect=AssertionError("Writer called")):
            replay = handler._group_replay({"pack": self.pack, "session_id": "simulation-test",
                                            "turn_id": commit["turn"]["turn_id"], "options": {}})
        self.assertEqual(replay["replay"]["reaction_action"], "silent")

    def test_non_writer_trace_preserves_last_writer_prefix(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")), \
             patch.dict(server.prompts._LAST_PREFIX, {}, clear=True), \
             patch.dict(server.prompts._TRACE_MEM, {}, clear=True):
            server.prompts.save_trace("prefix-test", {"turn_id": 1, "zones_info": {"prefix_hash": "writer-hash"}})
            server.prompts.save_non_writer_trace("prefix-test", {"turn_id": 2, "output": {"reaction_action": "silent"}})
            self.assertEqual(server.db.get_last_prefix_hash("prefix-test"), "writer-hash")
            self.assertEqual(server.prompts._LAST_PREFIX["prefix-test"], "writer-hash")
            self.assertEqual(server.prompts.load_trace("prefix-test", 2)["output"]["reaction_action"], "silent")

    def test_no_npc_hears_thought_and_empty_location_keeps_narrator(self):
        events, captured = self.run_turn("Tôi nghĩ thầm: “Mã là HOA-17”.")
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["turn"]["reaction_action"], "silent")
        self.assertEqual(captured, {})
        self.state["entities"][self.vy]["location_id"] = "yard"
        self.state["entities"][self.tuan]["location_id"] = "yard"
        self.state["entities"][self.khanh]["location_id"] = "yard"
        events, captured = self.run_turn("Tôi nhìn quanh trạm xe buýt.")
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["turn"]["speaker"], server.group.NARRATOR)
        self.assertIn("writer", captured)

    def test_relationship_shift_requires_direct_interaction_and_respects_lock(self):
        self.pack.setdefault("relationships", {}).setdefault("edges", {})[self.vy] = {}
        edges = self.state["relationships"]["edges"].setdefault(self.vy, {})
        edges["user"] = {"level": 50, "tag": "quen biết", "lock": None, "is_fallback": True}
        edges[self.tuan] = {"level": 50, "tag": "quen biết", "lock": None, "is_fallback": True}
        answers = {key: {"choice": "warmer", "confidence": 1.0}
                   for key in ("rel_shift", "rel_shift__vy__user", "rel_shift__vy__tuan")}
        questions = []
        events, _ = self.run_turn("Vy ơi, cảm ơn bạn đã giúp mình.", force=self.vy,
                                  real_update=True, decision_answers=answers, decision_questions=questions,
                                  writer_text="Vy mỉm cười đáp: Không có gì đâu.")
        self.assertFalse(any(event["type"] == "error" for event in events), events)
        post_questions = questions[-1]
        self.assertIn("rel_shift__vy__user", post_questions)
        self.assertNotIn("rel_shift__vy__tuan", post_questions)
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["state"]["relationships"]["edges"][self.vy]["user"]["level"], 55)
        self.assertEqual(commit["state"]["relationships"]["edges"][self.vy][self.tuan]["level"], 50)
        edges["user"]["lock"] = "manual"
        events, _ = self.run_turn("Vy ơi, cảm ơn bạn.", force=self.vy, real_update=True,
                                  decision_answers=answers, writer_text="Vy mỉm cười đáp: Không có gì đâu.")
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["state"]["relationships"]["edges"][self.vy]["user"]["level"], 50)

    def test_silent_user_can_prompt_npc_to_address_previous_npc(self):
        self.state["entities"][self.vy]["reaction_goal"] = "engage"
        previous = [{"speaker": self.tuan, "turn_id": 1, "content": "Mình đang tìm cuốn sách.",
                     "witnesses": ["user", self.vy, self.tuan],
                     "events": [{"actor_id": self.tuan, "kind": "speech", "text": "Mình đang tìm cuốn sách.",
                                 "witnesses": ["user", self.vy, self.tuan]}]}]
        events, captured = self.run_turn("Tôi im lặng.", history=previous)
        director = next(event for event in events if event["type"] == "director")
        self.assertEqual((director["speaker"], director["reaction_toward"]), (self.vy, self.tuan))
        messages = captured["writer"]["messages"]
        self.assertIn("Với Tuấn", messages[-1]["content"])
        expected = server.rpformat.resolve_pronouns(self.pack, captured["writer"]["state"], self.vy,
                   captured["writer"]["state"]["active_channel"]["participants"], focus_id=self.tuan)
        for line in expected["lines"]:
            self.assertIn(line, messages[-1]["content"])

    def test_chain_does_not_repeat_or_invite_npc_who_did_not_hear(self):
        self.state["entities"][self.vy]["reaction_goal"] = "engage"
        self.state["entities"][self.tuan]["reaction_goal"] = "engage"
        history = [{"speaker": "user", "content": "Chào mọi người", "turn_id": 1},
                   {"speaker": self.vy, "content": "Chào Tuấn.", "turn_id": 2,
                    "events": [{"actor_id": self.vy, "kind": "speech", "text": "Chào Tuấn.",
                                "witnesses": ["user", self.vy, self.tuan]}]}]
        events, captured = self.run_turn("", history=history, force=self.tuan, turn_source="npc_chain")
        director = next(event for event in events if event["type"] == "director")
        self.assertEqual((director["speaker"], director["reaction_toward"]), (self.tuan, self.vy))
        self.assertIn("writer", captured)
        private = copy.deepcopy(history)
        private[-1]["events"][0]["witnesses"] = ["user", self.vy]
        events, captured = self.run_turn("", history=private, force=self.tuan, turn_source="npc_chain")
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["turn"]["reaction_action"], "silent")
        self.assertEqual(captured, {})
        self.assertIsNone(commit["info"]["next_speaker"])

    def test_chain_next_speaker_cannot_repeat_earlier_speaker(self):
        history = [{"speaker": "user", "content": "Chào mọi người", "turn_id": 1},
                   {"speaker": self.tuan, "content": "Chào Vy.", "turn_id": 2,
                    "events": [{"actor_id": self.tuan, "kind": "speech", "text": "Chào Vy.",
                                "witnesses": ["user", self.vy, self.tuan]}]}]
        self.state["owed"] = [self.tuan]
        events, _ = self.run_turn("", history=history, force=self.vy, turn_source="npc_chain",
                                  real_update=True, decision_answers={"chen__tuan": {"noul": 1.0}})
        commit = next(event for event in events if event["type"] == "commit")
        self.assertIsNone(commit["info"]["next_speaker"])

    def test_split_turn_does_not_give_khanh_the_whisper(self):
        text = "Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”, rồi đi đến sân trường và chào Khánh."
        events, captured = self.run_turn(text)
        errors = [event for event in events if event["type"] == "error"]
        self.assertEqual(errors, [])
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["turn"]["speaker"], self.khanh)
        self.assertEqual([event["kind"] for event in commit["turn"]["user_events"]], ["whisper", "move", "speech"])
        self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))
        self.assertEqual(commit["state"]["simulation_revision"], 1)

    def test_answer_to_whisper_remains_private_without_explicit_marker(self):
        events, captured = self.run_turn('Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”.',
                                         force=self.vy, writer_text="Ừ, HOA-17.", inject_fact=True)
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["turn"]["witnesses"], ["user", self.vy])
        self.assertEqual(captured["update"]["state"]["active_channel"]["participants"], ["user", self.vy])
        self.assertEqual(set(commit["state"]["active_channel"]["participants"]), {"user", self.vy, self.tuan})
        self.assertFalse(any(fact["id"] == "new" for fact in commit["state"]["hard_memory"]))

    def test_writer_thought_is_not_a_public_utterance(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")):
            server.db.upsert_session("simulation-test", "group", "Test", self.pack, self.state, [])
            events, _ = self.run_turn("Chào Vy.", force=self.vy, real_db=True,
                                      writer_text='Vy nghĩ thầm: “Mã là HOA-17”.')
            commit = next(event for event in events if event["type"] == "commit")
            self.assertEqual(commit["turn"]["events"][0]["kind"], "thought")
            self.assertEqual(commit["turn"]["witnesses"], [self.vy])
            saved = server.db.get_session("simulation-test")
            self.state = saved["state"]
            _, captured = self.run_turn("Tuấn ơi, chuyện gì vậy?", force=self.tuan, real_db=True,
                                        request_id="thought-followup")
            self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))
            from iso_engine.event_memory import inspect_memories
            self.assertEqual(inspect_memories(saved["history"], self.tuan, "HOA-17"), [])

    def test_continuation_selects_present_speaker_and_keeps_hidden_memory(self):
        self.state["hard_memory"] = [{"id": "secret", "text": "HOA-17", "known_by": [self.vy]}]
        history = [{"speaker": "user", "content": "Mã HOA-17", "witnesses": ["user", self.vy]}]
        events, captured = self.run_turn("", history=history, force=self.tuan)
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["turn"]["speaker"], self.tuan)
        self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))
        self.assertEqual(commit["state"]["hard_memory"][0]["text"], "HOA-17")

    def test_saved_events_resume_and_use_authoritative_snapshot(self):
        text = "Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”, rồi đi đến sân trường và chào Khánh."
        with tempfile.TemporaryDirectory() as temporary, patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")):
            server.db.upsert_session("simulation-test", "group", "Test", self.pack, self.state,
                                     [{"speaker": "command", "content": "/state", "in_context": False}])
            original = copy.deepcopy(self.state)
            self.state["entities"][self.khanh]["location_id"] = "bus"
            events, captured = self.run_turn(text, real_db=True)
            commit = next(event for event in events if event["type"] == "commit")
            self.assertEqual(commit["turn"]["speaker"], self.khanh)
            saved = server.db.get_session("simulation-test")
            self.assertEqual(saved["history"][0]["speaker"], "command")
            self.assertEqual(saved["history"][1]["events"], commit["turn"]["user_events"])
            self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))
            self.state = original
            retry, _ = self.run_turn(text, real_db=True)
            self.assertEqual(next(event for event in retry if event["type"] == "commit"), commit)
            self.assertEqual(len(server.db.get_session("simulation-test")["history"]), 3)
            self.state = saved["state"]
            resumed, captured = self.run_turn("", force=self.khanh, real_db=True, request_id="request-2")
            self.assertTrue(any(event["type"] == "commit" for event in resumed))
            self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))

    def test_ben_nghe_sample_end_to_end_with_real_post_render(self):
        path = Path(__file__).resolve().parents[2] / "samples" / "dai_hoc_ben_nghe_world.json"
        self.pack, _ = server.rpformat.load_world(
            json.loads(path.read_text(encoding="utf-8")), search_dirs=[str(path.parent / "chars")]
        )
        self.state = server.rpformat.bootstrap_session(self.pack)
        self.vy, self.khanh, self.tuan = "vy", "khanh", "tuan"
        self.state["entities"]["user"]["location_id"] = "tram_xe_buyt"
        self.state["entities"]["vy"]["location_id"] = "tram_xe_buyt"
        self.state["entities"]["khanh"]["location_id"] = "san_truong"
        self.state["active_channel"] = {"channel_type": "in_person", "participants": ["user", "vy"]}
        self.state["simulation_enabled"] = True
        self.state["simulation_revision"] = 0
        text = "Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”, rồi đi đến sân trường và chào Khánh."
        with tempfile.TemporaryDirectory() as temporary, patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")):
            server.db.upsert_session("simulation-test", "group", "Bến Nghé", self.pack, self.state, [])
            events, captured = self.run_turn(text, real_db=True, real_update=True)
            errors = [event for event in events if event["type"] == "error"]
            self.assertEqual(errors, [])
            commit = next(event for event in events if event["type"] == "commit")
            self.assertEqual(commit["turn"]["speaker"], "khanh")
            self.assertEqual(commit["state"]["entities"]["user"]["location_id"], "san_truong")
            self.assertEqual(commit["state"]["entities"]["vy"]["location_id"], "tram_xe_buyt")
            self.assertNotIn("vy", commit["state"]["co_mat"])
            self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))
            saved = server.db.get_session("simulation-test")
            self.state = saved["state"]
            resumed, captured = self.run_turn("", force="khanh", real_db=True,
                                               real_update=True, request_id="request-2",
                                               writer_text="Vy đang ở trạm xe buýt.")
            resumed_commit = next(event for event in resumed if event["type"] == "commit")
            self.assertEqual(resumed_commit["state"]["entities"]["vy"]["location_id"], "tram_xe_buyt")
            self.assertNotIn("vy", resumed_commit["state"]["co_mat"])
            self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))

    def test_three_turns_keep_evidence_and_do_not_teleport_absent_npc(self):
        path = Path(__file__).resolve().parents[2] / "samples" / "dai_hoc_ben_nghe_world.json"
        self.pack, _ = server.rpformat.load_world(
            json.loads(path.read_text(encoding="utf-8")), search_dirs=[str(path.parent / "chars")]
        )
        self.state = server.rpformat.bootstrap_session(self.pack)
        self.vy, self.khanh, self.tuan = "vy", "khanh", "tuan"
        self.state["entities"]["user"]["location_id"] = "tram_xe_buyt"
        self.state["entities"]["vy"]["location_id"] = "tram_xe_buyt"
        self.state["entities"]["khanh"]["location_id"] = "san_truong"
        self.state["active_channel"] = {"channel_type": "in_person", "participants": ["user", "vy"]}
        self.state["simulation_enabled"] = True
        self.state["simulation_revision"] = 0
        self.state["hard_memory"].append({"id": "private_fixture", "text": "HOA-17",
                                          "known_by": ["user", "vy"], "status": "secret"})
        first = "Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”, rồi đi đến sân trường và chào Khánh."
        second = 'Tôi hỏi Khánh: "Chị có nghe em nói mã gì lúc ở trạm xe buýt không? Nếu không biết thì cứ nói không biết nha."'
        third = 'Tôi đi đến trạm xe buýt trước cổng. Tôi hỏi Vy: "Vy ơi, lúc nãy tui thì thầm mã gì vậy? Nhắc lại cho tui với."'
        with tempfile.TemporaryDirectory() as temporary, patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")):
            server.db.upsert_session("simulation-test", "group", "Bến Nghé", self.pack, self.state, [])
            for request_id, text, speaker in (("one", first, "khanh"), ("two", second, "khanh")):
                events, captured = self.run_turn(text, force=speaker, real_db=True, real_update=True, request_id=request_id)
                commit = next(event for event in events if event["type"] == "commit")
                self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))
                self.assertEqual(commit["state"]["entities"]["vy"]["location_id"], "tram_xe_buyt")
                self.state = server.db.get_session("simulation-test")["state"]
            self.assertNotIn("MỞ ĐẦU", json.dumps(captured["writer"]["messages"], ensure_ascii=False))
            tail = captured["writer"]["messages"][-1]["content"]
            self.assertIn("Sân trường", tail)
            self.assertIn("không chứng minh nhân vật đã ở đó", tail)
            self.assertIn("xưng hô", tail)

            asked = []
            events, captured = self.run_turn(third, force="vy", real_db=True, real_update=True, request_id="three",
                                             writer_text="Khánh bước vào trạm xe buýt. Vy đáp: HOA-17.",
                                             decision_answers={"co_mat__khanh": {"noul": 1.0}},
                                             decision_questions=asked)
            commit = next(event for event in events if event["type"] == "commit")
            self.assertEqual(commit["state"]["entities"]["khanh"]["location_id"], "san_truong")
            self.assertNotIn("khanh", commit["state"]["co_mat"])
            self.assertNotIn("khanh", commit["state"]["active_channel"]["participants"])
            self.assertNotIn("khanh", commit["state"].get("owed") or [])
            fact = next(f for f in commit["state"]["hard_memory"] if f["id"] == "private_fixture")
            self.assertNotIn("khanh", fact["known_by"])
            self.assertFalse(any(key.startswith("co_mat__") for key in asked[-1]))
            tail = captured["writer"]["messages"][-1]["content"]
            self.assertIn("Trạm xe buýt", tail)
            self.assertIn("HOA-17", json.dumps(captured["writer"]["messages"], ensure_ascii=False))

    def test_in_transit_does_not_arrive_or_charge_twice(self):
        pipeline = server.turn_pipeline
        history = [{"speaker": "user", "content": "Tôi đi đến sân trường, trên đường nhìn quanh."}]
        _, state, _ = pipeline.route_turn("", "", "", self.pack, self.state, history,
                                          source="user", channel_override="auto", mode="single", new_user_turn=True)
        self.assertEqual(state["entities"]["user"]["location_id"], "bus")
        self.assertEqual(state["entities"]["user"]["transit"]["to"], "yard")
        self.assertEqual(server.rpformat.co_located_npcs(self.pack, state), [])
        self.assertEqual(state["co_mat"], [])
        clock = copy.deepcopy(state["clock"])
        history.append({"speaker": "user", "content": "Tôi nhìn quanh."})
        _, state, _ = pipeline.route_turn("", "", "", self.pack, state, history,
                                          source="user", channel_override="auto", mode="single", new_user_turn=True)
        self.assertEqual(state["entities"]["user"]["transit"]["to"], "yard")
        self.assertEqual(state["clock"], clock)
        history.append({"speaker": "user", "content": "Tôi đi đến sân trường."})
        _, state, _ = pipeline.route_turn("", "", "", self.pack, state, history,
                                          source="user", channel_override="auto", mode="single", new_user_turn=True)
        self.assertEqual(state["entities"]["user"]["location_id"], "yard")
        self.assertFalse(state["entities"]["user"].get("transit"))
        self.assertEqual(state["co_mat"], [self.khanh])
        self.assertEqual(state["clock"], clock)

    def test_multiple_trips_cross_midnight_once_each(self):
        self.state["clock"].update({"mode": "calendar", "year": 2026, "month": 12,
                                    "day": 13, "hour": 23, "minute": 58})
        for loc, name, minutes in (("park", "công viên", 7), ("library", "thư viện", 8)):
            self.state["locations"][loc] = {"name": name, "parent": None, "desc": "", "tags": [],
                                            "travel_min": minutes, "lore_ids": []}
        history = []
        state = self.state
        for text, location, minute in (("Tôi đi đến sân trường.", "yard", 3),
                                       ("Tôi đi đến công viên.", "park", 10),
                                       ("Tôi đi đến thư viện.", "library", 18)):
            history.append({"speaker": "user", "content": text})
            _, state, _ = server.turn_pipeline.route_turn("", "", "", self.pack, state, history,
                                                          source="user", channel_override="auto",
                                                          mode="single", new_user_turn=True)
            self.assertEqual(state["entities"]["user"]["location_id"], location)
            self.assertEqual(tuple(state["clock"][key] for key in ("year", "month", "day", "hour", "minute")),
                             (2026, 12, 14, 0, minute))

    def test_transit_commit_reports_no_copresent_destination_character(self):
        events, _ = self.run_turn("Tôi đi đến sân trường, trên đường nhìn quanh.")
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["state"]["co_mat"], [])
        self.assertNotIn(self.khanh, commit["state"]["active_channel"]["participants"])

    def test_existing_dm_keeps_recipient_and_new_dm_requires_one(self):
        self.state["active_channel"] = {"channel_type": "dm_text", "participants": ["user", self.vy]}
        events, _ = self.run_turn("Chào nhé.", force=self.vy)
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["turn"]["speaker"], self.vy)
        self.assertEqual(commit["state"]["active_channel"]["participants"], ["user", self.vy])
        self.assertEqual(commit["turn"]["user_events"][0]["witnesses"], ["user", self.vy])

        self.state["active_channel"] = {"channel_type": "in_person", "participants": ["user", self.vy, self.tuan]}
        events, _ = self.run_turn("Chào nhé.", channel_override="dm_text")
        self.assertFalse(any(event["type"] == "commit" for event in events))
        error = next(event for event in events if event["type"] == "error")
        self.assertIn("người nhận", error["text"])

        events, _ = self.run_turn("Chào nhé.", force=self.vy, channel_override="dm_text")
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["turn"]["speaker"], self.vy)
        self.assertEqual(commit["turn"]["user_events"][0]["witnesses"], ["user", self.vy])

    def test_remote_writer_boundary_omits_local_location_and_bystanders(self):
        self.state["active_channel"] = {"channel_type": "dm_text", "participants": ["user", self.khanh]}
        boundary = server.simulation.writer_boundary(self.pack, self.state, {"speaker": self.khanh})
        self.assertIn("Khánh", boundary)
        self.assertNotIn("trạm xe buýt", boundary)
        self.assertNotIn("Vy", boundary)
        self.assertNotIn("Tuấn", boundary)

    def test_remote_payloads_hide_physical_context_and_preserve_saved_locations(self):
        self.state["locations"]["bus"]["name"] = "TRAM_BI_MAT_774"
        self.state["locations"]["bus"]["desc"] = "VITRI_RIENG_774"
        self.state["active_channel"] = {"channel_type": "dm_text", "participants": ["user", self.khanh]}
        before = copy.deepcopy(self.state["entities"])
        payloads = []
        events, captured = self.run_turn("Chào Khánh.", force=self.khanh, real_update=True,
                                         api_key="fixture", decision_payloads=payloads)
        errors = [event for event in events if event["type"] == "error"]
        self.assertEqual(errors, [])
        self.assertGreaterEqual(len(payloads), 2)
        for payload in [captured["writer"]["messages"], *payloads]:
            rendered = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("TRAM_BI_MAT_774", rendered)
            self.assertNotIn("VITRI_RIENG_774", rendered)
            self.assertNotIn("Có mặt vật lý", rendered)
            self.assertNotIn("vừa mới xuất hiện", rendered)
        state = next(event["state"] for event in events if event["type"] == "commit")
        for cid, original in before.items():
            self.assertEqual(state["entities"][cid].get("location_id"), original.get("location_id"))
            self.assertEqual(state["entities"][cid].get("transit"), original.get("transit"))
        self.assertNotIn("_simulation_remote_projection", state)

        request = {"pack": self.pack, "state": self.state, "history": [], "user_msg": "Chào Khánh.",
                   "force_speaker": self.khanh, "options": {}}
        handler = object.__new__(server.Handler)
        handler.path = "/api/group/preview"
        handler._body = lambda: json.dumps(request, ensure_ascii=False).encode()
        preview = {}
        handler._json = lambda body, code=200: preview.update(body=body, code=code)
        handler.do_POST()
        self.assertEqual(preview["code"], 200)
        self.assertNotIn("TRAM_BI_MAT_774", json.dumps(preview["body"]["messages"], ensure_ascii=False))
        captured_replay = {}
        def writer(key, pack, state, history, decision, source, options, gen, messages, lore, use_trans, streams, emit):
            captured_replay["messages"] = copy.deepcopy(messages)
            return {"text": "Chào.", "cost": 0, "usage": {}, "judge": None, "rejudge": None,
                    "translation": None, "pass1": None, "pass2": None, "draft": "", "reasoning": ""}
        replay = {**request, "replay_ctx": {"state_before": self.state, "history_before": [],
                  "user_msg": "Chào Khánh.", "force_speaker": self.khanh}}
        with patch.object(server, "env", return_value=""), patch.object(server.turn_writer, "render_turn", side_effect=writer):
            handler._group_replay(replay)
        self.assertEqual(preview["body"]["messages"], captured_replay["messages"])

    def test_writer_claims_do_not_modify_or_reveal_facts(self):
        fact = {"id": "secret", "text": "HOA-17", "status": "secret", "known_by": ["user", self.vy]}
        self.state["hard_memory"] = [fact]
        questions = []
        with patch.object(server.group, "extract_json", side_effect=AssertionError("Writer output must not be extracted")):
            events, _ = self.run_turn("Chào cả nhà.", force=self.vy, real_update=True, api_key="fixture",
                                      writer_text="Tôi đã đứng cùng Vy. Mã dùng để mở két.",
                                      decision_answers={"mem_worthy": {"noul": 1},
                                                        "fact_reveal__secret": {"noul": 1}},
                                      decision_questions=questions)
        self.assertFalse(any(event["type"] == "error" for event in events))
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["state"]["hard_memory"], [fact])
        self.assertFalse(any("fact_reveal__secret" in q for q in questions))
        self.assertFalse(any("mem_worthy" in q for q in questions))

    def test_event_recall_after_restart_preserves_audience_and_window(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")):
            server.db.upsert_session("simulation-test", "group", "Test", self.pack, self.state, [])
            events, _ = self.run_turn('Tôi ghé tai Vy nói nhỏ: "Mã là HOA-17".', force=self.vy,
                                      real_db=True, real_update=True, api_key="fixture",
                                      writer_text="Mã dùng để mở KET_BIA_837. Tôi đã đứng ở NOI_BIA_837.",
                                      decision_answers={"mem_worthy": {"noul": 1}})
            self.assertFalse(any(e["type"] == "error" for e in events))
            saved = server.db.get_session("simulation-test")
            self.assertEqual(saved["state"]["hard_memory"], self.state["hard_memory"])
            self.state = saved["state"]
            events, observed = self.run_turn("Chào Tuấn.", force=self.tuan, real_db=True, request_id="observe")
            self.assertFalse(any(e["type"] == "error" for e in events))
            observed_prompt = json.dumps(observed["writer"]["messages"], ensure_ascii=False)
            self.assertIn("Có người ghé lại nói nhỏ, không nghe rõ nội dung.", observed_prompt)
            self.assertNotIn("HOA-17", observed_prompt)
            saved = server.db.get_session("simulation-test")
            history = saved["history"]
            for turn in range(5, 105):
                history.append({"speaker": "user", "turn_id": turn, "events": [{"actor_id": "user",
                                "kind": "speech", "text": f"Chuyện thường ngày {turn}",
                                "witnesses": ["user", self.vy, self.tuan, self.khanh]}]})
            self.state = saved["state"]
            server.db.upsert_session("simulation-test", "group", "Test", self.pack, self.state, history)
            self.state = server.db.get_session("simulation-test")["state"]
            events, captured = self.run_turn("Vy ơi, mã lúc trước là gì nhỉ?", force=self.vy, real_db=True,
                                             request_id="recall-vy")
            self.assertFalse(any(e["type"] == "error" for e in events))
            writer = captured["writer"]
            self.assertEqual(len(writer["history"]), 20)
            messages = json.dumps(writer["messages"], ensure_ascii=False)
            self.assertIn("HOA-17", messages)
            self.assertIn("chưa được kiểm chứng", messages)
            zone4 = writer["messages"][-1]["content"]
            self.assertIn("người chơi thì thầm", zone4)
            self.assertLess(zone4.index("[LỜI ĐÃ NGHE TỪ CÁC LƯỢT TRƯỚC]"), zone4.index("Tin vừa rồi cần đáp lại"))
            self.assertLess(zone4.index("Tin vừa rồi cần đáp lại"), zone4.index("[RANH GIỚI CẢNH VÀ ĐIỀU NHÂN VẬT BIẾT]"))
            self.assertNotIn("KET_BIA_837", messages)
            self.assertNotIn("NOI_BIA_837", messages)
            self.assertNotIn("_simulation_recall", json.dumps(server.db.get_session("simulation-test"), ensure_ascii=False))
            saved = server.db.get_session("simulation-test")
            self.state = saved["state"]
            self.state["entities"][self.khanh]["location_id"] = "bus"
            self.state["active_channel"]["participants"].append(self.khanh)
            server.db.upsert_session("simulation-test", "group", "Test", self.pack, self.state, saved["history"])
            self.state = server.db.get_session("simulation-test")["state"]
            for cid in (self.tuan, self.khanh):
                _, captured = self.run_turn("Mã lúc trước là gì?", force=cid, real_db=True,
                                            request_id="request-" + cid)
                self.assertNotIn("HOA-17", json.dumps(captured["writer"]["messages"], ensure_ascii=False))
                self.state = server.db.get_session("simulation-test")["state"]

    def test_two_hop_relay_persists_through_one_hundred_turns(self):
        from iso_engine.event_memory import inspect_memories

        with tempfile.TemporaryDirectory() as temporary, patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")):
            server.db.upsert_session("simulation-test", "group", "Test", self.pack, self.state, [])

            def saved_turn(text, speaker, writer_text, request_id):
                events, captured = self.run_turn(text, force=speaker, writer_text=writer_text,
                                                 request_id=request_id, real_db=True)
                self.assertFalse(any(event["type"] == "error" for event in events), events)
                commit = next(event for event in events if event["type"] == "commit")
                self.state = server.db.get_session("simulation-test")["state"]
                return commit, captured

            whisper, _ = saved_turn('Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”.', self.vy,
                                    "Ừ, mình nghe rồi.", "whisper")
            self.assertEqual(whisper["turn"]["user_events"][0]["witnesses"], ["user", self.vy])
            first_relay, _ = saved_turn("Vy hãy nói cho Tuấn nghe.", self.vy,
                                        'Vy nói “Mã là HOA-17”.', "vy-relay")
            self.assertIn(self.tuan, first_relay["turn"]["witnesses"])
            self.assertNotIn(self.khanh, first_relay["turn"]["witnesses"])

            saved = server.db.get_session("simulation-test")
            self.assertEqual(inspect_memories(saved["history"], self.khanh, "HOA-17"), [])
            # Move the player and Tuấn to Khánh, keeping Vy at the bus stop.
            saved["state"]["entities"]["user"]["location_id"] = "yard"
            saved["state"]["entities"][self.tuan]["location_id"] = "yard"
            saved["state"]["active_channel"]["participants"] = ["user", self.tuan, self.khanh]
            server.db.upsert_session("simulation-test", "group", "Test", saved["pack"], saved["state"], saved["history"])
            self.state = server.db.get_session("simulation-test")["state"]

            _, before = saved_turn("Chào Khánh.", self.khanh, "Chào bạn.", "before-second-relay")
            self.assertNotIn("HOA-17", json.dumps(before["writer"]["messages"], ensure_ascii=False))
            second_relay, _ = saved_turn("Tuấn hãy nói cho Khánh nghe.", self.tuan,
                                         'Tuấn nói “Mã là HOA-17”.', "tuan-relay")
            self.assertIn(self.khanh, second_relay["turn"]["witnesses"])
            self.assertNotIn(self.vy, second_relay["turn"]["witnesses"])
            saved = server.db.get_session("simulation-test")
            known = inspect_memories(saved["history"], self.khanh, "HOA-17")
            self.assertEqual(len(known), 1)
            self.assertEqual((known[0]["actor_id"], known[0]["source_type"], known[0]["text"]),
                             (self.tuan, "relay", "Mã là HOA-17"))
            self.assertNotIn(self.vy, json.dumps(known, ensure_ascii=False))

            _, recent = saved_turn("Khánh ơi, mã là gì?", self.khanh, "Mình nghe Tuấn nói rồi.", "recent-recall")
            self.assertTrue(any(item.get("speaker") == self.tuan and "HOA-17" in item.get("content", "")
                                for item in recent["writer"]["history"]))
            self.assertNotIn("Vy", json.dumps(recent["writer"]["history"], ensure_ascii=False))
            for index in range(100):
                saved_turn("Tôi nhìn quanh.", self.khanh, "Cảnh vẫn yên bình.", f"filler-{index}")
            # Each filler went through the live handler and an atomic SQLite commit.
            self.state = server.db.get_session("simulation-test")["state"]
            _, recalled = saved_turn("Khánh ơi, mã lúc trước là gì?", self.khanh,
                                     "Mình nhớ rồi.", "after-100")
            zone4 = recalled["writer"]["messages"][-1]["content"]
            memory = zone4.split("[LỜI ĐÃ NGHE TỪ CÁC LƯỢT TRƯỚC]", 1)[1].split("[", 1)[0]
            self.assertIn("Tuấn nói (theo lời kể): Mã là HOA-17", memory)
            self.assertNotIn("Vy", memory)
            saved = server.db.get_session("simulation-test")
            known = inspect_memories(saved["history"], self.khanh, "HOA-17")
            self.assertEqual(len(known), 1)
            self.assertEqual(known[0]["actor_id"], self.tuan)
            self.assertNotIn(self.vy, json.dumps(known, ensure_ascii=False))

    def test_belief_prompts_match_live_preview_replay_without_state_change(self):
        self.state["entities"]["user"]["location_id"] = "yard"
        self.state["entities"][self.tuan]["location_id"] = "yard"
        self.state["entities"][self.vy]["location_id"] = "bus"
        self.state["active_channel"] = {"channel_type": "in_person", "participants": ["user", self.tuan]}
        edges = self.state["relationships"]["edges"].setdefault(self.tuan, {})
        edges.setdefault(self.vy, {})["trust"] = 90
        edges.setdefault("user", {})["trust"] = 20
        history = [
            {"speaker": "user", "turn_id": 1, "events": [{"actor_id": "user", "kind": "whisper",
             "text": 'Tôi nói với Vy “Nem đang ở trạm xe buýt”', "witnesses": ["user", self.vy]}]},
            {"speaker": self.vy, "turn_id": 2, "events": [{"actor_id": self.vy, "kind": "speech",
             "text": 'Vy kể “Nem đang ở trạm xe buýt”', "witnesses": [self.vy, self.tuan]}]},
            {"speaker": "user", "turn_id": 3, "events": [{"actor_id": "user", "kind": "speech",
             "text": 'Tôi nói “Nem ở sân trường”', "witnesses": ["user", self.tuan]}]},
        ]
        text = "Tuấn ơi, Nem lúc trước ở đâu?"
        for extra in (0, 100):
            with self.subTest(extra=extra):
                old = copy.deepcopy(history)
                old.extend({"speaker": "user", "turn_id": n, "events": [{"actor_id": "user", "kind": "speech",
                           "text": f"Chuyện thường ngày {n}", "witnesses": ["user", self.tuan]}]}
                           for n in range(4, 4 + extra))
                events, captured = self.run_turn(text, history=old, force=self.tuan)
                self.assertFalse(any(event["type"] == "error" for event in events))
                commit = next(event for event in events if event["type"] == "commit")
                self.assertEqual(commit["state"]["entities"]["user"]["location_id"], "yard")
                self.assertEqual(commit["state"]["hard_memory"], self.state["hard_memory"])
                self.assertNotIn("_simulation_recent_beliefs", commit["state"])
                messages = captured["writer"]["messages"]
                self.assertIn("đang nghiêng về", messages[-1]["content"])
                self.assertIn("nghi ngờ", messages[-1]["content"])

                request = {"pack": self.pack, "state": self.state, "history": old, "user_msg": text,
                           "options": {}, "force_speaker": self.tuan}
                handler = object.__new__(server.Handler)
                handler.path = "/api/group/preview"
                handler._body = lambda: json.dumps(request, ensure_ascii=False).encode()
                preview = {}
                handler._json = lambda body, code=200: preview.update(body=body, code=code)
                handler.do_POST()
                self.assertEqual(preview["code"], 200)
                self.assertEqual(preview["body"]["messages"], messages)
                replay_messages = {}
                def writer(key, pack, state, hist, decision, source, options, gen, msgs, lore, trans, streams, emit):
                    replay_messages["messages"] = copy.deepcopy(msgs)
                    return {"text": "Chào.", "cost": 0, "usage": {}, "judge": None, "rejudge": None,
                            "translation": None, "pass1": None, "pass2": None, "draft": "", "reasoning": ""}
                replay = {**request, "replay_ctx": {"state_before": self.state, "history_before": old,
                          "user_msg": text, "force_speaker": self.tuan}}
                with patch.object(server, "env", return_value=""), patch.object(server.turn_writer, "render_turn", side_effect=writer):
                    handler._group_replay(replay)
                self.assertEqual(replay_messages["messages"], messages)

    def test_private_lore_and_old_summaries_do_not_reach_other_speaker(self):
        self.pack["lore"].append({"id": "private-test", "title": "Private", "content": "HOA-17",
                                  "activation": "constant", "known_by": [self.vy]})
        self.state["story_arc"] = "HOA-17"
        self.state["recent_scenes"] = ["HOA-17"]
        events, captured = self.run_turn("Chào Tuấn.", force=self.tuan)
        self.assertTrue(any(event["type"] == "commit" for event in events))
        self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))

    def test_legacy_witness_lists_and_unscoped_lorebooks_fail_closed(self):
        history = [{"speaker": "user", "content": "HOA-17", "witnesses": ["user", self.tuan]}]
        visible = server.simulation.visible_history(history, [self.tuan])
        self.assertEqual(visible, [])
        books = [{"entries": [{"content": "HOA-17"}, {"content": "Công khai", "visibility": "public"}]}]
        self.assertEqual(server.simulation.scoped_lorebooks(books, [self.tuan])[0]["entries"],
                         [{"content": "Công khai", "visibility": "public"}])

    def test_director_receives_common_history_and_cost_is_counted(self):
        history = [{"speaker": "user", "content": "HOA-17", "witnesses": ["user", self.vy]},
                   {"speaker": "user", "content": "Chào mọi người."}]
        captured = {}
        def direct(key, model, pack, state, visible, **kwargs):
            captured["history"] = copy.deepcopy(visible)
            return {"speaker": self.tuan, "cost": 0.25, "user_time_delta": "brief"}
        with patch.object(server.group, "direct", side_effect=direct):
            dec, state, cost = server.turn_pipeline.route_turn(
                "fixture-key", "fake", "", self.pack, self.state, history,
                source="user", channel_override="auto", mode="single", new_user_turn=True,
            )
        self.assertEqual(dec["speaker"], self.tuan)
        self.assertEqual(cost, 0.25)
        self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))
        self.assertNotEqual(state["clock"], self.state["clock"])

    def test_plans_keep_time_and_place_through_save_reload_and_retry(self):
        self.state["clock"] = {"mode": "calendar", "year": 2026, "month": 12, "day": 13, "hour": 8, "minute": 0}
        self.state["locations"]["library"] = {"name": "thư viện", "parent": None, "desc": "", "tags": [],
                                                "travel_min": 8, "lore_ids": []}
        original_clock = copy.deepcopy(self.state["clock"])
        original_location = self.state["entities"]["user"]["location_id"]
        with tempfile.TemporaryDirectory() as temporary, patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")):
            server.db.upsert_session("simulation-test", "group", "Test", self.pack, self.state, [])
            false_decision = {"user_time_delta": "next_morning", "user_move_to": "library", "speaker": self.vy, "cost": 0}
            with patch.object(server.group, "direct", return_value=false_decision):
                for index, text in enumerate((
                    'Tôi ghé tai Vy nói nhỏ “Mai gặp nhau lúc 8 giờ ở thư viện nhé.”',
                    'Tôi định đi đến thư viện ngày mai.',
                    'Hẹn gặp ở thư viện lúc 15:30 ngày mai.',
                    'Dời hẹn ở thư viện sang 9 giờ ngày mai.',
                    'Hủy hẹn ở thư viện.',
                )):
                    self.state = server.db.get_session("simulation-test")["state"]
                    events, _ = self.run_turn(text, force=self.vy, real_db=True, real_update=True,
                                              api_key="fixture", request_id=f"plan-{index}")
                    self.assertFalse(any(event["type"] == "error" for event in events), events)
                    commit = next(event for event in events if event["type"] == "commit")
                    self.assertEqual(commit["state"]["clock"], original_clock, text)
                    self.assertEqual(commit["state"]["entities"]["user"]["location_id"], original_location, text)
                    self.assertNotIn("_simulation_agenda", commit["state"])
                    if index == 0:
                        # A retried request uses the original revision and returns the saved commit.
                        retry, _ = self.run_turn(text, force=self.vy, real_db=True, real_update=True,
                                                 api_key="fixture", request_id="plan-0")
                        self.assertEqual(next(event for event in retry if event["type"] == "commit"), commit)
            saved = server.db.get_session("simulation-test")
            self.assertEqual(saved["state"]["clock"], original_clock)
            self.assertEqual(saved["state"]["entities"]["user"]["location_id"], original_location)
            self.assertNotIn("_simulation_agenda", json.dumps(saved, ensure_ascii=False))
            from iso_engine import agenda
            vy = agenda.project(saved["history"], [self.vy], saved["state"]["clock"])
            tuan = agenda.project(saved["history"], [self.tuan], saved["state"]["clock"])
            self.assertTrue(any("Mai gặp nhau" in item["text"] for item in vy))
            self.assertFalse(any("Mai gặp nhau" in item["text"] for item in tuan))
            self.assertTrue(any(item["kind"] == "intention" for item in vy))

    def test_reschedule_and_cancel_one_known_appointment(self):
        self.state["clock"] = {"mode": "calendar", "year": 2026, "month": 12, "day": 13, "hour": 8, "minute": 0}
        with tempfile.TemporaryDirectory() as temporary, patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")):
            server.db.upsert_session("simulation-test", "group", "Test", self.pack, self.state, [])
            for index, text in enumerate(('Hẹn gặp ở thư viện lúc 15:30 ngày mai.',
                                          'Dời hẹn ở thư viện sang 9 giờ ngày mai.',
                                          'Hủy hẹn ở thư viện.')):
                self.state = server.db.get_session("simulation-test")["state"]
                events, _ = self.run_turn(text, force=self.vy, real_db=True, request_id=f"schedule-{index}")
                self.assertFalse(any(event["type"] == "error" for event in events), events)
            saved = server.db.get_session("simulation-test")
            from iso_engine import agenda
            entries = agenda.project(saved["history"], [self.vy], saved["state"]["clock"])
            self.assertEqual([entry["status"] for entry in entries], ["cancelled", "cancelled", "rescheduled"])
            self.assertEqual(entries[-1]["due"]["hour"], 15)
            self.assertEqual(entries[-2]["due"]["hour"], 9)
            self.assertEqual(entries[0]["replaces"]["turn_id"], entries[1]["turn_id"])

    def test_agenda_writer_preview_replay_and_actual_movement(self):
        self.state["clock"] = {"mode": "calendar", "year": 2026, "month": 12, "day": 13, "hour": 8, "minute": 0}
        with tempfile.TemporaryDirectory() as temporary, patch.object(server.db, "DB_PATH", str(Path(temporary) / "sim.db")):
            server.db.upsert_session("simulation-test", "group", "Test", self.pack, self.state, [])
            events, _ = self.run_turn('Tôi ghé tai Vy nói nhỏ “Mai gặp nhau lúc 8 giờ ở thư viện nhé.”',
                                      force=self.vy, real_db=True, request_id="private-plan")
            self.assertFalse(any(e["type"] == "error" for e in events))
            saved = server.db.get_session("simulation-test")
            self.state = saved["state"]
            old = saved["history"]
            text = "Vy ơi, hẹn thế nào?"
            events, captured = self.run_turn(text, force=self.vy, real_db=True, request_id="ask-plan")
            self.assertFalse(any(e["type"] == "error" for e in events))
            messages = captured["writer"]["messages"]
            zone = messages[-1]["content"]
            self.assertIn("[LỊCH HẸN VÀ DỰ ĐỊNH ĐƯỢC BIẾT]", zone)
            self.assertIn("thư viện", zone)
            self.assertIn("chưa xác nhận đã xảy ra", zone)
            self.assertNotIn("_simulation_agenda", json.dumps(server.db.get_session("simulation-test"), ensure_ascii=False))

            request = {"pack": self.pack, "state": self.state, "history": old, "user_msg": text,
                       "options": {}, "force_speaker": self.vy}
            handler = object.__new__(server.Handler)
            handler.path = "/api/group/preview"
            handler._body = lambda: json.dumps(request, ensure_ascii=False).encode()
            preview = {}
            handler._json = lambda body, code=200: preview.update(body=body, code=code)
            handler.do_POST()
            self.assertEqual(preview["code"], 200)
            self.assertEqual(preview["body"]["messages"], messages)
            replay_messages = {}
            def writer(key, pack, state, history, decision, source, options, gen, msgs, lore, trans, streams, emit):
                replay_messages["messages"] = copy.deepcopy(msgs)
                return {"text": "Chào.", "cost": 0, "usage": {}, "judge": None, "rejudge": None,
                        "translation": None, "pass1": None, "pass2": None, "draft": "", "reasoning": ""}
            replay = {**request, "replay_ctx": {"state_before": self.state, "history_before": old,
                      "user_msg": text, "force_speaker": self.vy}}
            with patch.object(server, "env", return_value=""), patch.object(server.turn_writer, "render_turn", side_effect=writer):
                handler._group_replay(replay)
            self.assertEqual(replay_messages["messages"], messages)
            tuan_state, _ = server.simulation.context(self.pack, self.state, old, {"speaker": self.tuan}, recall=True)
            self.assertEqual(tuan_state["_simulation_agenda"], [])
            shared_state, _ = server.simulation.context(self.pack, self.state, old, {"speaker": self.vy},
                                                         viewers=[self.vy, self.tuan], recall=True)
            self.assertEqual(shared_state["_simulation_agenda"], [])

        actual = [{"speaker": "user", "content": "Tôi đi đến sân trường và hẹn Vy ngày mai."}]
        _, moved, _ = server.turn_pipeline.route_turn("", "", "", self.pack, self.state, actual,
                                                       source="user", channel_override="auto", mode="single", new_user_turn=True)
        self.assertEqual(moved["entities"]["user"]["location_id"], "yard")
        with patch.object(server.group, "direct", return_value={"user_time_delta": "next_morning", "cost": 0}):
            _, moved, _ = server.turn_pipeline.route_turn("fixture", "", "", self.pack, self.state,
                                                           [{"speaker": "user", "content": "Tôi đi đến sân trường và hẹn Vy ngày mai."}],
                                                           source="user", channel_override="auto", mode="single", new_user_turn=True)
        self.assertEqual(moved["entities"]["user"]["location_id"], "yard")
        self.assertEqual((moved["clock"]["day"], moved["clock"]["hour"], moved["clock"]["minute"]), (13, 8, 5))

    def test_future_appointment_does_not_advance_clock(self):
        history = [{"speaker": "user", "content": 'Tôi nói với Vy: “Mai gặp nhau lúc 8 giờ nhé.”'}]
        _, state, _ = server.turn_pipeline.route_turn(
            "", "", "", self.pack, self.state, history,
            source="user", channel_override="auto", mode="single", new_user_turn=True,
        )
        self.assertEqual(state["clock"], self.state["clock"])

    def test_preview_and_replay_keep_private_event_out_of_prompt(self):
        self.state["entities"]["user"]["location_id"] = "yard"
        self.state["active_channel"]["participants"] = ["user", self.khanh]
        old_history = [{"speaker": "user", "content": "Mã HOA-17",
                        "events": [{"text": "Mã HOA-17", "witnesses": ["user", self.vy]}]}]
        request = {"pack": self.pack, "state": self.state, "history": old_history,
                   "user_msg": "Chào Khánh.", "options": {}, "force_speaker": self.khanh}
        handler = object.__new__(server.Handler)
        handler.path = "/api/group/preview"
        handler._body = lambda: json.dumps(request, ensure_ascii=False).encode()
        result = {}
        handler._json = lambda body, code=200: result.update(body=body, code=code)
        handler.do_POST()
        self.assertEqual(result["code"], 200)
        self.assertNotIn("HOA-17", json.dumps(result["body"]["messages"], ensure_ascii=False))

        captured = {}
        def writer(key, pack, state, history, decision, source, options, gen, messages, lore, use_trans, streams, emit):
            captured["payload"] = {"history": history, "messages": messages, "state": state}
            return {"text": "Chào.", "cost": 0, "usage": {}, "judge": None, "rejudge": None,
                    "translation": None, "pass1": None, "pass2": None, "draft": "", "reasoning": ""}
        replay_request = {**request, "replay_ctx": {"state_before": self.state, "history_before": old_history,
                          "user_msg": "Chào Khánh.", "force_speaker": self.khanh}}
        with patch.object(server, "env", return_value=""), patch.object(server.turn_writer, "render_turn", side_effect=writer):
            handler._group_replay(replay_request)
        self.assertNotIn("HOA-17", json.dumps(captured, ensure_ascii=False))
        self.assertEqual(result["body"]["messages"], captured["payload"]["messages"])


    def test_ben_nghe_move_before_quoted_question_and_plans(self):
        path = Path(__file__).resolve().parents[2] / "samples" / "dai_hoc_ben_nghe_world.json"
        pack, _ = server.rpformat.load_world(json.loads(path.read_text(encoding="utf-8")))
        initial = server.rpformat.bootstrap_session(pack)
        initial["simulation_enabled"] = True
        initial["entities"]["user"]["location_id"] = "tram_xe_buyt"
        initial["entities"]["vy"]["location_id"] = "tram_xe_buyt"
        initial["entities"]["khanh"]["location_id"] = "san_truong"
        initial["active_channel"] = {"channel_type": "in_person", "participants": ["user", "vy"]}
        text = 'Tôi đi đến sân trường và hỏi Khánh: "Lúc nãy Vy có nói cho chị biết mã đó chưa? Nếu chưa thì thôi nha."'
        history = [{"speaker": "user", "content": text}]
        decision, state, _ = server.turn_pipeline.route_turn(
            "", "", "", pack, initial, history, source="user", channel_override="auto", mode="single", new_user_turn=True,
        )
        self.assertEqual(state["entities"]["user"]["location_id"], "san_truong")
        self.assertEqual(decision["speaker"], "khanh")
        self.assertEqual([event["kind"] for event in history[-1]["events"]], ["move", "speech"])
        self.assertEqual(history[-1]["events"][-1]["witnesses"], ["user", "khanh"])
        for plan in (
            'Tôi định đi đến sân trường và hỏi Khánh: "Chị có biết không?"',
            'Nếu tôi đi đến sân trường và hỏi Khánh: "Chị biết không?"',
            'Tôi có đi đến sân trường và hỏi Khánh không?',
            'Tôi hỏi Vy: "Tôi đi đến sân trường và hỏi Khánh nhé?"',
        ):
            with self.subTest(plan=plan):
                history = [{"speaker": "user", "content": plan}]
                _, state, _ = server.turn_pipeline.route_turn(
                    "", "", "", pack, initial, history, source="user", channel_override="auto", mode="single", new_user_turn=True,
                )
                self.assertEqual(state["entities"]["user"]["location_id"], "tram_xe_buyt")


if __name__ == "__main__":
    unittest.main()
