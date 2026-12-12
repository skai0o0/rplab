"""Compare one skip with a sequence of restarts on the same Bến Nghé schedule."""
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from webui.tests.test_group_turn_commit import server


def post(path, body, expected=200):
    handler = object.__new__(server.Handler)
    handler.path = path
    handler._body = lambda: json.dumps(body).encode()
    result = {}
    handler._json = lambda payload, code=200: result.update(code=code, payload=payload)
    handler.do_POST()
    if result.get("code") != expected:
        raise AssertionError((path, result.get("code"), (result.get("payload") or {}).get("error")))
    return result["payload"]


def fixture():
    sample = Path(__file__).resolve().parents[1] / "samples" / "dai_hoc_ben_nghe_world.json"
    pack, _ = server.rpformat.load_world(json.loads(sample.read_text(encoding="utf-8")),
                                         search_dirs=[str(sample.parent / "chars")])
    state = server.rpformat.bootstrap_session(pack)
    state.update(simulation_enabled=True, simulation_revision=0, three_request_mode=True)
    state["clock"].update(hour=8, minute=0)
    for cid, entity in state["entities"].items():
        entity["location_id"] = "san_truong" if cid in ("vy", "khanh") else "thu_vien"
    state["active_channel"] = {"channel_type": "in_person", "participants": ["user", "tuan"]}
    return pack, state


def run():
    path = "/api/group/background"
    db = server.db
    pack, state = fixture()
    db.upsert_session("skip", "group", "Tua giờ", pack, state, [])
    secret = "Đổi điểm tập trung sang cổng phía tây."
    for actor, minutes, share in [("khanh", 15, ""), ("vy", 60, secret)]:
        state = post(path, {"session_id": "skip", "simulation_revision": state["simulation_revision"],
                            "action": "schedule", "actor_id": actor, "location_id": "tram_xe_buyt",
                            "activity": "Chờ xe", "minutes": minutes, "share": share})["state"]
    origin = db.get_session("skip")["state"]
    db.upsert_session("steps", "group", "Từng mốc", pack, {**origin, "simulation_revision": 0}, [])
    endpoints = []
    for sid, intervals in [("skip", [180]), ("steps", [15, 1, 1, 43, 1, 1, 58, 60])]:
        for minutes in intervals:
            before = db.get_session(sid)["state"]
            payload = {"session_id": sid, "simulation_revision": before["simulation_revision"],
                       "action": "advance", "minutes": minutes}
            after = post(path, payload)["state"]
            post(path, payload, 409)
            saved = db.get_session(sid)
            if saved["history"] or saved["state"] != after:
                raise AssertionError("A duplicate advance changed the session")
        endpoints.append({k: v for k, v in after.items() if k != "simulation_revision"})
        if sid == "skip" and db.get_session("steps")["state"] != {**origin, "simulation_revision": 0}:
            raise AssertionError("Time advanced in a different session")
    if endpoints[0] != endpoints[1]:
        raise AssertionError([k for k in endpoints[0] if endpoints[0][k] != endpoints[1].get(k)])
    clock, bg = after["clock"], after["background"]
    if (clock["hour"], clock["minute"]) != (11, 0):
        raise AssertionError(clock)
    for cid in ("vy", "khanh"):
        entity = after["entities"][cid]
        if entity.get("transit") or entity["location_id"] != "tram_xe_buyt":
            raise AssertionError(cid)
    shared = [event for event in bg["log"] if secret in event.get("text", "")]
    if len(shared) != 1 or set(shared[0]["witnesses"]) != {"vy", "khanh"}:
        raise AssertionError("Missing, repeated or incorrectly witnessed message")
    return {"start": "08:00", "end": "11:00", "steps": len(intervals), "events": len(bg["log"]),
            "same_state": True, "witnesses": sorted(shared[0]["witnesses"]), "duplicates_rejected": len(intervals) + 1}


def evaluate():
    with tempfile.TemporaryDirectory() as temp, patch.object(server.db, "DB_PATH", str(Path(temp) / "eval.db")), \
         patch("urllib.request.urlopen") as external:
        result = run()
        external.assert_not_called()
        return result


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
