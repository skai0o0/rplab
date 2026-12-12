"""Offline Bến Nghé comparison of V2 and simulation routing and Writer inputs.

Run python -B -m gate_eval.eval_reactions. Uses a stub Decision provider.
Does not sample generated dialogue or require credentials, network or a DB.
"""
import json
from pathlib import Path
from unittest.mock import patch

from webui.tests.test_group_turn_commit import server


def run(pack, speaker, goal, simulation, *, question="có nhớ mã đó không?"):
    state = server.rpformat.bootstrap_session(pack)
    state["simulation_enabled"] = simulation
    for cid, entity in state["entities"].items():
        entity["location_id"] = "tram_xe_buyt" if cid in ("user", "vy", "khanh") else "san_truong"
    state["active_channel"] = {"channel_type": "in_person", "participants": ["user", "vy", "khanh"]}
    if simulation:
        other = "khanh" if speaker == "vy" else "vy"
        state["entities"][speaker]["reaction_goal"] = goal
        state["entities"][other]["reaction_goal"] = "verify" if goal == "protect" else "protect"
    state = server.rpformat.sync_legacy_state(pack, state)
    secret = "Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”."
    history = [{"turn_id": 1, "speaker": "user", "content": secret, "witnesses": ["user", "vy"],
                "events": [{"actor_id": "user", "kind": "whisper", "target_id": "vy", "text": secret,
                            "witnesses": ["user", "vy"], "observers": ["khanh"]}]},
               {"turn_id": 2, "speaker": "user", "content": "@" + speaker + " " + question}]
    payloads = []

    class Director:
        def ask(self, context, questions):
            payloads.append((context, questions))
            return {"answers": {"speaker": {"choice": speaker, "confidence": 1.0}},
                    "cost": 0, "secs": 0, "model": "offline"}

    with patch.object(server.group, "DecisionProvider", return_value=Director()), \
         patch.object(server.group, "_has_extract_auth", return_value=False):
        decision, state, _ = server.turn_pipeline.route_turn(
            "offline", "offline", "", pack, state, history, source="user",
            channel_override="in_person", mode="single", new_user_turn=True)
    if simulation:
        viewers = server.simulation.audience(pack, state, decision)
        state, history = server.simulation.context(pack, state, history, decision, recall=True)
        pack = server.simulation.scoped_pack(pack, viewers)
    action = decision.get("reaction_action")
    messages = []
    if action != "silent":
        messages, *_ = server.turn_pipeline.compile_turn(pack, state, history, decision, [], {})
    prompt = "\n".join(message["content"] for message in messages)
    rules = server.rpformat.resolve_pronouns(pack, state, decision["speaker"],
                                            state["active_channel"]["participants"], "user")
    voice = [line for line in prompt.splitlines() if line.startswith(("- Giọng & Phương ngữ", "- Chế độ ["))]
    return {"mode": "simulation" if simulation else "V2", "goal": goal if simulation else None,
            "speaker": decision["speaker"], "action": action, "decision_calls": len(payloads),
            "marker_in_decision": "HOA-17" in json.dumps(payloads), "marker_in_writer": "HOA-17" in prompt,
            "voice_profile": voice,
            "pronoun_rules_in_prompt": bool(messages) and all(line in prompt for line in rules["lines"]),
            "pronouns": next(([p["self"], p["call"]] for p in rules["pairs"] if p["target_id"] == "user"), None),
            "writer_messages": len(messages)}


def evaluate():
    sample = Path(__file__).resolve().parents[1] / "samples" / "dai_hoc_ben_nghe_world.json"
    pack, _ = server.rpformat.load_world(json.loads(sample.read_text(encoding="utf-8")),
                                         search_dirs=[str(sample.parent / "chars")])
    rows = []
    for cid in ("vy", "khanh"):
        baseline = run(pack, cid, None, False)
        if baseline["speaker"] != cid or not baseline["voice_profile"] or not baseline["pronoun_rules_in_prompt"]:
            raise AssertionError(baseline)
        rows.append(baseline)
        for goal, expected in (("protect", "reply"), ("verify", "ask"), ("observe", "silent")):
            row = run(pack, cid, goal, True)
            rows.append(row)
            if (row["speaker"] != cid or row["action"] != expected or row["decision_calls"] != 1
                    or row["marker_in_decision"] or (cid == "khanh" and row["marker_in_writer"])
                    or row["pronouns"] != baseline["pronouns"] or not row["pronouns"]
                    or (expected == "silent" and row["writer_messages"])
                    or (expected != "silent" and (row["voice_profile"] != baseline["voice_profile"]
                                                  or not row["pronoun_rules_in_prompt"]))):
                raise AssertionError((baseline, row))
    return rows


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
