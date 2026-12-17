"""Play the golden scenes against the real models through the server's own turn handler.

Usage (spends real API money; the key comes from .env like the server):

    py -3 -m rplab.pipeline.scene_runner --label baseline
    py -3 -m rplab.pipeline.scene_runner --label rounds1 --set decision_max_rounds=1 --scenes G1,G4

Each run writes ``data/baselines/<label>.json``: every NPC turn with its text, speaker, cost per
role, latency and decision rounds, plus the golden-check failures, then prints a summary. The
group settings saved in the WebUI are used, so the run matches how the game is actually played.
"""

from __future__ import annotations

import argparse
import copy
import json
import time
import uuid
from typing import Any

from rplab.pipeline import decision_rounds, golden, request_budget as rb
from rplab.storage import db

OUT_DIR = golden.ROOT / "data" / "baselines"
USER_META = ("user_witnesses", "user_events", "user_channel_type", "user_channel_types", "user_delivery_state")
COST_ROLES = ("logic", "decision", "writer", "embed")
# The per-turn request limit: Logic, Decision (its rounds) and Writer once each, no retries or fallbacks.
BUDGET_OFF = {"fallback_enabled": False, "or_fallbacks": False}


def _handler():
    from web import server

    return object.__new__(server.Handler)


def _parse_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _call(handler, req: dict, *, budget: bool) -> dict:
    events: list[dict] = []
    t0 = time.time()
    if budget:
        rounds = decision_rounds.Planner(req.get("options") or {}).max_rounds
        with rb.turn(decision_rounds=rounds) as b:
            handler._group_turn(req, emit_callback=events.append)
        report = b.report()
    else:
        handler._group_turn(req, emit_callback=events.append)
        report = None
    out: dict = {"secs": round(time.time() - t0, 2), "request_budget": report}
    for ev in events:
        kind = ev.get("type")
        if kind == "error":
            out["error"] = ev.get("text")
        elif kind == "director":
            out["director"] = ev
        elif kind == "commit":
            out["commit"] = ev
        elif kind == "usage":
            out["usage"] = ev
    return out


def _record(res: dict, depth: int) -> dict:
    turn = (res.get("commit") or {}).get("turn") or {}
    usage = res.get("usage") or {}
    vm = (res.get("director") or {}).get("v3_meta") or {}
    return {
        "depth": depth,
        "speaker": turn.get("speaker"),
        "action": turn.get("reaction_action") or (res.get("director") or {}).get("reaction_action"),
        "content": turn.get("content") or "",
        "secs": res.get("secs"),
        "cost": usage.get("cost"),
        "cost_breakdown": usage.get("cost_breakdown") or {},
        "request_budget": res.get("request_budget"),
        "decision_rounds": vm.get("decision_rounds"),
        "stage1_source": vm.get("stage1_source"),
        "logic_error": vm.get("logic_error"),
        "logic_retry": vm.get("logic_retry"),
        "next_questions": vm.get("next_questions") or [],
        "entity_moves": vm.get("entity_moves") or [],
        "user_location": ((((res.get("commit") or {}).get("state") or {}).get("entities") or {}).get("user") or {}).get("location_id"),
        "error": res.get("error"),
    }


def run_scene(handler, pack: dict, scene: dict, options: dict, *, budget: bool) -> dict:
    state = golden.initial_state(pack, scene)
    options = {**options, **BUDGET_OFF} if budget else options
    history: list[dict] = []
    chain_max = int(options.get("chain_max", 2) or 0)
    result = {"id": scene["id"], "title": scene.get("title"), "lines": []}
    for line in scene.get("lines") or []:
        before = golden.snapshot(state)
        entry = {"text": line["text"], "known_gap": line.get("known_gap"), "turns": [], "failures": []}
        depth, force, reason, user_msg = 0, None, None, line["text"]
        first_decision: dict | None = None
        while True:
            req = {
                "pack": pack, "state": copy.deepcopy(state), "history": copy.deepcopy(history),
                "user_msg": user_msg, "options": options, "request_id": uuid.uuid4().hex,
                "turn_source": "npc_chain" if depth else "user",
                **({"force_speaker": force, "force_reason": reason} if force else {}),
            }
            res = _call(handler, req, budget=budget)
            entry["turns"].append(_record(res, depth))
            commit = res.get("commit")
            if res.get("error") or not commit:
                entry["failures"].append(f"lượt lỗi: {res.get('error') or 'không có commit'}")
                break
            turn = commit["turn"]
            if user_msg:
                user_entry = {"speaker": "user", "content": user_msg, "turn_id": max(1, int(turn.get("turn_id") or 1) - 1)}
                user_entry["channel_type"] = turn.get("user_channel_type") or turn.get("channel_type")
                if turn.get("user_delivery_state"):
                    user_entry["delivery_state"] = turn["user_delivery_state"]
                user_entry["witnesses"] = turn.get("user_witnesses") or []
                if turn.get("user_events"):
                    user_entry["events"] = turn["user_events"]
                history.append(user_entry)
            if turn.get("content") or turn.get("reaction_action") != "silent":
                history.append({k: v for k, v in turn.items() if k not in USER_META})
            state = commit["state"]
            if depth == 0:
                first_decision = res.get("director")
            info = commit.get("info") or {}
            nxt = info.get("next_speaker")
            can_chain = depth < chain_max or (info.get("collective_all") and depth < 7)
            if not nxt or chain_max <= 0 or not can_chain:
                break
            depth, force, user_msg = depth + 1, nxt, ""
            reason = "phản ứng dây chuyền: " + (info.get("next_why") or "chen vào sau lượt trước")
        if not entry["failures"]:
            entry["failures"] = golden.check_line(
                pack, line.get("expect") or {}, state_before=before, state_after=state,
                history=history, decision=first_decision,
            )
        result["lines"].append(entry)
    return result


