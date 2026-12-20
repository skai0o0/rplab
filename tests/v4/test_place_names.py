"""What the player calls a place ("phòng Ánh", "xuống lầu", "quán cô Năm") finds the right one on the map."""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from rplab import schemas as rpformat
from rplab.domains import location_tracker, places, pools, presence, spatial
from rplab.schemas import verify


SAMPLE = json.loads((Path(__file__).resolve().parents[2] / "samples" / "dai_hoc_ben_nghe_world.json").read_text(encoding="utf-8-sig"))


def _char(cid: str, name: str, *aliases: str) -> dict:
    card = copy.deepcopy(SAMPLE["characters"]["vy"])  # a complete card; only who it is matters here
    return {**card, "id": cid, "meta": {**card["meta"], "name": name, "aliases": list(aliases)}}


def _door(to: str, barrier: str = "door_ajar") -> dict:
    return {"to": to, "travel_min": 1, "barrier": barrier}


HOMESTAY = {
    "format": "world-v2", "id": "homestay", "meta": {"name": "Homestay"},
    "user": {"name": "Nem"}, "cast": [{"char_id": c, "start_location": "phong_khach"} for c in ("ngoc_anh", "minh_thu", "hien")],
    "characters": {
        "ngoc_anh": _char("ngoc_anh", "Lê Ngọc Ánh", "Ánh"), "minh_thu": _char("minh_thu", "Trần Minh Thư", "Thư"), "hien": _char("hien", "Phạm Minh Hiển", "Hiển"),
    },
    "locations": {
        "pho_bien": {"name": "Khu phố biển"},
        "homestay": {"name": "Homestay Sóng Đêm", "parent": "pho_bien", "travel_min": 3},
        "hanh_lang": {"name": "Hành lang lầu 1", "parent": "homestay", "travel_min": 1,
                      "adjacent": [_door("phong_don"), _door("phong_nu"), _door("phong_khach", "open_air")]},
        "phong_don": {"name": "Phòng đơn của Nem", "parent": "hanh_lang", "travel_min": 1, "adjacent": [_door("phong_nu", "thin_wall")]},
        "phong_nu": {"name": "Phòng của Ngọc Ánh & Minh Thư", "parent": "hanh_lang", "travel_min": 1},
        "phong_khach": {"name": "Phòng khách & bếp tầng trệt", "parent": "homestay", "travel_min": 1},
        "san_thuong": {"name": "Sân thượng ngắm biển", "parent": "homestay", "travel_min": 2},
        "bai_bien": {"name": "Bãi biển Bãi Xanh", "parent": "pho_bien", "travel_min": 4, "routes": [{"to": "homestay", "travel_min": 5}]},
        "quan_nhau": {"name": "Quán hải sản 79", "parent": "pho_bien", "travel_min": 6, "aliases": ["quán cô Năm"],
                      "routes": [{"to": "bai_bien", "travel_min": 2}]},
    },
}


def world() -> tuple[dict, dict]:
    pack, _ = rpformat.load_world(copy.deepcopy(HOMESTAY))
    state = presence.ensure_v3_state(pack, rpformat.bootstrap_session(pack))
    for who, lid in {"user": "phong_don", "ngoc_anh": "phong_nu", "minh_thu": "phong_khach", "hien": "bai_bien"}.items():
        state["entities"][who]["location_id"] = lid
    return pack, state


