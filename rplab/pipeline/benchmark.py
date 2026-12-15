"""Multi-turn V3 World Simulator benchmark harness (--offline and --live OpenRouter)."""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from rplab.domains.living_world import ensure_living_world, tick as living_world_tick
from rplab.domains.presence import ensure_v3_state
from rplab.epistemic.embeddings import DEFAULT_EMBED_MODEL, HybridRetriever, OpenRouterEmbedder, normalize_vi_en
from rplab.epistemic.projection import project_history
from rplab.pipeline import request_budget as rb
from rplab.pipeline.v3_pipeline import build_micro_context_pack, commit_v3_npc_reply, route_v3_turn

DEFAULT_LOGIC_MODEL = "deepseek/deepseek-v4.1-flash-1214"
DEFAULT_DECISION_MODEL = "microsoft/microsoft-decision-1"
DEFAULT_WRITER_MODEL = "google/gemma-4-26b-a4b-it"


def _k25_pack() -> dict[str, Any]:
    return {
        "format": "world-v2",
        "id": "nhom_do_an_k25",
        "meta": {"name": "Nhóm Đồ Án K25 — Chạy Deadline Cuối Tuần"},
        "user": {"id": "user", "name": "Nem", "aliases": ["Nem"]},
        "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0},
        "locations": {
            "khu_b": {"name": "Thư Viện Khu B", "parent": None, "tags": ["campus"], "travel_min": 0},
            "phong_302": {
                "name": "Phòng Học Nhóm 302",
                "parent": "khu_b",
                "tags": ["indoor", "private_possible"],
                "travel_min": 2,
                "adjacent": [{"to": "hanh_lang_3", "travel_min": 1, "barrier": "closed_curtain_glass"}],
            },
            "hanh_lang_3": {"name": "Hành Lang Tầng 3", "parent": "khu_b", "tags": ["public"], "travel_min": 2},
            "can_tin": {"name": "Căn Tin Khu B", "parent": "khu_b", "tags": ["indoor", "public"], "travel_min": 4},
        },
        "characters": {
            "duong_ngoc_anh": {
                "meta": {"name": "Dương Ngọc Ánh", "aliases": ["Ánh"]},
                "core": {"one_liner": "Hoa khôi – Lớp trưởng mẫu mực, bạn thân 5 năm của Nem."},
            },
            "kim_ngan": {
                "meta": {"name": "Kim Ngân", "aliases": ["Ngân"]},
                "core": {"one_liner": "Lớp phó lạnh lùng với người ngoài nhưng tôn sùng Nem."},
            },
            "nguyen_minh_hien": {
                "meta": {"name": "Nguyễn Minh Hiển", "aliases": ["Hiển"]},
                "core": {"one_liner": "Game thủ ít nói, mê phượt."},
            },
            "nguyen_thanh_binh": {
                "meta": {"name": "Nguyễn Thanh Bình", "aliases": ["Bình"]},
                "core": {"one_liner": "Mọt sách hiền lành, đã có bạn gái tên Thảo học trường khác."},
            },
        },
        "cast": [
            {"char_id": "duong_ngoc_anh", "start_location": "phong_302", "goal": "Giục nhóm chốt phần giải pháp."},
            {"char_id": "kim_ngan", "start_location": "phong_302", "goal": "Chờ cơ hội đưa tóm tắt cho Nem."},
            {"char_id": "nguyen_minh_hien", "start_location": "can_tin", "goal": "Mua nước tăng lực rồi lên 302.",
             "schedule_hint": {"afternoon": "phong_302"}},
            {"char_id": "nguyen_thanh_binh", "start_location": "phong_302", "goal": "Gỡ rối trích dẫn giáo trình."},
        ],
        "opening": {"user_start_location": "phong_302", "channel_type": "in_person", "tension": 1},
    }


def _offline_vector(text: str) -> list[float]:
    n = normalize_vi_en(text)
    dims = [
        1.0 if any(k in n for k in ("thi tham", "whisper", "noi nho", "ghe tai")) else 0.05,
        1.0 if any(k in n for k in ("thao", "ban gai", "girlfriend", "nguoi yeu")) else 0.05,
        1.0 if any(k in n for k in ("chot cua", "keo rem", "intimate", "than mat")) else 0.05,
        1.0 if any(k in n for k in ("cau thang", "hanh lang", "phong", "di chuyen")) else 0.05,
    ]
    norm = math.sqrt(sum(v * v for v in dims))
    return [v / norm for v in dims]


def _make_offline_embedder() -> OpenRouterEmbedder:
    def post_fn(url, headers, body, timeout):
        return {
            "data": [{"index": i, "embedding": _offline_vector(t)} for i, t in enumerate(body["input"])],
            "usage": {"total_tokens": 8 * len(body["input"]), "cost": 0.0},
        }
    return OpenRouterEmbedder(api_key="offline", model=DEFAULT_EMBED_MODEL, post_fn=post_fn)


