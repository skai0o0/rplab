"""The 0ms xưng hô check and the small pronoun-fix request.

`fixtures/pronoun_slip_cases.json` holds every reply the VPS sent to the old full "sửa phẫu thuật"
rewrite (2026-12-03 → 12-15), reduced to what the writer saw that turn: speaker, the pairs its prompt
carried, who stood where, the turn's focus. The old check held every quoted line to the focus pair, so
each of them was flagged; all of them were said to someone else, talked about a third person ("bà
Ngân", "bà ấy", "cậu ta"), used a noun ("tú bà", "đàn bà"), addressed a group ("hai bà ông") or were
texts to the right person. Case #0 mixes "tui" into tao-mày talk, which is the same casual register.
"""
import json
import os
import unittest
from unittest.mock import patch

from rplab.domains.pronoun_slip import find_pronoun_slip, split_utterances
from rplab.domains.pronouns import strip_non_address
from rplab.pipeline import judge
from rplab.pipeline import writer as turn_writer

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "pronoun_slip_cases.json")


def _pack(chars, user_gender="nam"):
    return {
        "user": {"name": "Nem", "gender": user_gender},
        "characters": {cid: {"meta": {"name": name, "gender": g}} for cid, (name, g) in chars.items()},
        "cast": [{"char_id": cid} for cid in chars],
    }


def _state(speaker, edges, here, channel=None):
    return {
        "entities": {k: {"location_id": loc} for k, loc in here.items()},
        "locations": {},
        "active_channel": channel or {"channel_type": "in_person", "participants": [k for k in here if k != speaker]},
        "relationships": {"edges": {speaker: {
            t: {"tag": "bạn", "level": 70, "default": {"self": s, "call": c}} for t, (s, c) in edges.items()
        }}},
        "tension": 1, "scene_vibe": "calm",
    }


CHARS = {
    "anh": ("Dương Ngọc Ánh", "nu"),
    "thu": ("Nguyễn Võ Minh Thư", "nu"),
    "binh": ("Nguyễn Thanh Bình", "nam"),
    "ngan": ("Mai Nguyễn Kim Ngân", "nu"),
}


class RealCasesTest(unittest.TestCase):
    def test_every_vps_rewrite_case_matches_its_verdict(self):
        cases = json.load(open(FIXTURES, encoding="utf-8"))
        self.assertEqual(len(cases), 18)
        for fx in cases:
            with self.subTest(case=fx["case"]):
                got = judge.detect_pronoun_slip(
                    fx["draft"], fx["pack"], fx["state"], fx["speaker"], fx["participants"], fx["focus_id"],
                )
                self.assertEqual(got and got["slipped"], fx["expect_slip"], got)


