"""Phase 1 tests: World laws engine, schema/validator, settings, and pipeline enforcement."""

from __future__ import annotations

import copy
import json
import unittest

from rplab.domains import living_world, presence
from rplab.epistemic import causality
from rplab.pipeline import compiler, director, offscreen, stage1_logic
from rplab.schemas import verify, world as world_schema
from rplab.storage import settings
from rplab.world import laws
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH = "duong_ngoc_anh"
NGAN = "kim_ngan"
BINH = "nguyen_thanh_binh"
HIEN = "nguyen_minh_hien"


def _make_law_world(*, extra_laws=None, roles=None, user_role="", cast_roles=None):
    pack = copy.deepcopy(make_k25_pack())
    locs = pack["locations"]
    locs["khu_hoc"] = {
        "name": "Khu học xá",
        "parent": None,
        "desc": "Khuôn viên chính.",
        "tags": ["outdoor", "public"],
        "travel_min": 0,
        "lore_ids": [],
    }
    locs["phong_302"]["parent"] = "khu_hoc"
    locs["phong_302"]["travel_min"] = 1
    locs["can_tin"]["parent"] = "khu_hoc"
    locs["can_tin"]["travel_min"] = 2
    locs["phong_bao_ve"] = {
        "name": "Phòng bảo vệ",
        "parent": "khu_hoc",
        "desc": "Phòng trực bảo vệ.",
        "tags": ["indoor"],
        "travel_min": 2,
        "lore_ids": [],
    }
    locs["phong_thi"] = {
        "name": "Phòng thi",
        "parent": "khu_hoc",
        "desc": "Khu vực thi cử nghiêm ngặt.",
        "tags": ["indoor", "public"],
        "travel_min": 2,
        "lore_ids": [],
    }
    pack["rules"]["world_rules"] = ["Không sử dụng điện thoại trong phòng thi.", "Sau 22h đóng cổng phòng 302."]
    pack["rules"]["world_laws"] = {
        "roles": roles
        or {
            "guard": {"label": "Bảo vệ", "authority": 3, "enforces": ["curfew", "channel_ban"]},
            "student": {"label": "Sinh viên", "authority": 1, "enforces": []},
        },
        "access_rules": extra_laws
        if extra_laws is not None
        else [
            {
                "id": "guard_room_lock",
                "kind": "location_access",
                "label": "Phòng bảo vệ khóa với người ngoài",
                "locations": ["phong_bao_ve"],
                "allow_roles": ["guard"],
                "deny_roles": [],
                "hours": None,
                "enforcement": "block",
                "enforcers": ["guard"],
            },
            {
                "id": "night_curfew",
                "kind": "curfew",
                "label": "Giới nghiêm sau 22h",
                "locations": ["can_tin"],
                "allow_roles": ["guard"],
                "deny_roles": ["student"],
                "hours": [22, 6],
                "enforcement": "violation",
                "enforcers": ["guard"],
            },
            {
                "id": "exam_no_phone",
                "kind": "channel_ban",
                "label": "Cấm điện thoại trong phòng thi",
                "locations": ["phong_thi"],
                "channels": ["phone"],
                "allow_roles": ["guard"],
                "deny_roles": [],
                "hours": None,
                "enforcement": "block",
                "enforcers": ["guard"],
            },
        ],
    }
    if user_role:
        pack["user"]["social_role"] = user_role
    c_roles = cast_roles or {ANH: "guard", NGAN: "student", BINH: "student"}
    for entry in pack["cast"]:
        if entry["char_id"] in c_roles:
            entry["social_role"] = c_roles[entry["char_id"]]
    return pack