def summarize_run(results: list[dict]) -> dict:
    turns = [t for r in results for ln in r["lines"] for t in ln["turns"]]
    costs = {role: round(sum(float((t["cost_breakdown"] or {}).get(role) or 0.0) for t in turns), 6) for role in COST_ROLES}
    secs = [t["secs"] for t in turns if t.get("secs") is not None]
    gaps = {(r["id"], i) for r in results for i, ln in enumerate(r["lines"]) if ln.get("known_gap")}
    fails = [
        f"{r['id']}#{i + 1}: {f}" for r in results for i, ln in enumerate(r["lines"])
        if (r["id"], i) not in gaps for f in ln["failures"]
    ]
    role_ms: dict[str, list[float]] = {}
    role_tok: dict[str, list[int]] = {}
    for t in turns:
        rep = t.get("request_budget") or {}
        for role, ms in (rep.get("role_ms") or {}).items():
            role_ms.setdefault(role, []).append(ms)
        for role, u in (rep.get("role_usage") or {}).items():
            if u.get("prompt_tokens") is not None:
                role_tok.setdefault(role, []).append(u["prompt_tokens"])
    return {
        "avg_ms_by_role": {r: round(sum(v) / len(v)) for r, v in role_ms.items()},
        "avg_prompt_tokens_by_role": {r: round(sum(v) / len(v)) for r, v in role_tok.items()},
        "npc_turns": len(turns),
        "total_cost": round(sum(costs.values()), 6),
        "cost_by_role": costs,
        "cost_per_npc_turn": round(sum(costs.values()) / len(turns), 6) if turns else 0.0,
        "avg_secs": round(sum(secs) / len(secs), 2) if secs else None,
        "max_secs": max(secs) if secs else None,
        "errors": sum(1 for t in turns if t.get("error")),
        "failed_checks": fails,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--label", default=time.strftime("run-%Y%m%d-%H%M%S"))
    ap.add_argument("--scenes", default="", help="Comma-separated scene ids (default: all)")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="Override a group option")
    ap.add_argument("--no-budget", action="store_true", help="Run without the per-turn request limit (no role timings)")
    ap.add_argument("--golden", default=str(golden.DEFAULT_GOLDEN))
    args = ap.parse_args(argv)

    db.init_db()
    options = dict(db.get_settings("group") or {})
    for item in args.set:
        key, _, raw = item.partition("=")
        options[key.strip()] = _parse_value(raw.strip())
    pack, scenes = golden.load_golden(args.golden)
    wanted = {s.strip() for s in args.scenes.split(",") if s.strip()}
    scenes = [s for s in scenes if not wanted or s["id"] in wanted]

    handler = _handler()
    results = []
    for scene in scenes:
        print(f"[{scene['id']}] {scene.get('title')}", flush=True)
        results.append(run_scene(handler, pack, scene, options, budget=not args.no_budget))
    report = {
        "label": args.label,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "options": {k: v for k, v in options.items() if "key" not in k.lower()},
        "request_budget": not args.no_budget,
        "summary": summarize_run(results),
        "scenes": results,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{args.label}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"Đã lưu: {out}")
    return 0


if __name__ == "__main__":
    from rplab.providers import spend

    with spend.dev_run("scene_runner"):
        raise SystemExit(main())