class PlaceNames(unittest.TestCase):
    def setUp(self):
        self.pack, self.state = world()
        self.locations = self.state["locations"]

    def _find(self, phrase: str, here: str = "phong_don", verb: str = "") -> str | None:
        return places.resolve_location_mention(self.locations, phrase, pack=self.pack, actor="user", here=here, verb=verb)

    def test_everyday_names(self):
        for phrase, lid in {
            "quán cô Năm": "quan_nhau",  # an alias
            "biển": "bai_bien",
            "phòng Ánh": "phong_nu",  # read from the name: "Phòng của Ngọc Ánh & Minh Thư"
            "phòng Thư": "phong_nu",
            "bếp": "phong_khach",  # a part of a combined name
            "sân thượng hóng gió": "san_thuong",
        }.items():
            with self.subTest(phrase):
                self.assertEqual(self._find(phrase), lid)

    def test_directions_start_from_where_the_mover_stands(self):
        self.assertEqual(self._find("phòng bên cạnh"), "phong_nu")
        self.assertEqual(self._find("lầu", verb="xuống"), "phong_khach")
        self.assertEqual(self._find("phòng mình", here="bai_bien", verb="về"), "phong_don")
        self.assertEqual(self._find("phòng", here="bai_bien", verb="về"), "phong_don")

    def test_a_bare_noun_names_nothing(self):
        for phrase in ("phòng", "quán", "sao Hỏa"):
            with self.subTest(phrase):
                self.assertIsNone(self._find(phrase))

    def test_accents_tell_words_apart(self):
        locations = {"phong_truong": {"name": "Phòng Hiệu trưởng"}, "cho": {"name": "Chợ đêm"}}
        self.assertIsNone(places.resolve_location_mention(locations, "trường"))
        self.assertEqual(places.resolve_location_mention(locations, "chợ mua trái cây"), "cho")

    def test_owners_and_floors_come_from_the_world_or_from_its_wording(self):
        self.assertEqual(places.owners(self.pack, self.locations["phong_don"]), ["user"])
        self.assertEqual(places.owners(self.pack, {"name": "Căn 1203", "owners": ["hien", "nobody"]}), ["hien"])
        faculty = {"name": "Tòa nhà X", "desc": "Văn phòng của Hiển"}
        self.assertEqual(places.owners(self.pack, faculty), [])  # a description only counts for a room or a home
        self.assertEqual(places.level(self.locations, "phong_don"), 1)  # the corridor's floor
        self.assertEqual(places.level(self.locations, "phong_khach"), 0)
        self.assertEqual(places.level(self.locations, "san_thuong"), places.ROOF_LEVEL)

    def test_someones_place_is_where_they_are_now(self):
        self.assertEqual(location_tracker.known_destination(self.pack, self.state, "chỗ Hiển", actor="user"), "bai_bien")


class NetworkTravel(unittest.TestCase):
    def test_links_shorten_the_walk_through_the_tree(self):
        _, state = world()
        minutes = spatial.travel_times(state["locations"], "bai_bien")
        self.assertEqual(minutes["quan_nhau"], 2)  # by the route, not 4 + 6 through the town
        bare = {lid: {**n, "adjacent": [], "routes": []} for lid, n in state["locations"].items()}
        self.assertGreater(spatial.travel_times(bare, "bai_bien")["quan_nhau"], 2)


class WorldFile(unittest.TestCase):
    def test_names_owners_and_floors_survive_loading(self):
        raw = copy.deepcopy(HOMESTAY)
        raw["locations"]["phong_khach"] |= {"aliases": ["phòng chung", " ", "phòng chung"], "owners": ["hien"], "level": 0}
        pack, _ = rpformat.load_world(raw)
        state = presence.ensure_v3_state(pack, rpformat.bootstrap_session(pack))
        for node in (pack["locations"]["phong_khach"], state["locations"]["phong_khach"]):
            self.assertEqual((node["aliases"], node["owners"], node["level"]), (["phòng chung"], ["hien"], 0))
        self.assertNotIn("aliases", state["locations"]["homestay"])

    def test_an_owner_who_does_not_exist_is_reported(self):
        raw = copy.deepcopy(HOMESTAY)
        raw["locations"]["phong_khach"]["owners"] = ["ai_do", "user", "hien"]
        found = [e for e in verify.verify_world(raw)["issues"] if e["code"] == "loc_owner_missing"]
        self.assertEqual(len(found), 1, found)

    def test_barrier_names_from_the_old_editor_still_work(self):
        _, state = world()
        link = next(e for e in state["locations"]["phong_don"]["adjacent"] if e["to"] == "phong_nu")
        self.assertIn(link["barrier"], pools.BARRIER_POOL)
        self.assertEqual(pools.barrier_id("open"), "open_air")
        self.assertIsNone(pools.barrier_id("invalid_wall"))
        self.assertIsNone(pools.barrier_id(["open"]))


if __name__ == "__main__":
    unittest.main()
