import json
import os
import shutil
import tempfile
import unittest

from rplab.domains.presence import ensure_v3_state
from rplab.epistemic import atoms as atom_lib
from rplab.epistemic import memory
from rplab.epistemic.embeddings import HybridRetriever
from rplab.pipeline import memory_atoms
from rplab.pipeline.v3_pipeline import route_v3_turn
from rplab.storage import db
from tests.v3.test_continuity_and_k25 import make_k25_pack

ANH, NGAN, BINH = "duong_ngoc_anh", "kim_ngan", "nguyen_thanh_binh"
ROOM = ["user", ANH, NGAN, BINH]
CLOCK = {"mode": "calendar", "year": 2026, "month": 10, "day": 17, "hour": 14, "minute": 0}


def _mixed_user_msg():
    return {
        "turn_id": 1, "speaker": "user",
        "content": "Chào cả phòng. *ghé tai Ánh* Mai tôi sẽ trả lại cậu cuốn sổ đỏ.",
        "witnesses": ROOM,
        "events": [
            {"delivery_state": "public_room", "text": "Chào cả phòng.", "witnesses": ROOM, "clock": CLOCK},
            {"delivery_state": "inner_thought", "text": "Mong Ánh không giận.", "witnesses": ["user"]},
            {"delivery_state": "private_whisper", "text": "Mai tôi sẽ trả lại cậu cuốn sổ đỏ.",
             "witnesses": ["user", ANH], "target_ids": [ANH], "clock": CLOCK},
        ],
    }


class UnitAndValidationTests(unittest.TestCase):
    def test_units_follow_event_witnesses_and_skip_inner_thought(self):
        units = atom_lib.message_units(_mixed_user_msg())
        self.assertEqual([u["delivery_state"] for u in units], ["public_room", "private_whisper"])
        self.assertEqual(units[1]["witnesses"], ["user", ANH])
        self.assertEqual(units[1]["event_idx"], 2)

    def test_validation_clamps_to_pool_and_never_trusts_model_witnesses(self):
        pack = make_k25_pack()
        units = atom_lib.message_units(_mixed_user_msg())
        raw = {"atoms": [
            {"unit": 1, "kind": "promise", "actor": "user", "target": ANH,
             "summary": "Nem hứa mai trả Ánh cuốn sổ đỏ.", "valence": 9, "importance": 1,
             "evidence": "trả lại cậu cuốn sổ đỏ", "tags": ["sổ đỏ", "lời hứa"], "witnesses": ROOM},
            {"unit": 0, "kind": "nonsense", "actor": "ghost", "summary": "Nem chào mọi người.",
             "importance": 5, "evidence": "câu không hề có"},
            {"unit": 7, "kind": "event", "summary": "unit không tồn tại"},
        ]}
        out = atom_lib.validate_atoms(pack, raw, units)
        self.assertEqual(len(out), 2)
        promise, greet = out
        self.assertEqual(promise["witnesses"], ["user", ANH])
        self.assertEqual((promise["importance"], promise["valence"]), (3, 2))  # clamped into pool range
        self.assertEqual(greet["kind"], "event")
        self.assertEqual(greet["actor"], "user")  # unknown actor -> unit speaker
        self.assertEqual((greet["evidence"], greet["importance"]), ("", 1))  # unsupported -> minimal weight

    def test_decay_lowers_weight_but_keeps_a_floor(self):
        atom = {"kind": "plan", "importance": 2, "clock": CLOCK}
        fresh = atom_lib.atom_weight(atom, CLOCK)
        later = atom_lib.atom_weight(atom, {**CLOCK, "month": 12})
        self.assertLess(later, fresh)
        self.assertGreaterEqual(later, round((0.85 + 0.08 * 2) * atom_lib.MIN_DECAY, 4))


class AtomJobAndStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp, "t.db")
        self.pack = make_k25_pack()
        self.state = ensure_v3_state(self.pack, {"simulation_enabled": True})
        self.history = [_mixed_user_msg(), {
            "turn_id": 2, "speaker": ANH, "content": "Ừ, nhớ đấy nhé.", "witnesses": ["user", ANH],
        }]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _fake_extract(self, calls):
        def fn(system_prompt, user_text):
            calls.append(user_text)
            return {"atoms": [{"unit": 1, "kind": "promise", "actor": "user", "target": ANH,
                               "summary": "Nem hứa mai trả Ánh cuốn sổ đỏ.", "valence": 1, "importance": 4,
                               "evidence": "trả lại cậu cuốn sổ đỏ", "tags": ["sổ đỏ"]}]}, 0.0002
        return fn

    def test_job_stores_once_and_live_filter_drops_edited_sources(self):
        calls = []
        res = memory_atoms.run_atomize_job("s1", self.pack, self.state, self.history,
                                           self._fake_extract(calls), db_path=self.db_path)
        self.assertEqual((res["status"], res["atoms"], res["sources"]), ("done", 1, 2))
        again = memory_atoms.run_atomize_job("s1", self.pack, self.state, self.history,
                                             self._fake_extract(calls), db_path=self.db_path)
        self.assertEqual(again["status"], "idle")
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(memory_atoms.load_live_atoms("s1", self.history, db_path=self.db_path)), 1)
        edited = [dict(self.history[0], content="Tôi đổi ý rồi."), self.history[1]]
        self.assertEqual(memory_atoms.load_live_atoms("s1", edited, db_path=self.db_path), [])

    def test_next_job_sees_open_threads_and_can_close_them(self):
        memory_atoms.run_atomize_job("s4", self.pack, self.state, self.history,
                                     self._fake_extract([]), db_path=self.db_path)
        kept = {"turn_id": 3, "speaker": ANH, "content": "Đây, sổ đỏ của cậu nè, trả rồi nhé.", "witnesses": ["user", ANH]}
        history = self.history + [kept]
        seen = []

        def closer(system_prompt, user_text):
            seen.append(json.loads(user_text))
            return {"atoms": [], "closed": [{"thread": 0, "unit": 0}]}, 0.0

        memory_atoms.run_atomize_job("s4", self.pack, self.state, history, closer, db_path=self.db_path)
        self.assertEqual(seen[0]["open_threads"][0]["summary"], "Nem hứa mai trả Ánh cuốn sổ đỏ.")
        live = memory_atoms.load_live_atoms("s4", history, db_path=self.db_path)
        self.assertEqual(atom_lib.open_threads(live, [ANH], None), [])
        # Deleting the message that closed it reopens the promise.
        live = memory_atoms.load_live_atoms("s4", self.history, db_path=self.db_path)
        self.assertEqual(len(atom_lib.open_threads(live, [ANH], None)), 1)

    def test_extractor_error_leaves_messages_pending_for_retry(self):
        def boom(*_):
            raise RuntimeError("provider down")
        res = memory_atoms.run_atomize_job("s2", self.pack, self.state, self.history, boom, db_path=self.db_path)
        self.assertEqual(res["status"], "error")
        self.assertEqual(db.memory_atom_processed("s2", db_path=self.db_path), set())

    def test_delete_session_removes_atoms(self):
        memory_atoms.run_atomize_job("s3", self.pack, self.state, self.history,
                                     self._fake_extract([]), db_path=self.db_path)
        db.delete_session("s3", db_path=self.db_path)
        self.assertEqual(db.load_memory_atoms("s3", db_path=self.db_path), [])


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.pack = make_k25_pack()
        self.state = ensure_v3_state(self.pack, {"simulation_enabled": True})
        self.state["clock"] = dict(CLOCK)
        msg = _mixed_user_msg()
        units = atom_lib.message_units(msg)
        self.atoms = atom_lib.validate_atoms(self.pack, {"atoms": [
            {"unit": 1, "kind": "promise", "actor": "user", "target": ANH,
             "summary": "Nem hứa mai trả Ánh cuốn sổ đỏ.", "importance": 5, "valence": 1,
             "evidence": "trả lại cậu cuốn sổ đỏ", "tags": ["sổ đỏ"]},
        ]}, units)
        self.history = [msg]

    def test_atom_replaces_its_raw_event_and_respects_witnesses(self):
        items = memory.collect_searchable_items(self.pack, self.state, self.history, atoms=self.atoms)
        tiers = [(it["tier"], it.get("cache_key")) for it in items]
        self.assertIn(("episodic_event", "turn:1:0"), tiers)  # uncovered public event stays
        self.assertNotIn(("episodic_event", "turn:1:2"), tiers)  # whisper replaced by its atom
        hit_anh = HybridRetriever.retrieve_memories("cuốn sổ đỏ", items, [ANH], top_k=3, min_score=0.1)
        hit_binh = HybridRetriever.retrieve_memories("cuốn sổ đỏ", items, [BINH], top_k=3, min_score=0.1)
        self.assertEqual(hit_anh[0]["tier"], "memory_atom")
        self.assertFalse(any(h["tier"] == "memory_atom" for h in hit_binh))

    def test_importance_reorders_equally_relevant_items(self):
        low = {**self.atoms[0], "importance": 3, "summary": "Nem hứa mai trả Ánh cuốn sổ đỏ.", "event_idx": 9}
        items = atom_lib.atoms_to_search_items([low, self.atoms[0]], CLOCK)
        hits = HybridRetriever.retrieve_memories("cuốn sổ đỏ", items, [ANH], top_k=2)
        self.assertEqual(hits[0]["importance"], 5)


class PipelineAtomTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp, "t.db")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_stored_atom_reaches_the_npc_reaction_profile(self):
        pack = make_k25_pack()
        state = ensure_v3_state(pack, {"simulation_enabled": True})
        history = [_mixed_user_msg()]
        for t in range(2, 8):
            history.append({"turn_id": t, "speaker": "user", "content": f"Chuyện phiếm số {t}.", "witnesses": ROOM})
        memory_atoms.run_atomize_job(
            "sp", pack, state, history[:1],
            lambda *_: ({"atoms": [{"unit": 1, "kind": "promise", "actor": "user", "target": ANH,
                                     "summary": "Nem hứa mai trả Ánh cuốn sổ đỏ.", "importance": 5, "valence": 1,
                                     "evidence": "trả lại cậu cuốn sổ đỏ", "tags": ["sổ đỏ"]}]}, 0.0),
            db_path=self.db_path,
        )
        history.append({"turn_id": 8, "speaker": "user", "content": "Ánh ơi, cuốn sổ đỏ hôm qua đâu rồi?"})
        captured = []

        def mock_direct(s2_pack, s2_state, s2_hist):
            captured.append((s2_state.get("_appraisal_request") or {}).get("text", ""))
            return {"cost": 0.0}

        dec, _, _ = route_v3_turn(
            "k", "d", "e", pack, state, history, new_user_turn=True, session_id="sp", db_path=self.db_path,
            options={"use_logic_llm": False}, direct_fn=mock_direct,
        )
        profiles = {p["id"]: p for p in dec["v3_meta"]["reaction_profiles"]}
        anh_hooks = " ".join(h["text"] for h in profiles[ANH]["hooks"])
        self.assertIn("lời hứa", anh_hooks)
        self.assertIn("quan trọng 5/5", anh_hooks)
        if BINH in profiles:
            self.assertNotIn("sổ đỏ", " ".join(h["text"] for h in profiles[BINH]["hooks"] if h["kind"] == "memory"))
        self.assertIn("lời hứa", captured[0])


if __name__ == "__main__":
    unittest.main()
