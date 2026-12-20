"""The camera goes where the player's words put it, and stays there until they come back.

Sample university world: the player and Hân are in the canteen, Vy in the club room, Khánh in the library,
Tuấn asleep in the dorm room.
"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from rplab import schemas as rpformat
from rplab.domains import presence
from rplab.pipeline import camera, director_commands, stage1_logic

WORLD = Path(__file__).resolve().parents[2] / "samples" / "dai_hoc_ben_nghe_world.json"
AT = {"user": "can_tin", "han": "can_tin", "vy": "phong_clb", "khanh": "thu_vien", "tuan": "phong_ktx_a"}


def world() -> tuple[dict, dict]:
    pack, _ = rpformat.load_world(json.loads(WORLD.read_text(encoding="utf-8-sig")))
    state = presence.ensure_v3_state(pack, copy.deepcopy(pack.get("state") or rpformat.bootstrap_session(pack)))
    for who, lid in AT.items():
        state["entities"][who]["location_id"] = lid
        state["entities"][who].pop("transit", None)
    room = ["user", "han"]
    state["interaction_frame"] = {"state_id": "public_room", "participants": room, "sub_zone": "main_area", "location_id": "can_tin",
                                  "channel_type": "in_person", "barrier_id": None, "sticky": False}
    state["active_channel"] = {"channel_type": "in_person", "medium": "spoken", "participants": room}
    return pack, state


def place_of(state: dict, who: str = "user") -> str:
    return state["entities"][who]["location_id"]


class WordsDecide(unittest.TestCase):
    """The engine alone, no Logic answer."""

    def _scene(self, text: str, **kwargs) -> dict:
        pack, state = world()
        return camera.decide(pack, state, text, **kwargs)

    def test_a_cut_goes_to_the_place_or_the_person_named(self):
        for text, lid in {
            "*Cắt cảnh sang phòng câu lạc bộ.*": "phong_clb",
            "*Xem Vy đang làm gì đi.*": "phong_clb",
            "*Trong thư viện, chị Khánh đang cắm cúi gõ luận văn.*": "thu_vien",
            "*Trong khi đó, dưới bóng cây ngoài sân trường chỉ còn mấy chiếc lá bay.*": "san_truong",
            "*Tuấn lăn ra giường ngáy khò khò.*": "phong_ktx_a",
            # The building is named; the scene is in the room there that Tuấn is in.
            "*Bên ký túc xá, Tuấn vừa ăn mì vừa coi phim.*": "phong_ktx_a",
        }.items():
            with self.subTest(text):
                scene = self._scene(text)
                self.assertEqual((scene["location_id"], scene["cut"]), (lid, True))

    def test_naming_someone_absent_is_not_a_cut(self):
        for text in (
            "*Tôi gắp miếng trứng qua dĩa của Hân, kể chuyện thằng Tuấn ngủ quên.*",
            "*Hân hỏi tôi sao Vy chưa tới.*",
            "*Vy gọi điện, giọng gấp gáp hỏi tôi đang ở đâu.*",
            "*Tôi lật cuốn vở chị Khánh cho mượn, chữ đẹp thật.*",
            "*Chắc giờ này Tuấn còn ngủ.*",
            '"Vy đang ở phòng câu lạc bộ đó."',
        ):
            with self.subTest(text):
                self.assertFalse(self._scene(text)["cut"])

    def test_a_cut_holds_until_the_player_is_back_in_the_text(self):
        pack, state = world()
        camera.decide(pack, state, "*Cắt cảnh sang thư viện.*")
        self.assertTrue(camera.decide(pack, state, "*Tiếng lật sách sột soạt.*")["cut"])
        self.assertEqual(camera.current(state), "thu_vien")
        self.assertFalse(camera.decide(pack, state, "*Tôi húp nốt ly nước mía.*")["cut"])
        self.assertNotIn("camera", state)

    def test_an_order_brings_it_back(self):
        pack, state = world()
        camera.point(state, "thu_vien")
        self.assertFalse(camera.decide(pack, state, "*Quay lại chỗ tôi.*")["cut"])
        self.assertNotIn("camera", state)

    def test_a_text_or_a_call_stays_with_the_player(self):
        self.assertFalse(self._scene('"Tới chưa Vy?"', in_room=False, logic="phong_clb")["cut"])


class LogicIsChecked(unittest.TestCase):
    def test_logic_decides_when_the_wording_leaves_room(self):
        pack, state = world()
        scene = camera.decide(pack, state, "*Sách vở của Khánh bày kín bàn.*", logic="thu_vien")
        self.assertEqual((scene["location_id"], scene["by"]), ("thu_vien", "logic"))

    def test_a_place_the_player_did_not_mention_is_refused(self):
        for answer in ("ho_sen", "khong_co", 7, None):
            with self.subTest(answer):
                pack, state = world()
                self.assertFalse(camera.decide(pack, state, "*Trời bỗng đổ mưa.*", logic=answer)["cut"])

    def test_plain_wording_beats_a_wrong_answer(self):
        pack, state = world()
        self.assertTrue(camera.decide(pack, state, "*Cắt cảnh sang thư viện.*", logic="can_tin")["cut"])


class CameraState(unittest.TestCase):
    def test_the_players_own_place_is_no_cut(self):
        _, state = world()
        camera.point(state, "thu_vien")
        state["entities"]["user"]["location_id"] = "thu_vien"  # the player walked into the scene
        self.assertIsNone(camera.current(state))
        camera.point(state, "thu_vien")
        self.assertNotIn("camera", state)

    def test_unknown_or_broken_values_are_ignored(self):
        _, state = world()
        for value in ("thu_vien", {"location_id": "mat_trang"}, {"location_id": ["thu_vien"]}, None):
            state["camera"] = value
            self.assertIsNone(camera.current(state))


class Turn(unittest.TestCase):
    """Stage 1 with a canned Logic answer."""

    def _run(self, text: str, answer: dict) -> dict:
        pack, state = world()
        base = {"delivery_state": "public_room", "target_ids": [], "location_updates": [], "responder_trigger": "open_group_prompt"}
        return stage1_logic.run_stage1(pack, state, [], text, extract_fn=lambda s, u: ({**base, **answer}, 0.0))

    def test_a_cut_order_does_not_move_the_player(self):
        # Logic often files "cắt cảnh sang X" as the player walking to X.
        res = self._run("*Cắt cảnh sang thư viện.*", {
            "camera": "thu_vien", "move_to": "thu_vien",
            "location_updates": [{"actor_id": "user", "phase": "arrived", "to_location_id": "thu_vien", "evidence_segments": ["s1"]}]})
        self.assertEqual(place_of(res["state"]), "can_tin")
        self.assertEqual(res["scene_location_id"], "thu_vien")
        self.assertEqual([c for c in res["events"][-1]["witnesses"] if c != "user"], ["khanh"])

    def test_people_around_the_player_do_not_take_in_the_other_scene(self):
        res = self._run("*Tôi gục xuống bàn.* *Trong thư viện, chị Khánh đang gõ luận văn.*", {"camera": "thu_vien"})
        first, last = res["events"][0], res["events"][-1]
        self.assertIn("han", first["witnesses"])
        self.assertNotIn("khanh", first["witnesses"])
        self.assertIn("khanh", last["witnesses"])
        self.assertNotIn("han", last["witnesses"])

    def test_the_right_place_filed_as_left_unspecified_is_still_the_destination(self):
        # The self-hosted Gemma gave the right id next to "left_unspecified" again and again.
        res = self._run("*Tôi ra hồ sen ngồi hóng mát.*", {
            "move_to": "ho_sen",
            "location_updates": [{"actor_id": "user", "phase": "left_unspecified", "to_location_id": "ho_sen", "evidence_segments": ["s1"]}]})
        self.assertEqual(place_of(res["state"]), "ho_sen")

    def test_the_place_the_sentence_names_beats_the_wrong_id(self):
        res = self._run("*Tôi vào thư viện tìm chị Khánh.*", {
            "move_to": "ho_sen",
            "location_updates": [{"actor_id": "user", "phase": "arrived", "to_location_id": "ho_sen", "evidence_segments": ["s1"]}]})
        self.assertEqual(place_of(res["state"]), "thu_vien")

    def test_logic_is_told_where_the_scene_is(self):
        pack, state = world()
        camera.point(state, "thu_vien")
        seen = {}

        def logic(_system, user):
            seen.update(json.loads(user) if isinstance(user, str) else user)
            return {"delivery_state": "public_room", "target_ids": []}, 0.0

        stage1_logic.run_stage1(pack, state, [], "*Mưa rơi.*", extract_fn=logic)
        self.assertEqual((seen["user_location"], seen["camera_location"]), ("can_tin", "thu_vien"))
        known = seen["known_locations"]
        self.assertEqual(next(iter(known)), "can_tin")  # nearest first
        self.assertEqual(known["phong_ktx_a"]["inside"], "ktx_a")
        self.assertEqual(sorted(v["min"] for v in known.values()), [v["min"] for v in known.values()])


class GotoCommand(unittest.TestCase):
    def _parse(self, command: str) -> dict:
        pack, state = world()
        return director_commands.parse_director_command(command, pack, state)

    def test_goto_takes_a_place_or_a_person(self):
        for command, lid in {"/goto thư viện": "thu_vien", "/goto thu_vien": "thu_vien", "/goto @Vy": "phong_clb", "/goto": None}.items():
            with self.subTest(command):
                act = self._parse(command)
                self.assertEqual((act["action"], act["location_id"]), ("camera", lid))

    def test_goto_nowhere_is_refused(self):
        with self.assertRaises(ValueError):
            self._parse("/goto sao Hỏa")


if __name__ == "__main__":
    unittest.main()