class TestWorldLawsUnit(unittest.TestCase):
    def test_normalize_and_phone_shorthand(self):
        norm = laws.normalize_world_laws({
            "roles": {"Guard": {"label": "Bảo vệ", "authority": "2", "enforces": "curfew, lock"}},
            "access_rules": [
                {
                    "kind": "channel_ban",
                    "label": "Cấm máy",
                    "channels": ["phone"],
                    "allow_roles": "Guard",
                    "hours": [22, 6],
                    "enforcement": "block",
                },
                {
                    "kind": "bad_kind",
                    "label": "Luật lỗi kind",
                    "enforcement": "unknown",
                },
            ],
        })
        self.assertIn("guard", norm["roles"])
        self.assertEqual(norm["roles"]["guard"]["authority"], 2)
        self.assertEqual(norm["roles"]["guard"]["enforces"], ["curfew", "lock"])
        self.assertEqual(norm["access_rules"][0]["channels"], list(laws.PHONE_STATES))
        self.assertEqual(norm["access_rules"][0]["allow_roles"], ["guard"])
        self.assertEqual(norm["access_rules"][1]["kind"], "location_access")
        self.assertEqual(norm["access_rules"][1]["enforcement"], "block")

    def test_hour_wrap_around_and_daytime(self):
        self.assertTrue(laws.is_hour_active({"hour": 23}, [22, 6]))
        self.assertTrue(laws.is_hour_active({"hour": 2}, [22, 6]))
        self.assertFalse(laws.is_hour_active({"hour": 6}, [22, 6]))
        self.assertFalse(laws.is_hour_active({"hour": 14}, [22, 6]))
        self.assertTrue(laws.is_hour_active({"hour": 8}, [8, 17]))
        self.assertTrue(laws.is_hour_active({"hour": 16}, [8, 17]))
        self.assertFalse(laws.is_hour_active({"hour": 17}, [8, 17]))
        self.assertTrue(laws.is_hour_active({}, [22, 6]))
        self.assertTrue(laws.is_hour_active({"hour": 10}, None))

    def test_location_matches_parent_and_cycle_safe(self):
        locs = {
            "campus": {"parent": None},
            "building": {"parent": "campus"},
            "room": {"parent": "building"},
            "cyc_a": {"parent": "cyc_b"},
            "cyc_b": {"parent": "cyc_a"},
        }
        self.assertTrue(laws.location_matches(locs, "room", ["campus"]))
        self.assertTrue(laws.location_matches(locs, "room", ["room"]))
        self.assertFalse(laws.location_matches(locs, "building", ["room"]))
        self.assertTrue(laws.location_matches(locs, "room", []))
        self.assertFalse(laws.location_matches(locs, "cyc_a", ["campus"]))

    def test_access_and_channel_checks_block_vs_violation(self):
        pack = _make_law_world(user_role="student")
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))

        # Blocked location for student, allowed for guard
        r_user = laws.check_location_access(pack, state, "user", "phong_bao_ve")
        self.assertFalse(r_user["allowed"])
        self.assertEqual(r_user["blocked_by"]["id"], "guard_room_lock")

        r_anh = laws.check_location_access(pack, state, ANH, "phong_bao_ve")
        self.assertTrue(r_anh["allowed"])
        self.assertIsNone(r_anh["blocked_by"])

        # Curfew at 23:00 -> violation for student, clear at 12:30
        r_day = laws.check_location_access(pack, state, NGAN, "can_tin", clock={"hour": 12, "minute": 30})
        self.assertTrue(r_day["allowed"])
        self.assertEqual(r_day["violations"], [])

        r_night = laws.check_location_access(pack, state, NGAN, "can_tin", clock={"hour": 23, "minute": 10})
        self.assertTrue(r_night["allowed"])
        self.assertEqual(len(r_night["violations"]), 1)
        self.assertEqual(r_night["violations"][0]["id"], "night_curfew")

        # Channel ban in phong_thi
        state["entities"]["user"]["location_id"] = "phong_thi"
        c_user = laws.check_channel_access(pack, state, "user", "remote_dm")
        self.assertFalse(c_user["allowed"])
        self.assertEqual(c_user["blocked_by"]["id"], "exam_no_phone")
        c_pub = laws.check_channel_access(pack, state, "user", "public_room")
        self.assertTrue(c_pub["allowed"])

        # Guard exempt from channel ban
        state["entities"][ANH]["location_id"] = "phong_thi"
        c_anh = laws.check_channel_access(pack, state, ANH, "voice_call")
        self.assertTrue(c_anh["allowed"])

    def test_record_violation_dedupe_and_summary(self):
        plain = make_k25_pack()
        plain_state = presence.ensure_v3_state(plain, {})
        self.assertEqual(laws.summary_for_logic(plain, plain_state), {})

        pack = _make_law_world(user_role="student")
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))
        rule = laws.get_world_laws(pack)["access_rules"][1]
        v1 = laws.record_violation(state, actor_id=NGAN, rule=rule, kind="curfew", location_id="can_tin")
        v2 = laws.record_violation(state, actor_id=NGAN, rule=rule, kind="curfew", location_id="can_tin")
        self.assertEqual(v1["id"], v2["id"])
        self.assertEqual(len(laws.open_violations(state)), 1)

        summary = laws.summary_for_logic(pack, state)
        self.assertIn("world_rules", summary)
        self.assertIn("active_laws", summary)
        self.assertIn("open_violations", summary)

        # Audit positions detects blocked actor sitting in locked room
        state["entities"][NGAN]["location_id"] = "phong_bao_ve"
        hits = laws.audit_positions(pack, state)
        self.assertTrue(any(h["actor_id"] == NGAN and h["enforcement"] == "block" for h in hits))


