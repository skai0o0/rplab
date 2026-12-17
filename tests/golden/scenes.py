"""The fixed scenes behind the turn snapshots (world: samples/dai_hoc_ben_nghe_world.json).

Each action is what the player does in the React app. ``logic`` / ``writer`` / ``decision`` script the
fake models for that action; everything else the models answer with a default (see harness.py).
"""

from __future__ import annotations

from tests.golden.harness import Scene


def _split_public_then_text(to: str):
    """Logic answer for 'say something aloud, then secretly text <to>': first segment public, rest a DM."""

    def build(result: dict, payload: dict) -> dict:
        segs = [s["id"] for s in payload.get("message_segments") or []]
        head, tail = segs[:1], segs[1:]
        named = result["target_ids"]
        return {
            **result,
            "continuity_action": "split_events",
            "delivery_state": "remote_dm",
            "target_ids": [to],
            "events": [
                {"segments": head, "delivery_state": "public_room", "target_ids": named},
                {"segments": tail, "delivery_state": "remote_dm", "target_ids": [to]},
            ],
            "direction": {"world_events": [], "steps": [
                {"step_id": 1, "actor": to, "location": "phong_ktx_a", "via": "text", "targets": ["user"],
                 "mode": "speak", "action_type": "reply", "then_go": None, "with": []},
            ]},
        }

    return build


def _call(to: str):
    def build(result: dict, payload: dict) -> dict:
        segs = [s["id"] for s in payload.get("message_segments") or []]
        return {
            **result,
            "continuity_action": "switch_state",
            "delivery_state": "voice_call",
            "target_ids": [to],
            "responder_trigger": "direct_address_single",
            "participant_roles": [{"id": to, "role": "direct_addressee", "priority": 1, "reason": "đang gọi"}],
            "events": [{"segments": segs, "delivery_state": "voice_call", "target_ids": [to]}],
            "direction": {"world_events": [], "steps": [
                {"step_id": 1, "actor": to, "location": "phong_ktx_a", "via": "call", "targets": ["user"],
                 "mode": "speak", "action_type": "reply", "then_go": None, "with": []},
            ]},
        }

    return build


def _time_skip(minutes: int):
    def build(result: dict, payload: dict) -> dict:
        return {**result, "time_continuity": "time_skip", "action_duration_group": "explicit_duration_skip",
                "duration_minutes": minutes, "direction": {"world_events": [], "steps": []}}

    return build


def _three_steps(result: dict, payload: dict) -> dict:
    loc = payload.get("user_location")
    step = lambda i, actor, targets, kind: {  # noqa: E731
        "step_id": i, "actor": actor, "location": loc, "via": "in_person", "targets": targets,
        "mode": "speak", "action_type": kind, "then_go": None, "with": [],
    }
    return {
        **result,
        "target_ids": ["vy"],
        "participant_roles": [{"id": "vy", "role": "direct_addressee", "priority": 1, "reason": "được gọi tên"}],
        "events": [{"segments": [s["id"] for s in payload.get("message_segments") or []],
                    "delivery_state": "public_room", "target_ids": ["vy"]}],
        "direction": {"world_events": [{"kind": "mood", "actor": "khanh", "mood": "curious"}], "steps": [
            step(1, "vy", ["user"], "reply"),
            step(2, "vy", ["khanh"], "relay_order"),
            step(3, "khanh", ["vy", "user"], "react"),
        ]},
    }



def _owe(result: dict, payload: dict) -> dict:
    """The player asks Vy to count the chairs: a new commitment grounded in the first segment."""
    return {**result, "commitments": [{"op": "new", "owner": "vy", "for": "user", "task": "đếm lại số ghế trong gian hàng",
                                       "due_hours": None, "evidence_segments": ["s1"]}]}


def _accepted(result: dict, payload: dict) -> dict:
    owed = payload.get("open_commitments") or []
    return {**result, "commitments": [{"op": "update", "id": c["id"], "status": "accepted",
                                       "evidence_quote": "lát em đếm cho anh"} for c in owed]}


def _work_on(result: dict, payload: dict) -> dict:
    owed = payload.get("open_commitments") or []
    step = {"step_id": 1, "actor": "vy", "location": payload.get("user_location"), "via": "in_person", "targets": ["user"],
            "mode": "speak", "action_type": "work_on", "then_go": None, "with": [],
            "commitment": owed[0]["id"] if owed else None}
    return {**result, "target_ids": ["vy"], "direction": {"world_events": [], "steps": [step]}}

