"""Offline release checks. Fixtures exercise routing and persistence, not model quality."""
import hashlib
import json
import math
from pathlib import Path
import tempfile
from unittest.mock import patch

from gate_eval import eval_background, eval_reactions, eval_request_budget, eval_timeline
from gate_eval.eval_background import fixture, server


def group_question():
    """Require a visible answer on Send or the first Continue of a stalled older save."""
    scene = Path(__file__).with_name("quality_scenes.json")
    question = json.loads(scene.read_text(encoding="utf-8"))["scenes"][0]["prompt"]
    response = "Khoan, bà nghe chuyện đó ở đâu vậy?"
    present = ["user", "vy", "khanh", "han"]
    names = {"vy": "Ánh", "khanh": "Ngân", "han": "Bình", "tuan": "Hiền"}
    suggestions = {"speaker": {"choice": "khanh", "confidence": 1},
                   **{"reaction__" + cid: {"choice": "silent"} for cid in names}}
    total = 0
    for budget in (False, True):
        for goal in ("auto", "observe"):
            for resume in (False, True):
                sid = f"public-{budget}-{goal}-{resume}"
                pack, state = fixture()
                for member in pack["cast"]:
                    cid = member["char_id"]
                    member["name"] = names[cid]
                    pack["characters"][cid]["meta"].update(name=names[cid], aliases=[names[cid]])
                    state["entities"][cid]["reaction_goal"] = goal
                for cid, entity in state["entities"].items():
                    entity["location_id"] = "san_truong" if cid in present else "thu_vien"
                state["active_channel"] = {"channel_type": "in_person", "participants": present}
                state["three_request_mode"] = budget
                history = []
                if resume:
                    history.append({"turn_id": 1, "speaker": "user", "content": question, "witnesses": present,
                                    "events": [{"kind": "speech", "actor_id": "user", "text": question,
                                                "location_id": "san_truong", "witnesses": present}]})
                    for i, cid in enumerate(["vy", "khanh", "khanh", "khanh"], 2):
                        history.append({"turn_id": i, "speaker": cid, "content": "", "reaction_action": "silent",
                                        "events": [], "witnesses": []})
                server.db.upsert_session(sid, "group", "K25", pack, state, history)
                request = {"session_id": sid, "request_id": "first", "pack": pack, "state": state,
                           "user_msg": "" if resume else question, "options": {"provider": "openrouter", "model": "fixture"}}
                calls, result = eval_request_budget.send(request, decision_answers=suggestions, writer_text=response)
                turn = result.get("turn", {})
                if (calls.count("writer") != 1 or turn.get("speaker") not in present[1:]
                        or turn.get("content") != response or turn.get("reaction_action") == "silent"):
                    raise AssertionError((sid, calls, turn.get("speaker"), turn.get("reaction_action"), result.get("error_kind")))
                saved = server.db.get_session(sid)
                view = eval_background.post("/api/group/player", {"session_id": sid, "action": "view"})
                if ([m["content"] for m in view["history"]] != [question, response]
                        or len(saved["history"]) != (6 if resume else 2)):
                    raise AssertionError((sid, "missing answer or duplicate user input"))
                retry, replay = eval_request_budget.send(request)
                if retry or replay != result or server.db.get_session(sid) != saved:
                    raise AssertionError((sid, "retry changed the turn"))
                total += 1
    return {"cases": total, "visible_answers": total, "duplicate_replies": 0}


QUESTIONS = (
    "có nghe rõ điều mình vừa nói không?",
    "có thể giữ kín chuyện lúc nãy được không?",
    "đã biết mã từ ai vậy?",
    "nếu bạn không nghe thì cứ nói thật nhé.",
    "đoán xem mình đang cầm gì nào?",
    "lúc ở trạm xe buýt có ai nhìn thấy không?",
    "đợi mình một chút được không?",
    "bạn muốn nói gì với mình à?",
    "có chuyện gì làm bạn bận tâm vậy?",
    "mình đi chung chuyến xe được chứ?",
    "có cần mình nhắc lại không?",
    "nếu bạn chưa muốn kể thì thôi nhé.",
    "mình xin lỗi vì đã đến muộn.",
    "đừng kể chuyện này trước mặt cả nhóm nhé.",
    "có nhớ tín hiệu mình vừa ra không?",
)