class TestSchemaAndVerifyLaws(unittest.TestCase):
    def test_world_roundtrip_and_verify(self):
        pack = _make_law_world(user_role="student")
        loaded, warn = world_schema.load_world(pack)
        self.assertEqual(warn, [])
        self.assertIn("world_laws", loaded["rules"])
        self.assertEqual(loaded["user"]["social_role"], "student")
        self.assertEqual(loaded["state"]["entities"]["user"]["social_roles"], ["student"])
        self.assertEqual(loaded["state"]["entities"][ANH]["social_roles"], ["guard"])

        rep = verify.verify_world(pack)
        self.assertTrue(rep["ok"], rep)

        # Bad law location and invalid hours produce errors; unknown role produces warning
        bad = copy.deepcopy(pack)
        bad["rules"]["world_laws"]["access_rules"].append({
            "id": "bad_rule",
            "kind": "curfew",
            "label": "Luật lỗi",
            "locations": ["khong_ton_tai"],
            "hours": [25, 30],
            "allow_roles": ["alien_role"],
            "enforcement": "block",
        })
        bad_rep = verify.verify_world(bad)
        self.assertFalse(bad_rep["ok"])
        codes = {it["code"] for it in bad_rep["issues"]}
        self.assertIn("world_law_loc_missing", codes)
        self.assertIn("world_law_hours", codes)
        self.assertIn("world_law_unknown_role", codes)