SCENES = [
    Scene("S01_chat", "Chat thường, gọi tên một người, nói với cả phòng", [
        {"text": '*Tôi đặt balo xuống bàn gian hàng.* "Chào mọi người nha!"'},
        {"text": '"Vy ơi, cái bàn này để đâu vậy?"'},
        {"text": '*Tôi ngồi xuống ghế, lật xem tờ danh sách cộng tác viên.*'},
    ]),
    Scene("S02_channels", "Một tin hai kênh, nhắn riêng, gọi điện", [
        {"text": '"Vy ơi, để mình phụ một tay nha." *Tôi lén rút điện thoại nhắn cho Tuấn:* "Ông ra sân trường liền đi."',
         "logic": _split_public_then_text("tuan")},
        {"text": '*Tôi bấm gọi cho Tuấn.* "Alo, ông đang ở đâu đó?"', "logic": _call("tuan")},
    ]),
    Scene("S03_time_director", "Tua giờ, lệnh đạo diễn, kịch bản nhiều bước dừng giữa chừng", [
        {"text": '*Hai tiếng sau, tôi quay lại gian hàng.*', "logic": _time_skip(120), "no_chain": True},
        {"kind": "director", "command": "/skip 30"},
        {"text": '"Vy ơi, nhờ Khánh mang thêm ghế ra đây giúp mình nha."', "logic": _three_steps, "no_chain": True},
        {"kind": "script", "action": "stop"},
        {"kind": "script", "action": "cancel"},
        {"text": '"Thôi, không cần nữa đâu."'},
    ]),
    Scene("S05_commitments", "Nhờ việc, nhân vật nhận lời, chat tiếp, rồi đạo diễn cho làm xong", [
        {"text": '"Vy ơi, lát rảnh tay thì đếm lại số ghế trong gian hàng giúp mình nha."', "logic": _owe, "no_chain": True,
         "writer": ['*Vy gật đầu.* "Dạ, lát em đếm cho anh."']},
        {"text": '"Hôm nay nắng ghê ha."', "logic": _accepted, "no_chain": True},
        {"text": '"Vy ơi, đếm ghế chưa em?"', "logic": _work_on, "no_chain": True,
         "writer": ['*Vy đi một vòng quanh gian hàng, đếm từng chiếc ghế nhựa.* "Mười bốn cái nha anh."']},
        {"text": '"Cảm ơn em nha."', "no_chain": True},
    ]),
    Scene("S04_regen_delete", "Tạo lại tin cuối rồi xóa tin cuối", [
        {"text": '"Khánh ơi, chị có thấy Hân đâu không?"', "no_chain": True},
        {"kind": "regenerate", "index": -1, "writer": ['*Khánh nhún vai.* "Chắc Hân lên thư viện rồi."']},
        {"kind": "delete", "index": -1},
    ]),
]


# One plain turn per provider setup: the requests show URL, headers (which key), and every body field
# except the prompt itself (the turn scenes above cover prompts).
_LINE = [{"text": '"Vy ơi, cái bàn này để đâu vậy?"', "no_chain": True}]
_CUSTOM = {"base_url": "https://inference.example.test/v1", "model": "google/gemma-4-26B-A4B-it-Q5_K_M"}
PROVIDER_SCENES = [
    Scene("P01_openrouter_pinned", "OpenRouter Writer pinned to one provider, OpenRouter Logic", _LINE,
          options={"or_providers": "nextbit"}),
    Scene("P02_custom_same_server", "Self-hosted Writer and Logic on one server; a stale key left in settings", _LINE,
          options={"provider": "custom", **_CUSTOM, "api_key": "stale-settings-key", "reasoning": "off",
                   "extract_provider": "custom", "extract_model": "", "extract_reasoning": "off"}),
    Scene("P03_custom_own_logic_server", "Self-hosted Writer; Logic on a server of its own with its own key; an old client still sends a key", _LINE,
          options={"provider": "custom", **_CUSTOM, "extract_provider": "custom",
                   "extract_base_url": "https://logic.example.test/v1", "extract_model": "qwen-logic",
                   "extract_api_key": "own-logic-key"}),
    Scene("P04_venice_writer", "Venice Writer, OpenRouter Logic", _LINE,
          options={"provider": "venice", "model": "venice-uncensored"}),
    Scene("P05_agy_byom", "agy-byom Writer and Logic", _LINE,
          options={"provider": "agy_byom", "model": "gemma-4-31b-it", "extract_provider": "agy_byom",
                   "extract_model": "gpt-6-luna", "agy_byom_url": "http://127.0.0.1:24180"}),
    Scene("P06_google_writer", "Google AI Studio Writer", _LINE,
          options={"provider": "google", "model": "gemini-3-flash"}),
]
