"""Regression tests ensuring list/nested-list values in Stage 1 Logic JSON never raise TypeError: unhashable type: 'list'."""

from __future__ import annotations

import copy
import json

from rplab.pipeline import director as scene_director
from rplab.pipeline import golden, stage1_logic
from rplab.world import commitments


def test_stage1_director_and_commitments_survive_list_values_in_logic_json():
    pack, state = golden.load_golden()
    state = copy.deepcopy(state)
    cids = list(pack["characters"].keys())
    locs = list(pack["locations"].keys())
    cid0 = cids[0]
    cid1 = cids[1] if len(cids) > 1 else cid0
    loc0 = locs[0]
    loc1 = locs[1] if len(locs) > 1 else loc0

    user_text = "“Đói thế nhở.” *Tôi bước chân xuống phòng khách chung.*"
    malformed_proposal = {
        "continuity_action": ["continue"],
        "delivery_state": ["public_room"],
        "target_ids": [[cid0]],
        "responder_trigger": ["direct_address_single"],
        "participant_roles": [{"id": [cid0], "role": ["bystander_witness"], "priority": 1}],
        "action_duration_group": ["dialogue_turn"],
        "duration_minutes": 2,
        "time_continuity": ["sequential"],
        "sub_zone": ["main_area"],
        "barrier_id": ["door_ajar"],
        "events": [
            {
                "segments": ["s1", "s2"],
                "delivery_state": ["public_room"],
                "target_ids": [[cid0]],
                "eavesdroppers": [[cid1]],
                "barrier_id": ["door_ajar"],
            }
        ],
        "entity_moves": [
            {
                "actor_id": ["user"],
                "transition": ["arrive_known"],
                "to_location_id": [loc1],
            }
        ],
        "moving_companions": [[cid0]],
        "plans": [
            {
                "text": "đi ăn tối",
                "evidence_quote": "Đói thế nhở",
                "place_id": [loc0],
                "with_actors": [[cid0]],
            }
        ],
        "commitments": [
            {
                "op": "new",
                "owner": [cid0],
                "for": ["user"],
                "task": "nấu mì",
                "evidence_quote": "Đói thế nhở",
            },
            {
                "op": "update",
                "id": ["c1"],
                "status": ["done"],
            },
        ],
        "direction": {
            "world_events": [
                {"kind": "move", "actor": [cid0], "to": [loc1]},
                {"kind": "leave", "actor": cid0, "to": [loc1]},
                {"kind": "bond", "actor": cid0, "toward": ["user"], "axis": ["level"], "dir": ["up"]},
                {"kind": "watch", "actor": cid0, "watched": [["user", cid1]]},
            ],
            "steps": [
                {
                    "step_id": 1,
                    "actor": [cid0, cid1],
                    "location": [loc0],
                    "via": ["in_person"],
                    "targets": [["user"]],
                    "mode": ["speak"],
                    "action_type": ["reply"],
                    "then_go": [loc1],
                    "with": [[cid1]],
                    "commitment": ["c1"],
                }
            ],
        },
    }

    stage1 = stage1_logic.run_stage1(
        pack,
        state,
        [],
        user_text,
        extract_fn=lambda _s, _u: (copy.deepcopy(malformed_proposal), 0.0001),
        direct=True,
        script=True,
    )
    assert stage1["stage1_source"] == "logic_llm"
    assert stage1["events"]

    owed = commitments.apply_logic(
        stage1["state"],
        pack,
        stage1.get("commitments_raw"),
        user_text=user_text,
        events=stage1["events"],
        history=[{"turn_id": 1, "speaker": "user", "content": user_text}],
        turn_id=1,
        clock=stage1["state"].get("clock"),
    )
    assert isinstance(owed["dropped"], list)

    plan = scene_director.parse(stage1.get("direction_raw"), pack, stage1["state"], stage1)
    assert plan is not None
    assert isinstance(plan["steps"], list)
    assert json.dumps(plan)