class FindsListenerTest(unittest.TestCase):
    def setUp(self):
        self.pack = _pack(CHARS)

    def _bbq(self):
        # Ánh at the grill with Nem and Thư: tui-ông with Nem, tui-bà with Thư.
        return _state("anh", {"user": ("tui", "ông"), "thu": ("tui", "bà")}, {"anh": "bbq", "thu": "bbq", "user": "bbq"})

    def test_line_after_narration_turns_to_nem_is_held_to_nems_pair(self):
        draft = '*Ngước lên nhìn Nem.*\n\n"Ông tới đúng lúc ghê, vô phụ tụi tui một tay coi."'
        self.assertIsNone(find_pronoun_slip(draft, self.pack, self._bbq(), "anh", ["user", "thu"], "thu"))

    def test_line_that_talks_about_the_focus_is_for_someone_else(self):
        draft = '"Ừa, tui với bà Thư đang chuẩn bị nè. Ông tới đúng lúc đó."'
        self.assertIsNone(find_pronoun_slip(draft, self.pack, self._bbq(), "anh", ["user", "thu"], "thu"))

    def test_register_slip_to_the_named_listener_is_caught(self):
        draft = '*Quay sang Thư.* "Thư ơi, tôi nói cậu nghe nè."'
        slip = find_pronoun_slip(draft, self.pack, self._bbq(), "anh", ["user", "thu"], "user")
        self.assertIsNotNone(slip)
        self.assertEqual(slip["slipped"], "tôi")
        self.assertEqual(slip["rules"][0]["target_name"], "Nguyễn Võ Minh Thư")
        self.assertEqual((slip["self"], slip["call"]), ("tui", "bà"))

    def test_generic_drift_to_the_focus_is_caught(self):
        st = _state("anh", {"user": ("tao", "mày")}, {"anh": "room", "user": "room"})
        slip = find_pronoun_slip('"Tôi đã nói rồi, cậu đừng có làm vậy nữa."', self.pack, st, "anh", ["user"], "user")
        self.assertEqual(slip["slipped"], "tôi")
        self.assertIsNone(find_pronoun_slip('"Tui nói rồi, mày đừng làm vậy nữa."', self.pack, st, "anh", ["user"], "user"))

    def test_dm_turn_bystander_without_a_pair_is_not_judged(self):
        # Ánh texts Nem (tao-mày) while sitting with Bình, whose pair the prompt never carried.
        st = _state(
            "anh", {"user": ("tao", "mày")}, {"anh": "p302", "binh": "p302", "user": "hall"},
            channel={"channel_type": "dm_text", "participants": ["user", "anh"]},
        )
        draft = '> m bị khùng r\n> t ra liền\n\n*Ánh quay sang nhìn Bình.*\n\n"Bình đợi tớ xíu nha, tớ đi vệ sinh tí."'
        self.assertIsNone(find_pronoun_slip(draft, self.pack, st, "anh", ["user"], "user"))
        # A spoken line with no hint who hears it may be for Bình: also let through.
        self.assertIsNone(find_pronoun_slip('"Tớ đi vệ sinh tí."', self.pack, st, "anh", ["user"], "user"))

    def test_message_line_is_held_to_the_chat_partner(self):
        st = _state(
            "ngan", {"user": ("tôi", "cậu")}, {"ngan": "p302", "binh": "p302", "user": "hall"},
            channel={"channel_type": "dm_text", "participants": ["user", "ngan"]},
        )
        ok = '*Cô nhắn cho Nem.*\n> Tôi đang làm đúng như cậu muốn.\n> Cậu ta sắp xong rồi.'
        self.assertIsNone(find_pronoun_slip(ok, self.pack, st, "ngan", ["user"], "user"))
        bad = '*Cô nhắn cho Nem.*\n> Tui tới liền nè ông.'
        self.assertEqual(find_pronoun_slip(bad, self.pack, st, "ngan", ["user"], "user")["slipped"], "tui")

    def test_utterances_keep_order_and_kind(self):
        got = split_utterances('*a* "một" *b*\n> hai\n"ba"')
        self.assertEqual([(k, t) for k, t, _ in got], [("speech", "một"), ("text", "hai"), ("speech", "ba")])


class StripNonAddressTest(unittest.TestCase):
    def test_drops_words_that_do_not_address_the_listener(self):
        for line in (
            "lát về mà bị bà ấy túm được",
            "cậu ta sắp xong rồi",
            "sao bà Ngân lại ở trong này",
            "làm 'tú bà' cả đời",
            "hạng đàn bà dơ bẩn",
            "xem hai bà ông học tới đâu",
            "mặt mày biến sắc",
            "hở ra là cái ông này làm tới",
        ):
            with self.subTest(line=line):
                left = strip_non_address(line, ["Ngân"]).lower().split()
                self.assertFalse({"ông", "bà", "cậu", "mày"} & set(left), left)

    def test_keeps_direct_address(self):
        self.assertIn("ông", strip_non_address("Ông tới đúng lúc ghê").lower())


class OnlyPronounsChangedTest(unittest.TestCase):
    def test_pronoun_swaps_pass_and_rewording_fails(self):
        from rplab.domains.pronoun_slip import only_pronouns_changed
        src = '*Linh cười.* "Tui biết rồi mà ông, ngồi xuống đi."'
        self.assertTrue(only_pronouns_changed(src, '*Linh cười.* "Em biết rồi mà anh, ngồi xuống đi."'))
        self.assertFalse(only_pronouns_changed(src, '*Linh cười.* "Em hiểu rồi mà anh, ngồi đi."'))
        self.assertFalse(only_pronouns_changed(src, ""))


