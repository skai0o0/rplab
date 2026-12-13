"""Regression coverage for world relationship data and old session state."""

import copy
import json
from pathlib import Path
import unittest

from rplab import schemas as rpformat


ROOT = Path(__file__).resolve().parents[2]


class RelationshipStateTests(unittest.TestCase):
    def test_public_pair_evidence_survives_world_loading(self):
        world = json.loads((ROOT / "samples/hoa_phuong_world.json").read_text(encoding="utf-8"))
        world["lore"].append({"id": "pair", "title": "Pair", "content": "Học cùng nhau", "activation": "constant",
                              "entities": ["tuan", "han"], "known_by": ["all"]})
        world["lore"].append({"id": "private", "title": "Private", "content": "Bí mật", "activation": "constant",
                              "entities": ["tuan", "han"], "known_by": ["tuan"]})
        world["lore"].append({"id": "conditional", "title": "Conditional", "content": "Chưa kích hoạt",
                              "activation": "keyword", "entities": ["tuan", "han"], "known_by": ["all"]})
        world["lore"].append({"id": "secret_lore", "title": "Secret", "content": "Bí mật khác",
                              "activation": "constant", "status": "secret", "entities": ["tuan", "han"], "known_by": ["all"]})
        world["initial_facts"].append({"id": "secret", "text": "Bí mật khác", "entities": ["tuan", "han"],
                                       "known_by": ["all"], "status": "secret"})
        world["initial_facts"].append({"id": "unknown", "text": "Chưa ai biết", "entities": ["tuan", "han"],
                                       "known_by": []})
        pack, _ = rpformat.load_world(world)
        result = rpformat.relationship_evidence(pack, "tuan", "han")
        self.assertIn({"id": "pair", "text": "Học cùng nhau", "source": "lore"}, result)
        self.assertFalse({"private", "secret", "unknown", "conditional", "secret_lore"} & {item["id"] for item in result})
        self.assertIn("fact_init_1", {item["id"] for item in result})
        self.assertEqual(rpformat.relationship_evidence(pack, "tuan", "tuan"), [])

    def test_legacy_sync_preserves_existing_edges_and_fills_missing(self):
        world = json.loads((ROOT / "samples/hoa_phuong_world.json").read_text(encoding="utf-8"))
        pack, _ = rpformat.load_world(world)
        state = copy.deepcopy(pack["state"])
        original_edge = {"tag": "đã thay đổi", "level": 0, "lock": "manual"}
        state["relationships"] = {"edges": {"tuan": {"han": original_edge}}}
        old_state = copy.deepcopy(state)
        migrated = rpformat.sync_legacy_state(pack, state)
        self.assertEqual(migrated["relationships"]["edges"]["tuan"]["han"], original_edge)
        self.assertEqual(migrated["relationships"]["edges"]["tuan"]["user"]["tag"], "bạn cùng phòng khá thân")
        self.assertEqual(state, old_state)
        del state["relationships"]
        self.assertEqual(rpformat.sync_legacy_state(pack, state)["relationships"]["edges"]["tuan"]["user"]["level"], 80)

    def test_old_group_character_relationship_text_is_retained(self):
        group = json.loads((ROOT / "samples/hoa_phuong_group.json").read_text(encoding="utf-8"))
        source = next(c for c in group["cast"] if c.get("fields", {}).get("quan_he"))
        pack, _ = rpformat.load_world(group)
        modules = pack["characters"][source["id"]]["modules"]
        self.assertTrue(any(m["content"] == source["fields"]["quan_he"] for m in modules))

    def test_authored_and_locked_relationships_cannot_shift(self):
        world = json.loads((ROOT / "samples/hoa_phuong_world.json").read_text(encoding="utf-8"))
        pack, _ = rpformat.load_world(world)
        state = pack["state"]
        self.assertFalse(rpformat.relationship_can_shift(pack, state, "tuan", "user"))
        pair = next((src, tgt) for src, row in state["relationships"]["edges"].items()
                    for tgt, edge in row.items() if edge.get("is_fallback"))
        self.assertTrue(rpformat.relationship_can_shift(pack, state, *pair))
        state["relationships"]["edges"][pair[0]][pair[1]]["lock"] = "observed"
        self.assertFalse(rpformat.relationship_can_shift(pack, state, *pair))

    def test_seed_world_edge_only_over_unchanged_fallback(self):
        world = json.loads((ROOT / "samples/hoa_phuong_world.json").read_text(encoding="utf-8"))
        pack, _ = rpformat.load_world(world)
        state = copy.deepcopy(pack["state"])
        state["relationships"]["edges"]["tuan"]["user"] = rpformat._resolve_sparse_edge(pack, {}, "tuan", "user")
        self.assertEqual(rpformat.sync_legacy_state(pack, state)["relationships"]["edges"]["tuan"]["user"]["level"], 80)
        state["relationships"]["edges"]["tuan"]["user"]["level"] = 55
        self.assertEqual(rpformat.sync_legacy_state(pack, state)["relationships"]["edges"]["tuan"]["user"]["level"], 55)


if __name__ == "__main__":
    unittest.main()
