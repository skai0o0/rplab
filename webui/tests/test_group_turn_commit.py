"""Offline checks for the group turn's streaming commit boundary."""

import copy
import io
import importlib
import json
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

webui_dir = Path(__file__).resolve().parents[1]
local_names = {path.stem for path in webui_dir.glob("*.py")}
saved_modules = {name: sys.modules.pop(name) for name in local_names if name in sys.modules}
saved_path = sys.path[:]
sys.path.insert(0, str(webui_dir))
try:
    server = importlib.import_module("server")
finally:
    sys.path[:] = saved_path
    for name in local_names:
        sys.modules.pop(name, None)
    sys.modules.update(saved_modules)


class GroupTurnCommitTests(unittest.TestCase):
    def run_turn(self, writer, update_error=None, summary=None, trace_error=False, *,
                 write_options=None, judge_turn=None, translate_turn=None, replay=False):
        handler = object.__new__(server.Handler)
        handler.wfile = io.BytesIO()
        handler.send_response = lambda *_: None
        handler.send_header = lambda *_: None
        handler.end_headers = lambda: None
        handler._spawn_async_summary = lambda *args, **kwargs: None
        initial_state = {"active_channel": {"channel_type": "in_person", "participants": ["user", "npc"]}}
        request = {"session_id": "test", "pack": {"format": "world-v2"},
                   "state": initial_state, "history": [], "user_msg": "Chào", "options": write_options or {}}
        decision = {"speaker": server.group.NARRATOR, "speaker_name": "Người dẫn chuyện",
                    "owed": [], "arriving": [], "cost": 0}

        def update(*args, **kwargs):
            if update_error:
                raise RuntimeError(update_error)
            return {**copy.deepcopy(args[4]), "updated": True}, {"next_speaker": None}

        def save_trace(*args):
            if trace_error:
                raise OSError("trace failed")
            return {}

        with server.SUMMARY_LOCK:
            server.SUMMARY_JOBS.clear()
            if summary:
                server.SUMMARY_JOBS["test"] = summary
        with ExitStack() as stack:
            replacements = {
                "env": lambda *_: "",
                "_log_turn_error": lambda *args, **kwargs: None,
                "turn_writer._resolve_turn_pronouns": lambda *args: ({}, None),
                "stream_openai": writer,
                "effective_writer_options": lambda options: options,
                "group._ensure_v2_state": lambda pack, state: state,
                "group.user_name_of": lambda pack: "Player",
                "group.direct": lambda *args, **kwargs: decision,
                "group.apply_pre_render_updates": lambda key, model, pack, state, history, dec: (state, 0),
                "group.compile_context_4zones": lambda *args, **kwargs: [],
                "group.update_state": update,
                "group.summary_due": lambda *args, **kwargs: False,
                "prompts.split_4zones": lambda messages: {},
                "prompts.compute_state_diff": lambda *args: {},
                "prompts.save_trace": save_trace,
                "translator.is_enabled": lambda options: bool(options.get("translate_enabled")),
            }
            if judge_turn is not None:
                replacements["judge.judge"] = judge_turn
            if translate_turn is not None:
                replacements["translator.apply_pivot_instruction"] = lambda messages, *_: messages
                replacements["translator.run_translate"] = translate_turn
            for name, replacement in replacements.items():
                owner = server
                parts = name.split(".")
                for part in parts[:-1]:
                    owner = getattr(owner, part)
                stack.enter_context(patch.object(owner, parts[-1], replacement))
            server.Handler._group_turn(handler, request)
            if replay:
                return server.Handler._group_replay(handler, {
                    **request,
                    "replay_ctx": {
                        "state_before": initial_state, "history_before": [],
                        "user_msg": request["user_msg"],
                    },
                })["replay"]
        events = [json.loads(line[6:]) for line in handler.wfile.getvalue().decode().splitlines() if line.startswith("data: ")]
        return events

    def test_success_commits_final_content_and_updated_state(self):
        events = self.run_turn(lambda *args: iter([{"type": "content", "text": "  Xin chào  "}]))
        commit = next(event for event in events if event["type"] == "commit")
        self.assertEqual(commit["turn"]["content"], "Xin chào")
        self.assertEqual(commit["turn"]["user_witnesses"], ["user", "npc"])
        self.assertTrue(commit["state"]["updated"])
        self.assertGreater(next(i for i, e in enumerate(events) if e["type"] == "commit"),
                           next(i for i, e in enumerate(events) if e["type"] == "turn"))

    def test_writer_error_after_partial_content_does_not_commit(self):
        def writer(*args):
            yield {"type": "content", "text": "Một phần"}
            raise RuntimeError("writer failed")
        events = self.run_turn(writer)
        self.assertIn("content", [event["type"] for event in events])
        self.assertIn("error", [event["type"] for event in events])
        self.assertNotIn("commit", [event["type"] for event in events])

    def test_empty_writer_and_failed_state_do_not_commit(self):
        for writer, error in [(lambda *args: iter([]), None),
                              (lambda *args: iter([{"type": "content", "text": "Xin chào"}]), "update failed")]:
            with self.subTest(error=error):
                events = self.run_turn(writer, error)
                self.assertIn("error", [event["type"] for event in events])
                self.assertNotIn("commit", [event["type"] for event in events])

    def test_failed_turn_keeps_pending_summary(self):
        job = {"done": True, "error": "summary failed"}
        self.run_turn(lambda *args: iter([]), summary=job)
        self.assertIs(server.SUMMARY_JOBS["test"], job)

    def test_trace_failure_does_not_fail_committed_turn(self):
        events = self.run_turn(lambda *args: iter([{"type": "content", "text": "Chào"}]), trace_error=True)
        types = [event["type"] for event in events]
        self.assertIn("commit", types)
        self.assertIn("done", types)
        self.assertNotIn("error", types)

    def test_live_and_replay_share_optional_gate_and_rewrite(self):
        writes = []
        judged = []

        def writer(messages, options):
            writes.append(options)
            yield {"type": "content", "text": "Đã sửa" if messages else "Bản nháp"}

        def judge_turn(key, model, prev, user_msg, draft, *args, **kwargs):
            judged.append(draft)
            passed = draft == "Đã sửa"
            return {"passed": passed, "failed": [] if passed else ["tra_loi_dung"], "score": int(passed)}

        without_gate = self.run_turn(writer, judge_turn=judge_turn)
        self.assertNotIn("judge", [event["type"] for event in without_gate])
        self.assertEqual(judged, [])
        self.assertEqual(len(writes), 1)

        options = {"gate": True, "max_tokens": 2200}
        live = self.run_turn(writer, write_options=options, judge_turn=judge_turn)
        commit = next(event for event in live if event["type"] == "commit")
        replay = self.run_turn(writer, write_options=options, judge_turn=judge_turn, replay=True)
        self.assertEqual(commit["turn"]["content"], replay["text"])
        self.assertEqual(replay["text"], "Đã sửa")
        self.assertEqual(replay["draft"], "Bản nháp")
        self.assertEqual(judged, ["Bản nháp", "Đã sửa"] * 3)
        self.assertEqual([option["max_tokens"] for option in writes[1:]], [2200, 4400] * 3)

    def test_director_failure_uses_explicit_addresses_and_seals_witnesses(self):
        sample = Path(__file__).resolve().parents[2] / "samples" / "dai_hoc_ben_nghe_world.json"
        pack, _ = server.rpformat.load_world(json.loads(sample.read_text(encoding="utf-8")))
        state = server.rpformat.bootstrap_session(pack)
        cast = server.group.cast_by_id(pack)
        first, second = list(cast)[:2]
        user_loc = state["entities"]["user"]["location_id"]
        state["entities"][first]["location_id"] = user_loc
        state["entities"][second]["location_id"] = user_loc
        history = [{"speaker": "user", "content": f"@{first} và @{second}, cho ý kiến nhé."}]
        with patch.object(server.group, "direct", side_effect=OSError("offline")):
            decision, final_state, _ = server.turn_pipeline.route_turn(
                "", "director", "extractor", pack, state, history,
                source="user", channel_override="in_person", mode="single", new_user_turn=True,
            )
        self.assertEqual(decision["speaker"], first)
        self.assertEqual(decision["owed"], [second])
        self.assertEqual(history[-1]["witnesses"], final_state["active_channel"]["participants"])
        self.assertIn(first, history[-1]["witnesses"])

    def test_optional_translation_is_shared_by_stream_and_replay(self):
        translated = []

        def writer(*args):
            yield {"type": "content", "text": "Raw"}

        def translate_turn(raw, *args, on_chunk=None, **kwargs):
            translated.append(raw)
            text = "Bản dịch"
            if on_chunk is not None:
                on_chunk(text)
            return text, {"cost": 0}

        off = self.run_turn(writer, translate_turn=translate_turn)
        self.assertEqual(next(event["turn"]["content"] for event in off if event["type"] == "commit"), "Raw")
        self.assertEqual(translated, [])

        options = {"translate_enabled": True}
        live = self.run_turn(writer, write_options=options, translate_turn=translate_turn)
        replay = self.run_turn(writer, write_options=options, translate_turn=translate_turn, replay=True)
        self.assertIn("translation", [event["type"] for event in live])
        self.assertEqual(next(event["turn"]["content"] for event in live if event["type"] == "commit"), replay["text"])
        self.assertEqual(replay["text"], "Bản dịch")

    def test_movement_and_place_lore_survive_director_failure_and_preview(self):
        sample = Path(__file__).resolve().parents[2] / "samples" / "dai_hoc_ben_nghe_world.json"
        pack, _ = server.rpformat.load_world(json.loads(sample.read_text(encoding="utf-8")))
        state = server.rpformat.bootstrap_session(pack)
        origin = state["entities"]["user"]["location_id"]
        message = "*Mình đi lên tầng 4 thư viện.*"
        history = [{"speaker": "user", "content": message}]
        target = "tang_4_thu_vien"
        with patch.object(server.group, "direct", side_effect=OSError("offline")):
            _, moved, _ = server.turn_pipeline.route_turn(
                "", "director", "extractor", pack, state, history,
                source="user", channel_override="in_person", mode="single", new_user_turn=True,
            )
        self.assertEqual(moved["entities"]["user"]["location_id"], target)
        self.assertEqual(state["entities"]["user"]["location_id"], origin)

        handler = object.__new__(server.Handler)
        handler.path = "/api/group/preview"
        handler._body = lambda: json.dumps({
            "pack": pack, "state": state, "user_msg": message, "channel_override": "in_person",
        }).encode()
        replies = []
        handler._json = lambda value, status=200: replies.append((status, value))
        handler.do_POST()
        status, preview = replies[0]
        self.assertEqual(status, 200, preview)
        zone_four = preview["messages"][-1]["content"]
        self.assertIn("Kho báo cũ ở tầng 4 thư viện ít người lên", zone_four)
        self.assertIn("Cô Diệp quản lý thư viện", zone_four)


if __name__ == "__main__":
    unittest.main()