def compare():
    """Two addressees per question, varying reaction goals across three passes."""
    pack, _ = fixture()
    total = baseline_markers = private_writes = 0
    for speaker in ("vy", "khanh"):
        for question in QUESTIONS:
            for goal in ("protect", "verify", "observe"):
                baseline = eval_reactions.run(pack, speaker, None, False, question=question)
                current = eval_reactions.run(pack, speaker, goal, True, question=question)
                total += 1
                if speaker == "khanh":
                    baseline_markers += int(baseline["marker_in_writer"])
                    private_writes += int(current["marker_in_writer"])
                if (current["marker_in_decision"] or current["speaker"] != speaker
                        or baseline["speaker"] != speaker or not baseline["pronouns"]
                        or current["pronouns"] != baseline["pronouns"]
                        or (current["action"] == "silent") != (current["writer_messages"] == 0)
                        or current["writer_messages"] and (not current["pronoun_rules_in_prompt"]
                                                           or current["voice_profile"] != baseline["voice_profile"])):
                    raise AssertionError((speaker, goal, question))
    if private_writes:
        raise AssertionError("Private marker in unrelated simulation Writer prompts")
    return {"pairs": total, "questions": len(QUESTIONS), "goals_per_address": 3,
            "V2_unrelated_writer_markers": baseline_markers, "simulation_unrelated_writer_markers": private_writes}


def endurance():
    pack, state = fixture()
    sid = "long-session"
    for cid, entity in state["entities"].items():
        entity["location_id"] = "san_truong" if cid in ("user", "vy", "khanh") else "thu_vien"
    state["active_channel"] = {"channel_type": "in_person", "participants": ["user", "vy", "khanh"]}
    server.db.upsert_session(sid, "group", "Bến Nghé", pack, state, [])
    meters = []
    for i in range(100):
        state = server.db.get_session(sid)["state"]
        text = eval_request_budget.PAIR if i % 5 == 0 else "" if i % 5 == 1 else eval_request_budget.FIRST
        req = {"session_id": sid, "request_id": f"test-{i}", "pack": pack, "state": state,
               "options": {"provider": "openrouter", "model": "fixture"}, "user_msg": text}
        calls, outcome = eval_request_budget.send(req)
        if outcome.get("type") != "commit":
            raise AssertionError((i, outcome.get("error_kind")))
        report = outcome["turn"]["request_budget"]
        if (len(calls) != report["requests"] or len(calls) > 3 or len(set(calls)) != len(calls)
                or outcome["state"]["simulation_revision"] != i + 1):
            raise AssertionError((i, calls, report))
        retry_calls, replay = eval_request_budget.send(req)
        if retry_calls or replay != outcome:
            raise AssertionError(("duplicate", i))
        meters.append(report)
    saved = server.db.get_session(sid)
    ids = [msg["turn_id"] for msg in saved["history"]]
    if ids != list(range(1, 181)) or saved["state"]["simulation_revision"] != 100:
        raise AssertionError("Missing or duplicate turns after reload")

    def latency(field):
        values = sorted(row[field] for row in meters if row[field] is not None)
        return {f"p{p}": round(values[math.ceil(len(values) * p / 100) - 1], 2) for p in (50, 95)} if values else None

    return {"commits": len(meters), "messages": len(ids), "retries_without_calls": len(meters),
            "peak_requests": max(m["requests"] for m in meters), "mock_http_attempts": sum(m["requests"] for m in meters),
            "mock_first_token_ms": latency("first_token_ms"), "mock_elapsed_ms": latency("elapsed_ms"),
            "mock_total_tokens": sum(m["total_tokens"] or 0 for m in meters),
            "mock_cost": round(sum(m["cost"] or 0 for m in meters), 6)}


def evaluate():
    root = Path(__file__).resolve().parents[1]
    paths = ["webui/prompts_default.json", "webui/group.py", "webui/turn_pipeline.py", "iso_engine/turn_logic.py"]
    hashes = {path: hashlib.sha256((root / path).read_bytes().replace(b"\r\n", b"\n")).hexdigest() for path in paths}
    with tempfile.TemporaryDirectory() as temp, patch.object(server.db, "DB_PATH", str(Path(temp) / "eval.db")), \
         patch.object(server.prompts, "CUSTOM_PATH", str(Path(temp) / "no_overrides.json")), \
         patch.dict(server.prompts._CACHE, {"merged": None, "cust_mtime": None, "custom": {}}), \
         patch.object(server.prompts, "TRACES_DIR", temp), patch.object(server.prompts, "save_trace", return_value={}), \
         patch.object(server, "env", return_value="fixture"), patch.object(server, "_log_turn_error"), \
         patch("urllib.request.urlopen", side_effect=AssertionError("Unexpected network call")) as external:
        budget = eval_request_budget.evaluate()
        result = {"provider": "offline HTTP fixture", "model": "fixture", "format": "world-v2",
                  "prompt_sources": hashes, "reaction_cases": len(eval_reactions.evaluate()),
                  "fault_suite": {"cases": len(budget["cases"]), "commits": budget["committed"], "peak": budget["peak"]},
                  "background": eval_background.evaluate(), "timeline": eval_timeline.evaluate(),
                  "group_question": group_question(),
                  "prompt_comparison": compare(), "long_session": endurance(), "live_quality": "not evaluated"}
        external.assert_not_called()
        return result


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
