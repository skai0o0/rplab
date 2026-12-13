"""Golden scenes, offline: deterministic engine + canned NPC replies, invariants from samples/golden_scenes.json."""

from __future__ import annotations

import unittest

from rplab.pipeline import golden
from rplab.pipeline.v3_pipeline import commit_v3_npc_reply, route_v3_turn


def run_scene_offline(pack: dict, scene: dict) -> dict:
    state = golden.initial_state(pack, scene, three_request_mode=False)
    history: list[dict] = []
    out = {"id": scene["id"], "lines": []}
    for line in scene.get("lines") or []:
        before = golden.snapshot(state)
        tid = (history[-1]["turn_id"] + 1) if history else 1
        history.append({"turn_id": tid, "speaker": "user", "content": line["text"]})
        dec, state, _ = route_v3_turn(
            "", "", None, pack, state, history, new_user_turn=True, options={"use_logic_llm": False},
        )
        fails = golden.check_line(pack, line.get("expect") or {}, state_before=before, state_after=state,
                                  history=history, decision=dec)
        speaker = dec.get("speaker")
        if speaker and dec.get("reaction_action") != "silent":
            name = ((pack.get("characters") or {}).get(speaker) or {}).get("meta", {}).get("name", speaker)
            turn, state = commit_v3_npc_reply(pack, state, history, dec, f"*{name} gật đầu.*")
            history.append(turn)
        out["lines"].append({"text": line["text"], "failures": fails, "known_gap": line.get("known_gap")})
    return out


class GoldenScenesOfflineTests(unittest.TestCase):
    def test_golden_scenes(self):
        pack, scenes = golden.load_golden()
        for scene in scenes:
            with self.subTest(scene=scene["id"]):
                result = run_scene_offline(pack, scene)
                fails = [f"#{i + 1}: {f}" for i, ln in enumerate(result["lines"])
                         if not ln["known_gap"] for f in ln["failures"]]
                self.assertEqual(fails, [], scene["title"])
                for i, ln in enumerate(result["lines"]):
                    if ln["known_gap"]:
                        # Remove `known_gap` from the scene file once this line passes.
                        self.assertTrue(ln["failures"], f"#{i + 1} đã đúng, hãy bỏ known_gap: {ln['known_gap']}")


if __name__ == "__main__":
    unittest.main()
