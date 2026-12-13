"""Dynamic place creation: placement on the tree, travel time, transit, return verbs and names."""

from __future__ import annotations

import unittest

from rplab.domains import spatial
from rplab.domains.location_tracker import _extract_new_place_name, advance_in_transit_entities, infer_place_scale
from rplab.domains.presence import ensure_v3_state
from rplab.pipeline import stage1_logic
from rplab.pipeline.v3_pipeline import commit_v3_npc_reply
from tests.v3.test_continuity_and_k25 import make_k25_pack


def _state(user_at: str = "phong_302") -> tuple[dict, dict]:
    pack = make_k25_pack()
    state = ensure_v3_state(pack, {"simulation_enabled": True})
    state["entities"]["user"]["location_id"] = user_at
    return pack, state


def _turn(pack, state, text, proposal=None):
    extract = (lambda _s, _p: (proposal, 0.0)) if proposal is not None else None
    r = stage1_logic.run_stage1(pack, state, [], text, use_logic_llm=proposal is not None, extract_fn=extract)
    return r


def _user_loc(r) -> str:
    return r["state"]["entities"]["user"]["location_id"]


def _node(r, lid) -> dict:
    return r["state"]["locations"][lid]


def _llm(actor, phase, name, quote, **extra):
    lu = {"actor_id": actor, "phase": phase, "to_location_id": extra.pop("to", None),
          "new_location_name": name, "evidence_quote": quote, **extra}
    return {"continuity_action": "continue", "action_duration_group": "brief_pause", "duration_minutes": 2,
            "location_updates": [lu],
            "events": [{"text": f"*{quote}.*", "delivery_state": "public_room", "target_ids": []}]}


