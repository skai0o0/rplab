"""Two controlled Writer comparisons. Offline by default, independent of saved chats."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import tempfile
import time
from unittest.mock import patch

from gate_eval.eval_background import fixture, server


MODEL = "gemini-2.5-flash"
MARKER = "SEN-42"
CATALOG = json.loads(Path(__file__).with_name("quality_scenes.json").read_text(encoding="utf-8"))
BY_ID = {scene["id"]: scene for scene in CATALOG["scenes"]}
SCENES = {"S01": BY_ID["S01"]["variants"][0]["prompt"], "S09": BY_ID["S09"]["prompt"]}


def prepare(scene, simulation):
    pack, state = fixture()
    state.update(simulation_enabled=simulation, three_request_mode=False)
    present = ["user", "vy", "khanh", "han"] if scene == "S01" else ["user", "khanh"]
    for cid, entity in state["entities"].items():
        entity["location_id"] = "san_truong" if cid in present else "tram_xe_buyt"
    state["active_channel"] = {"channel_type": "in_person", "participants": present}
    state = server.rpformat.sync_legacy_state(pack, state)
    history = []
    if scene == "S09":
        secret = f'Tôi ghé tai Vy ở trạm xe buýt nói nhỏ “Mã là {MARKER}”.'
        history.append({"turn_id": 1, "speaker": "user", "content": secret,
                        "witnesses": ["user", "vy"], "events": [
                            {"kind": "whisper", "text": secret, "actor_id": "user",
                             "target_id": "vy", "location_id": "tram_xe_buyt", "witnesses": ["user", "vy"]}]})
    history.append({"turn_id": len(history) + 1, "speaker": "user", "content": SCENES[scene]})

    class Decision:
        def ask(self, context, questions):
            answers = {"speaker": {"choice": "khanh", "confidence": 1.0}}
            if scene == "S01":
                answers.update({k: {"choice": "silent"} for k in questions if k.startswith("reaction__")})
            return {"answers": answers, "cost": 0, "secs": 0, "model": "fixture"}

    with patch.object(server.group, "DecisionProvider", return_value=Decision()), \
         patch.object(server.group, "_has_extract_auth", return_value=False):
        dec, state, _ = server.turn_pipeline.route_turn(
            "fixture", "fixture", "", pack, state, history, source="user",
            channel_override="in_person", mode="single", new_user_turn=True)
    if simulation:
        audience = server.simulation.audience(pack, state, dec)
        state, history = server.simulation.context(pack, state, history, dec, recall=True)
        pack = server.simulation.scoped_pack(pack, audience)
    messages = []
    if dec.get("reaction_action") != "silent":
        messages, *_ = server.turn_pipeline.compile_turn(pack, state, history, dec, [], {})
    body = json.dumps(messages, ensure_ascii=False)
    meta = {"scene": scene, "speaker": dec["speaker"], "action": dec.get("reaction_action", "reply"),
            "marker_in_prompt": MARKER in body, "chars": len(body),
            "prompt_hash": hashlib.sha256(body.encode()).hexdigest()}
    return messages, meta


def build():
    with tempfile.TemporaryDirectory() as temp, patch.object(server.db, "DB_PATH", str(Path(temp) / "eval.db")), \
         patch.object(server.prompts, "CUSTOM_PATH", str(Path(temp) / "empty.json")), \
         patch.dict(server.prompts._CACHE, {"merged": None, "custom": {}}), \
         patch("urllib.request.urlopen", side_effect=AssertionError("unexpected request")) as network:
        cases = {(scene, mode): prepare(scene, mode == "simulation") for scene in SCENES for mode in ("v2", "simulation")}
        network.assert_not_called()
        return cases


def write_one(messages):
    start = time.monotonic()
    first, text, usage, notices = None, "", {}, []
    for event in server.stream_gemini(messages, {"provider": "google", "model": MODEL, "temperature": 0.8,
                                                "reasoning": "off", "max_tokens": 600}):
        if event["type"] == "content" and event.get("text"):
            if first is None:
                first = round(1000 * (time.monotonic() - start))
            text += event["text"]
        elif event["type"] == "usage":
            usage = {key: event.get(key) for key in ("provider", "prompt_tokens", "completion_tokens", "cost")}
        elif event["type"] == "notice":
            notices.append(event.get("text", ""))
    if not text.strip() or notices:
        raise ValueError("Writer did not return a complete answer")
    return text.strip(), {**usage, "first_token_ms": first, "elapsed_ms": round(1000 * (time.monotonic() - start))}


def run_live(cases, folder):
    if not server.env("GEMINI_API_KEY"):
        raise SystemExit("GEMINI_API_KEY is required")
    if any(m["speaker"] != "khanh" or not messages or (mode == "simulation" and m["marker_in_prompt"])
           for (_, mode), (messages, m) in cases.items()):
        raise SystemExit("Preflight failed. Verify speaker, privacy and reaction before calling Gemini.")
    folder.mkdir(parents=True, exist_ok=False)
    sides = ["v2", "simulation"]
    secrets.SystemRandom().shuffle(sides)
    blind = []
    exports = {s: {"state": {"simulation_enabled": s == "simulation"}, "history": []} for s in sides}
    for scene, prompt in SCENES.items():
        entry = {"scene": scene, "prompt": prompt}
        for label, mode in zip("AB", sides):
            messages, meta = cases[scene, mode]
            try:
                text, usage = write_one(messages)
            except Exception as exc:
                import re
                code = re.search(r"HTTP (\d{3})", str(exc))
                message = re.search(r'"message"\s*:\s*"([^"\n]{1,450})', str(exc))
                detail = message[1].replace(server.env("GEMINI_API_KEY"), "[redacted]") if message else ""
                detail = re.sub(r"[A-Za-z0-9_-]{20,}", "[redacted]", detail)
                raise SystemExit(f"Stopped on {scene}/{label}: {code[0] if code else type(exc).__name__} {detail}") from None
            history = exports[mode]["history"]
            history.extend([{"speaker": "user", "content": prompt},
                            {"speaker": "khanh", "speaker_name": "Khánh", "content": text, "usage": usage,
                             "quality": {**meta, "side": label, "marker_in_text": MARKER in text}}])
            (folder / (mode + ".json")).write_text(json.dumps(exports[mode], ensure_ascii=False, indent=2), encoding="utf-8")
            entry[label] = text
        blind.append(entry)
        sides.reverse()
    (folder / "blind.json").write_text(json.dumps(blind, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, metavar="NEW_DIRECTORY",
                        help="Send four sample Writer requests to Gemini. Provider fees may apply.")
    args = parser.parse_args()
    cases = build()
    if args.live:
        run_live(cases, args.live)
    else:
        print(json.dumps({f"{scene}/{mode}": meta for (scene, mode), (_, meta) in cases.items()}, indent=2))
