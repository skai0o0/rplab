"""Open threads: plans, promises and lies a character set up stay in the Writer prompt until finished.

Also: the scene mood belongs to the place where the director read it.
"""

import unittest

from rplab.epistemic import atoms as atom_lib

ANH, THU = "duong_ngoc_anh", "kim_ngan"


def _clock(h, m):
    return {"mode": "calendar", "year": 2026, "month": 7, "day": 10, "hour": h, "minute": m}


def _atom(kind, summary, tid, witnesses, clock=None, **extra):
    return {"turn_id": tid, "source_hash": f"h{tid}", "event_idx": 0, "kind": kind, "summary": summary,
            "importance": 3, "witnesses": witnesses, "clock": clock or _clock(17, 40), **extra}


LIE = _atom("deception", "Ngân nói với Ánh rằng cô lên phòng lấy loa kéo.", 13, ["user", ANH, THU],
            misled=[ANH], truth="Ngân lên phòng với Nem để quan hệ.")
PLAN = _atom("plan", "Nem hẹn tối nay ra phố pub.", 12, ["user", THU])


class OpenThreadsTest(unittest.TestCase):
    def test_only_witnesses_see_a_thread(self):
        self.assertEqual(atom_lib.open_threads([LIE, PLAN], [THU], _clock(17, 55)), [LIE, PLAN])
        self.assertEqual(atom_lib.open_threads([LIE, PLAN], [ANH], _clock(17, 55)), [LIE])
        self.assertEqual(atom_lib.open_threads([LIE, PLAN], ["nguyen_minh_hien"], _clock(17, 55)), [])

    def test_closed_old_and_trivial_threads_drop_out(self):
        closure = {"kind": "closure", "closes": [atom_lib.thread_key(LIE)], "summary": "", "witnesses": [ANH]}
        self.assertEqual(atom_lib.open_threads([LIE, PLAN, closure], [THU], _clock(17, 55)), [PLAN])
        # A plan is open for 3 game hours, a lie for 12.
        self.assertEqual(atom_lib.open_threads([LIE, PLAN], [THU], _clock(21, 0)), [LIE])
        trivial = _atom("plan", "Thư nói mười lăm phút nữa lên lửa.", 5, ["user", THU], importance=1)
        self.assertEqual(atom_lib.open_threads([trivial], [THU], _clock(17, 45)), [])
        self.assertEqual(atom_lib.open_threads([LIE], [THU], _clock(17, 55), current_turn=13 + 41), [])

    def test_a_fooled_character_never_sees_the_truth(self):
        name = {ANH: "Ánh", THU: "Ngân"}.get
        for_anh = atom_lib.thread_line(LIE, ANH, name)
        self.assertIn("lấy loa kéo", for_anh)
        self.assertNotIn("quan hệ", for_anh)
        self.assertNotIn("nói dối", for_anh)
        for_thu = atom_lib.thread_line(LIE, THU, name)
        self.assertIn("[lời nói dối · lượt #13]", for_thu)
        self.assertIn("Sự thật: Ngân lên phòng với Nem", for_thu)
        self.assertIn("(Ánh vẫn tin.)", for_thu)

    def test_atomizer_output_is_validated(self):
        unit = {"turn_id": 13, "source_hash": "h13", "event_idx": 0, "speaker": THU,
                "text": "Ánh ơi, tui lên phòng xách cái loa kéo xuống nha!", "witnesses": ["user", ANH, THU]}
        raw = {"atoms": [{"unit": 0, "kind": "deception", "actor": THU, "summary": "Ngân nói lên phòng lấy loa.",
                          "evidence": "xách cái loa kéo", "misled": [ANH, THU, "nguyen_minh_hien"], "truth": "Đi với Nem."}],
               "closed": [{"thread": 0, "unit": 0}, {"thread": 5, "unit": 0}]}
        pack = {"user": {"name": "Nem"}, "characters": {ANH: {"meta": {"name": "Ánh"}}, THU: {"meta": {"name": "Ngân"}}}}
        atoms = atom_lib.validate_atoms(pack, raw, [unit])
        self.assertEqual(atoms[0]["misled"], [ANH])  # the speaker and absent people cannot be fooled
        self.assertEqual(atoms[0]["truth"], "Đi với Nem.")
        closures = atom_lib.validate_closures(raw, [PLAN], [unit])
        self.assertEqual([c["closes"] for c in closures], [[atom_lib.thread_key(PLAN)]])
        self.assertEqual(closures[0]["turn_id"], 13)
        # Nobody in the unit knew the thread: it cannot be closed there.
        stranger = {**unit, "witnesses": ["nguyen_minh_hien"]}
        self.assertEqual(atom_lib.validate_closures(raw, [PLAN], [stranger]), [])


class ThreadsInWriterPromptTest(unittest.TestCase):
    def test_block_reaches_zone4_in_the_default_layout(self):
        from rplab.domains import presence
        from rplab.pipeline import compiler, v3_pipeline
        from tests.v3.test_continuity_and_k25 import make_k25_pack

        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        state["clock"] = _clock(17, 55)
        history = [{"turn_id": 14, "speaker": "user", "content": "*Ngân xuống bếp với Ánh.*", "witnesses": ["user", ANH, THU]}]
        dec = {"speaker": THU, "speaker_name": "Kim Ngân", "reaction_toward": ANH}
        sections = v3_pipeline.build_v3_context_sections(pack, state, history, dec, atoms=[LIE])
        self.assertIn("[MẠCH TRUYỆN ĐANG MỞ — điều Kim Ngân biết, chưa xong]", sections["threads_block"])
        z4 = compiler.compile_context_4zones(pack, state, history, dec, v3_pack=sections)[2]["content"]
        self.assertIn("Sự thật: Ngân lên phòng với Nem", z4)


class SceneVibeFollowsPlaceTest(unittest.TestCase):
    def test_mood_stays_where_it_was_read(self):
        from rplab.pipeline.compiler import resolve_scene_vibe

        st = {"scene_vibe": "intimate", "scene_vibe_loc": "phong_nem"}
        self.assertEqual(resolve_scene_vibe(st, "phong_nem")[0], "intimate")
        self.assertEqual(resolve_scene_vibe(st, "bep_bbq")[0], "relaxed")
        self.assertEqual(resolve_scene_vibe(st)[0], "intimate")
        self.assertEqual(resolve_scene_vibe({"scene_vibe": "intimate"}, "bep_bbq")[0], "intimate")  # old sessions

    def test_route_records_where_the_mood_was_read(self):
        from rplab.domains import presence
        from rplab.pipeline import v3_pipeline
        from tests.v3.test_continuity_and_k25 import make_k25_pack

        pack = make_k25_pack()
        state = presence.ensure_v3_state(pack, {"simulation_enabled": True})
        history = [{"turn_id": 1, "speaker": "user", "content": "*Tôi kéo Ánh lại gần.*"}]
        _, state, _ = v3_pipeline.route_v3_turn(
            "", "", "", pack, state, history, new_user_turn=True, options={"chain_max": 0},
            direct_fn=lambda p, s, h: {"scene_vibe": "intimate"},
        )
        self.assertEqual(state["scene_vibe_loc"], "phong_302")


if __name__ == "__main__":
    unittest.main()