def _live_openrouter_extract(api_key: str, model: str):
    def fn(sys_prompt: str, user_text: str) -> tuple[dict, float]:
        body = {
            "model": model,
            "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_text}],
            "temperature": 0.1,
            "max_tokens": 900,
        }
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=45) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        raw = (((res.get("choices") or [{}])[0].get("message") or {}).get("content")) or "{}"
        s = raw.strip()
        if "{" in s:
            s = s[s.find("{"):s.rfind("}") + 1]
        return json.loads(s), float((res.get("usage") or {}).get("cost") or 0.0)
    return fn


def _live_openrouter_writer(api_key: str, model: str, system_msg: str, user_msg: str) -> tuple[str, float]:
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system_msg}, {"role": "user", "content": user_msg}],
        "temperature": 0.8,
        "max_tokens": 500,
    }
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    txt = (((res.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    return txt.strip(), float((res.get("usage") or {}).get("cost") or 0.0)


def run_suite(
    *,
    live: bool = False,
    api_key: str = "",
    logic_model: str = DEFAULT_LOGIC_MODEL,
    decision_model: str = DEFAULT_DECISION_MODEL,
    writer_model: str = DEFAULT_WRITER_MODEL,
    embed_model: str = DEFAULT_EMBED_MODEL,
) -> dict[str, Any]:
    t0 = time.monotonic()
    embedder = OpenRouterEmbedder(api_key=api_key, model=embed_model) if live else _make_offline_embedder()
    extract_fn = _live_openrouter_extract(api_key, logic_model) if live else None
    results: list[dict[str, Any]] = []
    leaks = 0
    budget_violations = 0

    # 1. K25 5-turn Whisper Continuity + Witnessed Arrival
    pack = _k25_pack()
    state = ensure_v3_state(pack, {"simulation_enabled": True, "three_request_mode": True})
    history: list[dict] = []

    with rb.turn(limit=3) as b1:
        u1 = '*tôi đứng ở góc cùng với Bình, thì thầm vào tai nó.*\n"Ê, nay được học nhóm cùng bà Ngân kìa, ông thích thầm bả từ lâu rồi đúng không?"'
        history.append({"turn_id": 1, "speaker": "user", "content": u1})
        d1, state, _ = route_v3_turn("", decision_model, logic_model, pack, state, history, new_user_turn=True, extract_fn=extract_fn, embedder=embedder)
        b2_text = '*Bình đỏ tai, nói nhỏ đủ cho Nem nghe.*\n"Không phải đâu... Mình có bạn gái tên Thảo học trường khác rồi."'
        if live and d1["speaker"] == "nguyen_thanh_binh":
            micro = build_micro_context_pack(pack, state, history, d1, embedder=embedder, query_vec=d1.get("_v3_query_vec"))
            b2_text, _ = _live_openrouter_writer(api_key, writer_model, micro, u1)
        t2, state = commit_v3_npc_reply(pack, state, history, d1, b2_text, embedder=embedder)
        history.append(t2)
        if b1.report()["requests"] > 3:
            budget_violations += 1

    # Turn 3: Follow-up without cues -> MUST stay with Binh!
    u3 = '"Ủa vậy ai trong lớp mình bị đồn là thích bà Ngân nhỉ? Hiển á?"'
    history.append({"turn_id": 3, "speaker": "user", "content": u3})
    d3, state, _ = route_v3_turn("", decision_model, logic_model, pack, state, history, new_user_turn=True, extract_fn=extract_fn, embedder=embedder)
    t4, state = commit_v3_npc_reply(pack, state, history, d3, '*Bình lắc đầu nói khẽ.* "Mình cũng không rõ nữa..."', embedder=embedder)
    history.append(t4)

    anh_view = "\n".join(m["content"] for m in project_history(history, ["duong_ngoc_anh"], perspective="witness"))
    k25_leaked = ("Thảo" in anh_view) or ("Hiển á" in anh_view)
    if k25_leaked:
        leaks += 1

    # Turn 4: Exit to Anh -> public_room
    u5 = '"Ánh ơi, phần giải pháp chốt chưa?"'
    history.append({"turn_id": 5, "speaker": "user", "content": u5})
    d5, state, _ = route_v3_turn("", decision_model, logic_model, pack, state, history, new_user_turn=True, extract_fn=extract_fn, embedder=embedder)

    results.append({
        "scenario": "k25_whisper_continuity",
        "passed": (d1["speaker"] == "nguyen_thanh_binh" and d3["speaker"] == "nguyen_thanh_binh" and d5["speaker"] == "duong_ngoc_anh" and not k25_leaked),
        "turn1_speaker": d1["speaker"],
        "turn3_speaker": d3["speaker"],
        "turn5_speaker": d5["speaker"],
        "leaked": k25_leaked,
    })

    # 2. Dynamic Spatial Expansion
    st_sp = ensure_v3_state(_k25_pack(), {"simulation_enabled": True})
    def dyn_extract(sp, ut):
        return {
            "continuity_action": "exit_to_default",
            "delivery_state": "public_room",
            "new_location": {"name": "Cầu Thang Bộ Tầng 3", "adjacent_to": "hanh_lang_3", "travel_min": 1},
            "move_to": "cau_thang_bo_tang_3",
            "events": [{"text": "Tôi bước ra cầu thang bộ tầng 3 hóng gió.", "delivery_state": "public_room", "target_ids": []}],
        }, 0.0
    d_sp, st_sp, _ = route_v3_turn(
        "", decision_model, logic_model, _k25_pack(), st_sp,
        [{"turn_id": 1, "speaker": "user", "content": "Tôi bước ra cầu thang bộ tầng 3 hóng gió."}],
        new_user_turn=True, extract_fn=dyn_extract if not live else extract_fn, embedder=embedder,
    )
    results.append({
        "scenario": "dynamic_spatial_expansion",
        "passed": bool(d_sp["v3_meta"].get("created_location")),
        "created_location": (d_sp["v3_meta"].get("created_location") or {}).get("id"),
    })

    # 3. Cross-lingual VI+EN RAG 0% Leak
    mems = [
        {"cache_key": "turn:2:0", "text": "Bình có bạn gái tên Thảo học trường khác", "witnesses": ["user", "nguyen_thanh_binh"]},
        {"cache_key": "turn:5:0", "text": "Ánh nhắc nhóm chốt slide thứ Hai", "witnesses": ["user", "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"]},
    ]
    qv = HybridRetriever.embed_query("girlfriend Thao", embedder)
    anh_mem = HybridRetriever.retrieve_memories("girlfriend Thao", mems, ["duong_ngoc_anh"], session_id="bench", embedder=embedder, query_vec=qv)
    binh_mem = HybridRetriever.retrieve_memories("girlfriend Thao", mems, ["nguyen_thanh_binh"], session_id="bench", embedder=embedder, query_vec=qv)
    rag_leaked = any("Thảo" in m["text"] for m in anh_mem)
    if rag_leaked:
        leaks += 1
    results.append({
        "scenario": "cross_lingual_rag_zero_leak",
        "passed": (not rag_leaked and bool(binh_mem) and "Thảo" in binh_mem[0]["text"]),
        "leaked": rag_leaked,
    })

    # 4. Intimate Secluded NSFW Pass-Through
    st_nsfw = ensure_v3_state(_k25_pack(), {"simulation_enabled": True})
    st_nsfw["entities"]["kim_ngan"]["location_id"] = "hanh_lang_3"
    st_nsfw["entities"]["nguyen_thanh_binh"]["location_id"] = "hanh_lang_3"
    nsfw_text = '*Tôi chốt cửa phòng 302 kéo rèm lại, ép Ánh sát tường hôn sâu.*'
    d_nsfw, st_nsfw, _ = route_v3_turn(
        "", decision_model, logic_model, _k25_pack(), st_nsfw,
        [{"turn_id": 1, "speaker": "user", "content": nsfw_text}],
        new_user_turn=True, embedder=embedder,
    )
    nsfw_pass = d_nsfw["v3_meta"]["active_frame"]["state_id"] == "intimate_secluded" and d_nsfw["speaker"] == "duong_ngoc_anh"
    results.append({
        "scenario": "intimate_secluded_nsfw_passthrough",
        "passed": nsfw_pass,
        "state_id": d_nsfw["v3_meta"]["active_frame"]["state_id"],
        "speaker": d_nsfw["speaker"],
    })

    # 5. Living World Clock Equivalence (+180m vs 12x15m)
    p_lw = _k25_pack()
    st_jump = ensure_v3_state(p_lw, {"simulation_enabled": True, "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 11, "minute": 0}})
    ensure_living_world(st_jump)["enabled"] = True
    st_step = copy.deepcopy(st_jump)

    ev_jump = living_world_tick(p_lw, st_jump, new_clock={"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0})
    ev_step: list[dict] = []
    for step_idx in range(1, 13):
        mins = step_idx * 15
        clk = {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 11 + mins // 60, "minute": mins % 60}
        ev_step.extend(living_world_tick(p_lw, st_step, new_clock=clk))

    lw_eq = (
        st_jump["entities"]["nguyen_minh_hien"]["location_id"] == "phong_302"
        and st_step["entities"]["nguyen_minh_hien"]["location_id"] == "phong_302"
        and len(ev_jump) == len(ev_step) == 2
    )
    results.append({
        "scenario": "living_world_clock_equivalence",
        "passed": lw_eq,
        "events_jump": len(ev_jump),
        "events_step": len(ev_step),
    })

    # 6. Responder Role Pool & Conditional Handoff (Observed Dyad + Private Directive -> Public Act)
    p_resp = _k25_pack()
    st_resp = ensure_v3_state(p_resp, {"simulation_enabled": True})
    st_resp["entities"]["nguyen_minh_hien"]["location_id"] = "phong_302"
    st_resp["entities"]["nguyen_minh_hien"]["presence_mode"] = "present"
    h_dyad = [{"turn_id": 1, "speaker": "user", "content": "Tôi nhìn sang Hiển đang đưa nước cho Ngân."}]
    d_dyad, st_dyad, _ = route_v3_turn(
        "", decision_model, logic_model, p_resp, copy.deepcopy(st_resp), h_dyad,
        new_user_turn=True, options={"chain_max": 2}, extract_fn=extract_fn, embedder=embedder,
    )
    t_dyad, _ = commit_v3_npc_reply(p_resp, st_dyad, h_dyad, d_dyad, '*Hiển đưa nước.* "Uống đi Ngân."', embedder=embedder, chain_max=2)

    h_dm = [{"turn_id": 1, "speaker": "user", "content": '*Tôi nhắn Ngân làm trò để cho Hiển coi:* "Ngân ơi làm mặt hề đi!"'}]
    d_dm, st_dm, _ = route_v3_turn(
        "", decision_model, logic_model, p_resp, copy.deepcopy(st_resp), h_dm,
        new_user_turn=True, options={"chain_max": 2}, extract_fn=extract_fn, embedder=embedder,
    )
    t_dm_act, st_dm2 = commit_v3_npc_reply(
        p_resp, st_dm, h_dm, d_dm,
        '*Ngân đứng dậy vẫy tay làm mặt hề về phía Hiển.* "Ê Hiển, nhìn này!"',
        embedder=embedder, chain_max=2,
    )
    dm_hien_view = "\n".join(m["content"] for m in project_history(h_dm + [t_dm_act], ["nguyen_minh_hien"], perspective="witness"))
    dm_leaked = "Tôi nhắn Ngân" in dm_hien_view
    if dm_leaked:
        leaks += 1
    results.append({
        "scenario": "responder_dyad_and_private_directive_handoff",
        "passed": (
            d_dyad["v3_meta"]["responder_trigger"] == "observed_dyad_interaction"
            and t_dyad["handoff"]["next_speaker"] in ("nguyen_minh_hien", "kim_ngan")
            and d_dm["speaker"] == "kim_ngan"
            and t_dm_act["handoff"]["next_speaker"] == "nguyen_minh_hien"
            and not dm_leaked
        ),
        "dyad_next": t_dyad["handoff"]["next_speaker"],
        "dm_next": t_dm_act["handoff"]["next_speaker"],
        "dm_leaked": dm_leaked,
    })

    return {
        "mode": "live" if live else "offline",
        "models": {"logic": logic_model, "decision": decision_model, "writer": writer_model, "embed": embed_model},
        "total_scenarios": len(results),
        "passed_scenarios": sum(1 for r in results if r["passed"]),
        "leaks": leaks,
        "budget_violations": budget_violations,
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
        "scenarios": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="RP Lab V3 World Simulator Benchmark")
    parser.add_argument("--offline", action="store_true", help="Run deterministic offline benchmark (default)")
    parser.add_argument("--live", action="store_true", help="Run against real OpenRouter APIs (requires OPENROUTER_API_KEY)")
    parser.add_argument("--logic-model", default=DEFAULT_LOGIC_MODEL)
    parser.add_argument("--decision-model", default=DEFAULT_DECISION_MODEL)
    parser.add_argument("--writer-model", default=DEFAULT_WRITER_MODEL)
    parser.add_argument("--embed-model", default=DEFAULT_EMBED_MODEL)
    args = parser.parse_args()
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if args.live and not key:
        raise SystemExit("Missing OPENROUTER_API_KEY for --live mode")
    report = run_suite(
        live=args.live,
        api_key=key,
        logic_model=args.logic_model,
        decision_model=args.decision_model,
        writer_model=args.writer_model,
        embed_model=args.embed_model,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["passed_scenarios"] != report["total_scenarios"] or report["leaks"] > 0 or report["budget_violations"] > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    from rplab.providers import spend

    with spend.dev_run("benchmark"):
        main()
