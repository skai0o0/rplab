"""Replay a Bến Nghé session offline and reconcile HTTP attempts with the UI meter.

Run python -B -m gate_eval.eval_request_budget. Usage and replies are fixtures.
"""
import io
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from webui.tests.test_group_turn_commit import server


FIRST = "Vy ơi, chào bạn."
SECOND = "Khánh ơi, bạn khỏe không?"
PAIR = FIRST + " " + SECOND
USAGE = {"prompt_tokens": 20, "completion_tokens": 5, "cost": 0.001}


def send(request, fault=None, *, decision_answers=None, writer_text="Ừ, mình nghe đây."):
    calls = []

    def respond(req, **kwargs):
        body = json.loads(req.data)
        role = "decision" if "questions" in body else "writer" if body.get("stream") else "logic"
        calls.append(role)
        if role == fault:
            raise OSError("fixture unavailable")
        if role == "writer":
            text = {"refusal": "Xin lỗi, tôi không thể tiếp tục yêu cầu này.",
                    "invalid_output": ""}.get(fault, writer_text)
            result = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}], "usage": USAGE}
            return io.BytesIO(b"data: " + json.dumps(result).encode() + b"\n\ndata: [DONE]\n\n")
        if role == "decision":
            result = {"answers": decision_answers or {}, "usage": USAGE}
        else:
            proposal = {"events": [{"text": FIRST, "kind": "speech", "target_id": "vy"},
                                   {"text": SECOND, "kind": "speech", "target_id": "khanh"}]}
            result = {"choices": [{"message": {"content": json.dumps(proposal)}}], "usage": USAGE}
        return io.BytesIO(json.dumps(result).encode())

    handler = object.__new__(server.Handler)
    handler.wfile = io.BytesIO()
    handler.send_response = handler.send_header = handler.end_headers = lambda *args: None
    with patch("urllib.request.urlopen", side_effect=respond):
        handler._group_turn(request)
    events = [json.loads(line[6:]) for line in handler.wfile.getvalue().splitlines() if line.startswith(b"data: ")]
    outcomes = [e for e in events if e["type"] in ("commit", "error")]
    if len(outcomes) != 1:
        raise AssertionError([e["type"] for e in events])
    return calls, outcomes[0]


def run():
    sample = Path(__file__).resolve().parents[1] / "samples" / "dai_hoc_ben_nghe_world.json"
    pack, _ = server.rpformat.load_world(json.loads(sample.read_text(encoding="utf-8")),
                                         search_dirs=[str(sample.parent / "chars")])
    state = server.rpformat.bootstrap_session(pack)
    state.update(simulation_enabled=True, simulation_revision=0, three_request_mode=True)
    for cid, entity in state["entities"].items():
        entity["location_id"] = "tram_xe_buyt" if cid in ("user", "vy", "khanh") else "san_truong"
    state["active_channel"] = {"channel_type": "in_person", "participants": ["user", "vy", "khanh"]}
    sid = "budget-eval"
    server.db.upsert_session(sid, "group", "Bến Nghé", pack, state, [])
    rows = []
    for case, text, fault in (("two-addresses", PAIR, None), ("continue", "", None),
                              ("one-address", FIRST, None), ("logic-offline", PAIR, "logic"),
                              ("decision-offline", PAIR, "decision"), ("writer-offline", PAIR, "writer"),
                              ("empty", PAIR, "invalid_output"), ("refusal", PAIR, "refusal")):
        before = server.db.get_session(sid)
        req = {"session_id": sid, "request_id": case, "pack": pack, "state": before["state"],
               "options": {"gate": True, "translate_enabled": True, "fallback_enabled": True,
                           "fallback_model": "other", "provider": "openrouter", "model": "fixture"},
               "user_msg": text}
        calls, outcome = send(req, fault)
        error = {"writer": "technical", "invalid_output": "invalid_output", "refusal": "refusal"}.get(fault)
        if outcome.get("error_kind") != error or (outcome["type"] == "error") != bool(error):
            raise AssertionError((case, outcome.get("error_kind"), outcome.get("text")))
        report = outcome.get("turn", outcome)["request_budget"]
        expected = (["logic"] if text == PAIR else []) + ["decision", "writer"]
        if calls != expected or report["requests"] != len(calls) or any(
                report["roles"][r] != calls.count(r) for r in ("logic", "decision", "writer")):
            raise AssertionError((case, calls, report))
        if error:
            if server.db.get_session(sid) != before:
                raise AssertionError("Failed turn altered the session")
        else:
            replay_calls, replay = send(req)
            if replay_calls or replay != outcome:
                raise AssertionError("Duplicate submission performed work or changed its commit")
            if case == "two-addresses" and outcome["state"]["owed"] != ["khanh"]:
                raise AssertionError("Missing deferred response")
            if case == "continue" and outcome["turn"]["speaker"] != "khanh":
                raise AssertionError("Continue skipped the owed speaker")
        rows.append({"case": case, "calls": calls, "error": error, "meter": report})
    return {"cases": rows, "committed": sum(not row["error"] for row in rows),
            "peak": max(len(row["calls"]) for row in rows), "http_attempts": sum(len(row["calls"]) for row in rows)}


def evaluate():
    with tempfile.TemporaryDirectory() as temp, patch.object(server.db, "DB_PATH", str(Path(temp) / "eval.db")), \
         patch.object(server, "env", return_value="fixture"), patch.object(server, "_log_turn_error"), \
         patch.object(server.prompts, "save_trace", return_value={}):
        return run()


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
