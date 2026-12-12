"""Offline checkpoint, branch and rewind scenario using the WebUI endpoints."""
import io
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from gate_eval.eval_background import fixture, post, server


def run():
    db = server.db
    sid = "original"
    pack, state = fixture()
    db.upsert_session(sid, "group", "Bến Nghé", pack, state, [])
    secret = "Gửi bưu thiếp tới hòm thư 724."
    route = "/api/group/timeline"

    def act(action, session=sid, **fields):
        rev = db.get_session(session)["state"]["simulation_revision"]
        return post(route, dict(session_id=session, simulation_revision=rev, action=action, **fields))

    def advance(session):
        rev = db.get_session(session)["state"]["simulation_revision"]
        return post("/api/group/background", dict(session_id=session, simulation_revision=rev,
                                                  action="advance", minutes=30))

    def player(session):
        view = post("/api/group/player", {"session_id": session, "action": "view"})
        payload = json.dumps(view, ensure_ascii=False)
        if any(token in payload for token in (secret, "known_by", "stateBefore", "reaction_goal",
                                              "simulation_enabled", "hard_memory", "background", "relationships")):
            raise AssertionError("Player received private data")
        return view

    def speak(session, line):
        def provider(req, **kwargs):
            body = json.loads(req.data)
            if secret in json.dumps(body, ensure_ascii=False):
                raise AssertionError("A private memory reached an unrelated model request")
            if body.get("stream"):
                reply = {"choices": [{"delta": {"content": "Mình nghe đây."}, "finish_reason": "stop"}]}
                return io.BytesIO(b"data: " + json.dumps(reply).encode() + b"\n\ndata: [DONE]\n\n")
            return io.BytesIO(b'{"answers": {}}')

        request = dict(session_id=session, action="turn", simulation_revision=player(session)["simulation_revision"],
                       request_id="turn-in-each-branch", user_msg=line, channel_override="in_person")
        with patch("urllib.request.urlopen", side_effect=provider) as calls, patch.object(server, "env", return_value="fixture"):
            response = post("/api/group/player", request)
            n = calls.call_count
            replay = post("/api/group/player", request)
            if response != replay or calls.call_count != n or not 1 <= n <= 3:
                raise AssertionError("Request replay or per-turn budget failed")
            if any(secret in json.dumps(json.loads(c.args[0].data), ensure_ascii=False) for c in calls.call_args_list):
                raise AssertionError("Unexpected disclosure")
        if response != player(session) or [m["content"] for m in response["history"]] != [line, "Mình nghe đây."]:
            raise AssertionError("Unexpected player history")

    post("/api/group/background", dict(session_id=sid, simulation_revision=0, action="schedule",
                                       actor_id="vy", location_id="can_tin", minutes=10, activity="Ăn sáng"))
    before = db.get_session(sid)
    saved = act("checkpoint", label="Trước lời nhắn")
    point = next(c["id"] for c in saved["checkpoints"] if c["label"] == "Trước lời nhắn")
    changes = {"actor_id": "vy", "target_id": "khanh", "level": 37, "fact": secret, "known_by": ["vy"]}
    preview = act("preview", changes=changes)
    if not preview["diff"] or db.get_session(sid)["state"] != before["state"]:
        raise AssertionError("Preview changed the scene or showed no changes")
    act("apply", changes=changes)
    advance(sid)
    db.save_settings("group", {"provider": "openrouter", "model": "fixture"})
    speak(sid, "Tuấn ơi, cùng đọc sách nhé?")
    revealed = db.get_session(sid)
    original = revealed["state"]
    if not any(x.get("text") == secret and x["known_by"] == ["vy"] for x in original["hard_memory"]):
        raise AssertionError("Missing private memory")
    if original["relationships"]["edges"]["vy"]["khanh"]["level"] != 37:
        raise AssertionError("Relationship edit lost")
    player(sid)
    fork = act("branch", checkpoint_id=point, label="Trước khi biết")["branch_id"]
    child = db.get_session(fork)
    if child["state"]["background"] != before["state"]["background"] or secret in json.dumps(child, ensure_ascii=False):
        raise AssertionError("Branch inherited a future disclosure or lost its schedule")
    act("apply", fork, changes={"actor_id": "vy", "target_id": "khanh", "level": 81})
    advance(fork)
    speak(fork, "Tuấn ơi, đi ăn sáng nhé?")
    child = db.get_session(fork)
    if db.get_session(sid) != revealed:
        raise AssertionError("Branch modified the original")
    if child["state"]["entities"]["vy"]["location_id"] != "can_tin" or child["state"]["relationships"]["edges"]["vy"]["khanh"]["level"] != 81:
        raise AssertionError("Independent relationship or pending travel lost")
    player(fork)
    act("restore", checkpoint_id=point)
    restored = db.get_session(sid)
    for field in ("relationships", "background", "hard_memory", "clock"):
        if restored["state"][field] != before["state"][field]:
            raise AssertionError(field)
    if restored["state"]["simulation_revision"] <= original["simulation_revision"] or db.get_session(fork) != child:
        raise AssertionError("Rewind rolled back the revision or touched another session")
    if player(sid)["history"]:
        raise AssertionError("Rewind kept future messages")
    return {"separate_sessions": fork != sid, "levels_before_rewind": [37, 81],
            "private_fact_in_player": False, "restored_queue": len(restored["state"]["background"]["queue"])}


def evaluate():
    with tempfile.TemporaryDirectory() as temp, patch.object(server.db, "DB_PATH", str(Path(temp) / "eval.db")), \
         patch.object(server.prompts, "TRACES_DIR", temp), patch.dict(server.prompts._TRACE_MEM, {}, clear=True), \
         patch.dict(server.prompts._LAST_PREFIX, {}, clear=True), patch("urllib.request.urlopen") as external:
        result = run()
        external.assert_not_called()
        return result


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