class PronounFixRequestTest(unittest.TestCase):
    def test_request_carries_only_the_reply_and_the_rules(self):
        slip = {
            "slipped": "tôi", "utterance": "Thư ơi, tôi nói cậu nghe nè.",
            "rules": [{"target_id": "thu", "target_name": "Minh Thư", "self": "tui", "call": "bà"}],
        }
        msgs = judge.pronoun_fix_messages('*Quay sang Thư.* "Thư ơi, tôi nói cậu nghe nè."', "Ánh", slip=slip)
        self.assertEqual([m["role"] for m in msgs], ["system", "user"])
        self.assertIn('Với Minh Thư: xưng "tui", gọi "bà"', msgs[0]["content"])
        self.assertIn("Thư ơi, tôi nói cậu nghe nè.", msgs[0]["content"])
        self.assertEqual(msgs[1]["content"], '*Quay sang Thư.* "Thư ơi, tôi nói cậu nghe nè."')

    def test_no_rule_means_no_request(self):
        self.assertIsNone(judge.pronoun_fix_messages("x", "Ánh"))


class WriterPronounFixTest(unittest.TestCase):
    def _turn(self, fixed_reply):
        pack = {
            "format": "world-v2",
            "user": {"name": "Nem", "gender": "nam"},
            "cast": [{"char_id": "linh"}],
            "characters": {"linh": {"meta": {"name": "Linh", "gender": "nu", "age": 20}, "voice": {}, "core": {"one_liner": ""}}},
        }
        state = {
            "entities": {"linh": {"location_id": "room"}, "user": {"location_id": "room"}},
            "active_channel": {"channel_type": "in_person", "participants": ["user", "linh"]}, "scene_vibe": "relaxed",
            "relationships": {"edges": {"linh": {"user": {"default": {"self": "em", "call": "anh"}, "lock": "manual"}}}},
        }
        history = [{"turn_id": 1, "speaker": "user", "content": "Chào Linh"}]
        dec = {"speaker": "linh", "speaker_name": "Linh", "scene_vibe": "relaxed"}
        opts = {"provider": "openrouter", "model": "google/gemma-4-31b-it", "reasoning": "high",
                "fallback_enabled": False, "max_tokens": 3000}
        scene_msgs = [{"role": "system", "content": "WORLD " * 500}, {"role": "user", "content": "Chào Linh"}]
        calls, events = [], []
        draft = '*Linh cười.* "Tui biết rồi mà ông, ngồi xuống đi."'

        def gen(msgs, o):
            calls.append((msgs, o))
            yield {"type": "content", "text": draft if len(calls) == 1 else fixed_reply}
            yield {"type": "usage", "prompt_tokens": 5000 if len(calls) == 1 else 300, "completion_tokens": 80, "cost": 0.001}

        res = turn_writer.render_turn(
            "or-key", pack, state, history, dec, "user", opts, gen,
            scene_msgs, [], False, {"openai": gen, "gemini": gen}, events.append,
        )
        return res, calls, events

    def test_slip_is_fixed_by_a_small_request_without_reasoning(self):
        res, calls, _ = self._turn('*Linh cười.* "Em biết rồi mà anh, ngồi xuống đi."')
        self.assertEqual(len(calls), 2)
        fix_msgs, fix_opts = calls[1]
        self.assertEqual([m["role"] for m in fix_msgs], ["system", "user"])
        self.assertNotIn("WORLD", fix_msgs[0]["content"] + fix_msgs[1]["content"])
        self.assertEqual(fix_opts["reasoning"], "off")
        self.assertEqual(fix_opts["max_tokens"], 3000)
        self.assertEqual(res["text"], '*Linh cười.* "Em biết rồi mà anh, ngồi xuống đi."')
        self.assertEqual(res["usage"]["prompt_tokens"], 5300)

    def test_fix_that_rewrites_the_reply_is_discarded(self):
        res, calls, events = self._turn("Một đoạn hoàn toàn khác, viết lại từ đầu, không còn gì của bản gốc cả.")
        self.assertEqual(len(calls), 2)
        self.assertEqual(res["text"], '*Linh cười.* "Tui biết rồi mà ông, ngồi xuống đi."')
        self.assertTrue(any("giữ bản gốc" in (e.get("text") or "") for e in events))


if __name__ == "__main__":
    unittest.main()
