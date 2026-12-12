import copy
import unittest

from sim_v3 import (
    ACTION_DURATION_POOL,
    INTERACTION_STATE_POOL,
    apply_npc_move,
    barrier_between,
    clamp_duration,
    co_located_npcs,
    ensure_v3_state,
    normalize_locations,
    normalize_subzone,
    proximity,
    travel_time,
    validate_and_create_location,
)


def make_pack():
    return {
        "format": "world-v2",
        "id": "k25_test",
        "user": {"id": "user", "name": "Nem"},
        "clock": {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0},
        "locations": {
            "khu_b": {"name": "Thư Viện Khu B", "parent": None, "tags": ["campus"], "travel_min": 0},
            "phong_302": {
                "name": "Phòng 302",
                "parent": "khu_b",
                "tags": ["indoor", "private_possible"],
                "travel_min": 2,
                "adjacent": [{"to": "hanh_lang_3", "travel_min": 1, "barrier": "closed_curtain_glass"}],
            },
            "hanh_lang_3": {"name": "Hành Lang Tầng 3", "parent": "khu_b", "tags": ["public"], "travel_min": 2},
            "can_tin": {"name": "Căn Tin Khu B", "parent": "khu_b", "tags": ["indoor", "public"], "travel_min": 4},
        },
        "characters": {
            "anh": {"meta": {"name": "Dương Ngọc Ánh", "aliases": ["Ánh"]}},
            "ngan": {"meta": {"name": "Kim Ngân", "aliases": ["Ngân"]}},
            "hien": {"meta": {"name": "Nguyễn Minh Hiển", "aliases": ["Hiển"]}},
            "binh": {"meta": {"name": "Nguyễn Thanh Bình", "aliases": ["Bình"]}},
        },
        "cast": [
            {"char_id": "anh", "start_location": "phong_302"},
            {"char_id": "ngan", "start_location": "phong_302"},
            {"char_id": "hien", "start_location": "can_tin"},
            {"char_id": "binh", "start_location": "phong_302"},
        ],
        "opening": {"user_start_location": "phong_302", "channel_type": "in_person"},
    }


class PoolsAndSpatialTests(unittest.TestCase):
    def test_all_15_interaction_states_and_duration_clamping(self):
        self.assertEqual(len(INTERACTION_STATE_POOL), 15)
        for sid in (
            "public_room", "private_whisper", "subgroup_aside", "inner_thought",
            "remote_dm", "remote_group", "voice_call", "speakerphone_call",
            "screen_share", "door_barrier", "written_note", "nonverbal_signal",
            "video_call", "intimate_secluded", "eavesdrop_listen",
        ):
            self.assertIn(sid, INTERACTION_STATE_POOL)

        self.assertEqual(clamp_duration("quick_errand", 2), ACTION_DURATION_POOL["quick_errand"]["min_min"])
        self.assertEqual(clamp_duration("quick_errand", 99), ACTION_DURATION_POOL["quick_errand"]["max_min"])
        self.assertEqual(clamp_duration("quick_errand", 7), 7)
        self.assertEqual(clamp_duration("deep_talk", None), ACTION_DURATION_POOL["deep_talk"]["default_min"])

    def test_spatial_tree_adjacent_barrier_and_dynamic_creation(self):
        pack = make_pack()
        state = ensure_v3_state(pack, {})
        locs = normalize_locations(pack, state)

        # Adjacent edge (1 min) is shorter than routing via parent khu_b (2+2=4 min)
        self.assertEqual(travel_time(locs, "phong_302", "hanh_lang_3"), 1)
        self.assertEqual(travel_time(locs, "phong_302", "can_tin"), 6)
        self.assertEqual(proximity(locs, "phong_302", "hanh_lang_3"), "adjacent")
        self.assertEqual(proximity(locs, "phong_302", "can_tin"), "sibling_same_parent")
        self.assertEqual(barrier_between(locs, "phong_302", "hanh_lang_3")["id"], "closed_curtain_glass")
        self.assertEqual(normalize_subzone("góc phòng"), "corner")

        # Runtime dynamic location creation with valid anchor
        new_id, node, err = validate_and_create_location(
            state,
            {"name": "Cầu Thang Bộ Tầng 3", "adjacent_to": "hanh_lang_3", "travel_min": 1, "tags": ["public"]},
        )
        self.assertIsNone(err)
        self.assertEqual(new_id, "cau_thang_bo_tang_3")
        self.assertTrue(node["dynamic"])
        self.assertEqual(travel_time(state["locations"], "phong_302", new_id), 2)

        # Reject invalid anchor
        bad_id, _, bad_err = validate_and_create_location(
            state, {"name": "Nơi Ảo", "parent": "khong_ton_tai"}
        )
        self.assertIsNone(bad_id)
        self.assertEqual(bad_err, "unknown_parent")

    def test_presence_3_axes_and_witnessed_npc_move(self):
        pack = make_pack()
        state = ensure_v3_state(pack, {})
        edge = state["relationships"]["edges"]["anh"]["user"]
        self.assertEqual((edge["level"], edge["trust"], edge["friction"]), (50, 50, 0))
        self.assertEqual(co_located_npcs(pack, state), ["anh", "ngan", "binh"])

        # Hien moves from can_tin to phong_302 -> emits witnessed departure + arrival
        events = apply_npc_move(pack, state, "hien", "phong_302", reason="mang nước lên")
        self.assertEqual([e["kind"] for e in events], ["departure", "arrival"])
        self.assertEqual(events[0]["location_id"], "can_tin")
        self.assertEqual(events[1]["location_id"], "phong_302")
        self.assertIn("user", events[1]["witnesses"])
        self.assertIn("anh", events[1]["witnesses"])
        self.assertIn("hien", co_located_npcs(pack, state))


if __name__ == "__main__":
    unittest.main()