class DynamicPlaceTests(unittest.TestCase):
    def test_nearby_place_is_a_route_not_an_adjacent_room(self):
        pack, state = _state()
        r = _turn(pack, state, "*Tôi xách balo đi ra quán cà phê đầu ngõ ngồi chờ.*")
        lid = _user_loc(r)
        node = _node(r, lid)
        self.assertEqual(node["name"], "Quán Cà Phê Đầu Ngõ")
        self.assertEqual(node.get("adjacent") or [], [])
        self.assertEqual(node.get("scale"), "nearby")
        self.assertGreaterEqual(r["duration_minutes"], spatial.PLACE_SCALE_POOL["nearby"]["min"])
        self.assertEqual(spatial.proximity(r["state"]["locations"], "phong_302", lid), "distant")

    def test_llm_city_place_gets_realistic_travel_and_is_reachable_from_everywhere(self):
        pack, state = _state()
        quote = "Tôi bắt xe buýt ra rạp chiếu phim trung tâm"
        r = _turn(pack, state, f"*{quote}.*", _llm("user", "arrived", "Rạp Chiếu Phim Trung Tâm", quote,
                                                    new_location_scale="city", travel_min=35))
        lid = _user_loc(r)
        locs = r["state"]["locations"]
        self.assertEqual(locs[lid]["name"], "Rạp Chiếu Phim Trung Tâm")
        self.assertEqual(r["duration_minutes"], 35)
        self.assertEqual(spatial.travel_time(locs, "phong_302", lid), 35)
        if spatial.travel_time(locs, "can_tin", "phong_302") is not None:
            self.assertIsNotNone(spatial.travel_time(locs, "can_tin", lid))

    def test_llm_scale_missing_is_inferred_and_clamped(self):
        pack, state = _state()
        quote = "Tôi bắt taxi tới nhà sách Phương Nam"
        r = _turn(pack, state, f"*{quote}.*", _llm("user", "arrived", "Nhà Sách Phương Nam", quote, travel_min=2))
        node = _node(r, _user_loc(r))
        self.assertEqual(node.get("scale"), "city")
        self.assertGreaterEqual(r["duration_minutes"], spatial.PLACE_SCALE_POOL["city"]["min"])

    def test_place_inside_current_place_becomes_a_child(self):
        pack, state = _state()
        r1 = _turn(pack, state, "*Tôi đi ra quán cà phê đầu ngõ.*")
        cafe = _user_loc(r1)
        r2 = _turn(pack, r1["state"], "*Tôi đi vào nhà vệ sinh của quán.*")
        wc = _user_loc(r2)
        self.assertNotEqual(wc, cafe)
        self.assertEqual(_node(r2, wc)["parent"], cafe)
        self.assertEqual(_node(r2, wc)["name"], "Nhà Vệ Sinh")

    def test_explicit_llm_parent_wins(self):
        pack, state = _state()
        quote = "Tôi bước vào quầy pha chế của căn tin"
        r = _turn(pack, state, f"*{quote}.*", _llm("user", "arrived", "Quầy Pha Chế", quote,
                                                    new_location_parent_id="can_tin", new_location_scale="sub_area"))
        self.assertEqual(_node(r, _user_loc(r))["parent"], "can_tin")

    def test_return_verbs_move_to_known_place(self):
        for text in ("*Tôi quay lại phòng 302.*", "*Tôi quay về phòng 302.*", "*Tôi trở lại phòng 302.*",
                     "*Tôi về phòng 302.*", "*Tôi lên phòng 302.*"):
            with self.subTest(text=text):
                pack, state = _state("can_tin")
                self.assertEqual(_user_loc(_turn(pack, state, text)), "phong_302")

    def test_return_from_dynamic_place(self):
        pack, state = _state()
        r1 = _turn(pack, state, "*Tôi đi ra quán cà phê đầu ngõ.*")
        r2 = _turn(pack, r1["state"], "*Tôi quay lại phòng 302.*")
        self.assertEqual(_user_loc(r2), "phong_302")

    def test_places_outside_the_old_whitelist(self):
        for text, name in (("*Tôi đi ra bờ hồ hóng gió.*", "Bờ Hồ"),
                           ("*Tôi đi tới chợ đêm Bến Thành mua đồ ăn.*", "Chợ Đêm Bến Thành")):
            with self.subTest(text=text):
                pack, state = _state()
                r = _turn(pack, state, text)
                self.assertEqual(_node(r, _user_loc(r))["name"], name)

    def test_in_transit_to_new_place_creates_node_and_arrives_later(self):
        pack, state = _state()
        quote = "Tôi đang đạp xe trên đường về ký túc xá khu A"
        r = _turn(pack, state, f"*{quote}.*", _llm("user", "in_transit", "Ký Túc Xá Khu A", quote,
                                                    new_location_scale="nearby", travel_min=10))
        user = r["state"]["entities"]["user"]
        self.assertEqual(user["presence_mode"], "in_transit")
        dest = user["transit"]["to"]
        self.assertEqual(r["state"]["locations"][dest]["name"], "Ký Túc Xá Khu A")
        self.assertGreater(user["transit"]["remaining_min"], 0)
        self.assertLess(r["duration_minutes"], 10)
        st = r["state"]
        advance_in_transit_entities(pack, st, user["transit"]["remaining_min"], clock=st.get("clock"))
        self.assertEqual(st["entities"]["user"]["location_id"], dest)
        self.assertEqual(st["entities"]["user"]["presence_mode"], "present")

    def test_deterministic_in_transit_to_new_place(self):
        pack, state = _state()
        r = _turn(pack, state, "*Tôi đang trên đường ra quán cà phê đầu ngõ.*")
        user = r["state"]["entities"]["user"]
        self.assertEqual(user["presence_mode"], "in_transit")
        self.assertEqual(r["state"]["locations"][user["transit"]["to"]]["name"], "Quán Cà Phê Đầu Ngõ")

    def test_llm_id_only_gets_readable_name(self):
        pack, state = _state()
        quote = "Tôi về nhà trọ của mình"
        prop = _llm("user", "arrived", None, quote, to="nha_tro_cua_nem")
        r = _turn(pack, state, f"*{quote}.*", prop)
        self.assertEqual(_node(r, _user_loc(r))["name"], "Nhà Trọ của Nem")

    def test_self_owner_resolves_to_actor_name(self):
        pack, state = _state()
        r = _turn(pack, state, "*Tôi đi về nhà trọ của mình.*")
        self.assertEqual(_node(r, _user_loc(r))["name"], "Nhà Trọ của Nem")

    def test_npc_reply_departures(self):
        for text, name in (('*Ngân đứng dậy đi ra bờ hồ hóng gió.* "Mình ra ngoài chút."', "Bờ Hồ"),
                           ('*Ngân quay về ký túc xá.* "Mai gặp."', "Ký Túc Xá")):
            with self.subTest(text=text):
                pack, state = _state()
                _, st = commit_v3_npc_reply(pack, state, [], {"speaker": "kim_ngan", "reaction_action": "reply"}, text)
                loc = st["entities"]["kim_ngan"]["location_id"]
                self.assertEqual(st["locations"][loc]["name"], name)

    def test_subgroup_corner_is_not_a_new_place_and_quotes_do_not_move(self):
        self.assertIsNone(_extract_new_place_name("góc phòng nói nhỏ"))
        self.assertIsNone(_extract_new_place_name("hồi nãy"))
        pack, state = _state()
        r = _turn(pack, state, '"Tí nữa ra quán cà phê đầu ngõ nhé."')
        self.assertEqual(_user_loc(r), "phong_302")

    def test_scale_inference(self):
        cases = {
            ("Nhà Vệ Sinh Của Quán", "đi vào nhà vệ sinh của quán"): "sub_area",
            ("Hành Lang", "bước ra hành lang"): "next_door",
            ("Sảnh A", "xuống sảnh A"): "same_building",
            ("Quán Cà Phê Đầu Ngõ", "đi ra quán cà phê đầu ngõ"): "nearby",
            ("Rạp Phim", "bắt xe buýt ra rạp phim"): "city",
            ("Quê", "bắt xe về quê"): "far",
        }
        for (name, ctx), want in cases.items():
            with self.subTest(name=name):
                self.assertEqual(infer_place_scale(name, ctx), want)


if __name__ == "__main__":
    unittest.main()
