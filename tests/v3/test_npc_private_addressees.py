"""A character's whisper, call or text goes to the person the line names, not to the player by default."""
import unittest

from rplab.domains import presence
from rplab.epistemic import continuity
from rplab.epistemic.projection import build_npc_reply_events
from rplab.pipeline import v3_pipeline
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH = "duong_ngoc_anh"
NGAN = "kim_ngan"
BINH = "nguyen_thanh_binh"
HIEN = "nguyen_minh_hien"
ROOM = [ANH, NGAN, BINH]


def _public(pack, state):
    return continuity.get_active_frame(pack, state)


class NpcPrivateAddressees(unittest.TestCase):
    def setUp(self):
        self.pack = make_k25_pack()
        self.state = presence.ensure_v3_state(self.pack, {"simulation_enabled": True})

    def event(self, speaker, text, frame=None):
        evs = build_npc_reply_events(self.pack, self.state, speaker, text, frame or _public(self.pack, self.state))
        self.assertEqual(len(evs), 1, evs)
        return evs[0]

    def test_whisper_goes_to_the_person_named(self):
        for text, to in [
            ('*Ngân ghé tai Bình thì thầm* "Đừng nói với Nem chuyện đó nha."', BINH),
            ('*Ngân liếc Nem một cái rồi ghé sát Bình, nói nhỏ* "Ông đừng kể."', BINH),
            ('*Ngân kéo Bình ra góc, thì thầm* "Tối nay nhé."', BINH),
            ('*Ngân nói nhỏ* "Bình này, tối nay nhé."', BINH),
            ('*Ngân thì thầm chuyện của Bình với Ánh* "Nó biết rồi."', ANH),
            ('*Ngân nói nhỏ đủ cho Nem nghe* "Bí mật đó."', "user"),
            ('*Ngân nói nhỏ* "Đừng nói với ai nha Nem."', "user"),
        ]:
            with self.subTest(text=text):
                ev = self.event(NGAN, text)
                self.assertEqual(ev["delivery_state"], "private_whisper")
                self.assertEqual(ev["target_ids"], [to])
                self.assertEqual(ev["witnesses"], [NGAN, to])
                self.assertEqual(set(ev["observers"]), ({"user", *ROOM} - {NGAN, to}))

    def test_whisper_naming_no_one_goes_to_the_player_beside(self):
        ev = self.event(NGAN, '*Ngân thì thầm* "Bí mật nha."')
        self.assertEqual(ev["witnesses"], [NGAN, "user"])

    def test_whisper_to_two_people_is_a_small_group(self):
        ev = self.event(NGAN, '*Ngân thì thầm với Bình và Ánh* "Tối nay họp riêng."')
        self.assertEqual(ev["delivery_state"], "subgroup_aside")
        self.assertEqual(ev["witnesses"], [NGAN, BINH, ANH])
        self.assertEqual(ev["observers"], ["user"])

    def test_call_and_text_reach_the_other_character(self):
        call = self.event(NGAN, '*Ngân rút điện thoại gọi điện cho Hiển* "Alo, ông đang đâu?"')
        self.assertEqual((call["delivery_state"], call["witnesses"]), ("voice_call", [NGAN, HIEN]))
        self.assertIn("user", call["observers"])
        # Glancing at the player before texting someone else does not make the player the recipient.
        dm = self.event(NGAN, '*Ngân liếc Nem rồi cầm điện thoại nhắn tin cho Hiển* "Về chưa?"')
        self.assertEqual((dm["delivery_state"], dm["witnesses"]), ("remote_dm", [NGAN, HIEN]))

    def test_own_loudspeaker_is_heard_by_the_room_and_the_other_end(self):
        ev = self.event(NGAN, '*Ngân bật loa ngoài gọi cho Hiển* "Nói to lên coi."')
        self.assertEqual(ev["delivery_state"], "speakerphone_call")
        self.assertEqual(set(ev["witnesses"]), {NGAN, HIEN, "user", ANH, BINH})

    def test_someone_outside_the_players_whisper_speaks_to_the_room(self):
        self.state["interaction_frame"] = {
            "state_id": "private_whisper", "participants": ["user", BINH], "location_id": "phong_302",
            "channel_type": "in_person", "sub_zone": "main_area", "sticky": True,
        }
        frame = continuity.get_active_frame(self.pack, self.state)
        ev = self.event(NGAN, '*Ngân đặt ly nước xuống* "Hai người nói gì đó?"', frame)
        self.assertEqual(ev["delivery_state"], "public_room")
        self.assertIn("user", ev["witnesses"])
        # Bình, who is in it, still answers the player in private.
        ev = self.event(BINH, '"Không có gì đâu."', frame)
        self.assertEqual((ev["delivery_state"], ev["witnesses"]), ("private_whisper", [BINH, "user"]))


class NpcSideConversation(unittest.TestCase):
    """Across bubbles: the answer to a whisper between two characters goes back to them."""

    def setUp(self):
        self.pack = make_k25_pack()
        self.state = presence.ensure_v3_state(self.pack, {"simulation_enabled": True})
        self.history = [{"turn_id": 1, "speaker": "user", "content": '"Mọi người ăn gì chưa?"'}]

    def say(self, speaker, text):
        turn, self.state = v3_pipeline.commit_v3_npc_reply(
            self.pack, self.state, self.history, {"speaker": speaker}, text, chain_max=0,
        )
        self.history.append(turn)
        return turn["events"][-1]

    def test_reply_to_a_whisper_stays_between_them(self):
        self.say(NGAN, '*Ngân ghé tai Bình thì thầm* "Lát ra căn tin, có chuyện."')
        self.assertEqual(self.state["side_scenes"][0]["participants"], [NGAN, BINH])
        self.assertEqual(self.state["interaction_frame"]["state_id"], "public_room")

        ev = self.say(BINH, '*Bình gật đầu, nói nhỏ lại* "Ừ, chuyện gì vậy?"')
        self.assertEqual(ev["witnesses"], [BINH, NGAN])
        ev = self.say(NGAN, '"Chuyện tiền quỹ lớp."')
        self.assertEqual(ev["witnesses"], [NGAN, BINH])
        self.assertIn("user", ev["observers"])

        # Bình turns to the room out loud: the side conversation is over.
        ev = self.say(BINH, '*Bình đứng dậy, cười lớn* "Thôi đi ăn đi mọi người!"')
        self.assertEqual(ev["delivery_state"], "public_room")
        self.assertIn("user", ev["witnesses"])
        self.assertNotIn("side_scenes", self.state)


if __name__ == "__main__":
    unittest.main()