class TestPipelineEnforcement(unittest.TestCase):
    def test_stage1_payload_blocks_violations_and_world_first(self):
        pack = _make_law_world(user_role="student")
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))
        state["clock"]["hour"] = 23
        history = [
            {"turn_id": 1, "speaker": ANH, "content": "Chào em.", "reaction": 1, "witnesses": ["user", ANH]},
        ]

        # world_first=False includes player_feedback; world_first=True suppresses it
        pl_normal = stage1_logic.build_stage1_payload(
            pack, state, history, "Xin chào",
            candidate_states=[], candidate_durations=[], continuity_questions={}, world_first=False,
        )
        self.assertIn("world_order", pl_normal)
        self.assertEqual(pl_normal["user_roles"], ["student"])
        self.assertEqual(len(pl_normal["player_feedback"]), 1)

        pl_wf = stage1_logic.build_stage1_payload(
            pack, state, history, "Xin chào",
            candidate_states=[], candidate_durations=[], continuity_questions={}, world_first=True,
        )
        self.assertEqual(pl_wf["player_feedback"], [])

        # Blocked user move to phong_bao_ve is prevented and logged in law_blocks
        proposal_block = {
            "continuity_action": "continue", "delivery_state": "public_room", "target_ids": [ANH],
            "responder_trigger": "direct_address_single", "participant_roles": [],
            "sub_zone": "main_area", "time_continuity": "sequential",
            "action_duration_group": "dialogue_turn", "duration_minutes": 2,
            "move_to": "phong_bao_ve", "moving_companions": [], "new_location": None,
            "location_updates": [{"actor_id": "user", "phase": "arrived", "to_location_id": "phong_bao_ve", "evidence_segments": ["s1"]}],
            "events": [{"segments": ["s1"], "delivery_state": "public_room", "target_ids": [ANH]}],
            "claims": [], "plans": [], "next_questions": [],
        }
        res_blk = stage1_logic.run_stage1(
            pack, copy.deepcopy(state), history, "*Mình đẩy cửa bước vào phòng bảo vệ.*",
            extract_fn=lambda s, u: (copy.deepcopy(proposal_block), 0.0),
            world_first=True,
        )
        self.assertNotEqual(res_blk["state"]["entities"]["user"]["location_id"], "phong_bao_ve")
        self.assertTrue(any(b["kind"] == "location" and b["target"] == "phong_bao_ve" for b in res_blk["law_blocks"]))

        # Curfew violation move to can_tin at 23:00 is allowed and records law_violation
        proposal_viol = copy.deepcopy(proposal_block)
        proposal_viol["move_to"] = "can_tin"
        proposal_viol["location_updates"] = [{"actor_id": "user", "phase": "arrived", "to_location_id": "can_tin", "evidence_segments": ["s1"]}]
        res_viol = stage1_logic.run_stage1(
            pack, copy.deepcopy(state), history, "*Mình lén xuống căn tin.*",
            extract_fn=lambda s, u: (copy.deepcopy(proposal_viol), 0.0),
        )
        self.assertEqual(res_viol["state"]["entities"]["user"]["location_id"], "can_tin")
        self.assertEqual(len(res_viol["law_violations"]), 1)
        self.assertEqual(res_viol["law_violations"][0]["rule_id"], "night_curfew")

    def test_director_drops_blocked_world_events_and_steps(self):
        pack = _make_law_world(user_role="student")
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))
        state["entities"][NGAN]["location_id"] = "phong_thi"
        state["entities"][ANH]["location_id"] = "phong_302"

        stage1 = {
            "events": [{"actor_id": "user", "delivery_state": "public_room", "witnesses": ["user", ANH, NGAN], "text": "Alo"}],
            "scene_location_id": "phong_302",
        }
        raw_dir = {
            "world_events": [
                {"kind": "move", "actor": NGAN, "to": "phong_bao_ve"},  # blocked for student
                {"kind": "move", "actor": HIEN, "to": "phong_bao_ve"},   # allowed (no deny_roles, or test guard)
            ],
            "steps": [
                {
                    "step_id": 1, "actor": NGAN, "location": "phong_bao_ve", "via": "in_person",
                    "targets": [], "mode": "act", "action_type": "react", "then_go": None, "with": [],
                },
                {
                    "step_id": 2, "actor": NGAN, "location": "phong_thi", "via": "text",
                    "targets": [ANH], "mode": "speak", "action_type": "reply", "then_go": None, "with": [],
                },
                {
                    "step_id": 3, "actor": ANH, "location": "phong_302", "via": "in_person",
                    "targets": ["user"], "mode": "speak", "action_type": "reply", "then_go": "phong_bao_ve", "with": [NGAN],
                },
            ],
        }
        plan = director.parse(raw_dir, pack, state, stage1)
        world_res = director.apply_world(pack, state, plan, stage1)
        self.assertFalse(any(a.get("actor") == NGAN for a in world_res["applied"]))
        self.assertTrue(any("bị luật" in d for d in plan["dropped"]))

        reaction = {"speaker": ANH, "eligible": [ANH, NGAN], "participant_roles": [], "candidates_debug": []}
        director.cast_script(pack, state, reaction, plan, stage1)
        # Step 1 (locked room) and Step 2 (channel_ban in phong_thi) dropped; Step 3 kept, NGAN filtered from 'with'
        self.assertEqual(len(plan["steps"]), 1)
        self.assertEqual(plan["steps"][0]["actor"], ANH)
        self.assertEqual(plan["steps"][0]["with"], [])

        note = director.writer_note(
            pack, state, ANH, plan["steps"][0],
            law_blocks=[{"kind": "channel", "label": "Cấm điện thoại trong phòng thi"}],
        )
        self.assertIn("Cấm điện thoại", note)

    def test_living_world_offscreen_causality_settings_and_compiler(self):
        pack = _make_law_world(user_role="student")
        pack["cast"][1]["schedule_hint"] = {"afternoon": "phong_bao_ve"}  # NGAN (student) blocked
        state = presence.ensure_v3_state(pack, world_schema.bootstrap_session(pack))
        state["entities"][NGAN]["location_id"] = "can_tin"  # NGAN is away from user at phong_302
        state["clock"] = {"mode": "calendar", "year": 2027, "month": 8, "day": 30, "hour": 12, "minute": 50}
        lw = living_world.ensure_living_world(state)
        lw.update(enabled=True, last_clock=copy.deepcopy(state["clock"]))

        # Living world skips NGAN's blocked move to phong_bao_ve
        living_world.tick(pack, state, new_clock={"mode": "calendar", "year": 2027, "month": 8, "day": 30, "hour": 13, "minute": 5})
        self.assertNotEqual(state["entities"][NGAN]["location_id"], "phong_bao_ve")

        # Offscreen payload includes world_order; offscreen.apply blocks move to phong_bao_ve
        _, user_json = offscreen.build_request(pack, state, [])
        parsed_u = json.loads(user_json)
        self.assertIn("world_order", parsed_u)
        applied = offscreen.apply(pack, state, {
            "clock": state["clock"],
            "updates": [{"id": NGAN, "doing": "Thử mở cửa phòng bảo vệ", "continues": False, "location_id": "phong_bao_ve"}],
        })
        self.assertEqual(applied[0]["moved_to"], None)
        self.assertNotEqual(state["entities"][NGAN]["location_id"], "phong_bao_ve")

        # Causality catches an actor illegally placed in a blocked location
        state["entities"][NGAN]["location_id"] = "phong_bao_ve"
        issues = causality.check_state(pack, state)
        self.assertTrue(any(it["rule"] == "law_location_blocked" for it in issues))

        # Settings preserves world_first_mode
        cleaned, _ = settings.migrate_settings({"world_first_mode": True})
        self.assertTrue(cleaned["world_first_mode"])

        # Compiler skips 1-5 rating steering when world_first=True
        hist = [{"turn_id": 1, "speaker": ANH, "content": "Câu cũ.", "reaction": 1}]
        self.assertIn("PHẢN HỒI", compiler._player_signals(pack, hist, ANH, "Nem", world_first=False))
        self.assertEqual(compiler._player_signals(pack, hist, ANH, "Nem", world_first=True), "")


if __name__ == "__main__":
    unittest.main()
