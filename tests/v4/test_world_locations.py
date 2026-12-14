"""World files keep the location graph the engine needs (adjacent rooms, long routes)."""

from __future__ import annotations

import unittest

from rplab import schemas as rpformat


class WorldAdjacencyTests(unittest.TestCase):
    def test_adjacent_and_routes_declared_in_a_world_reach_the_engine(self):
        import json
        from pathlib import Path
        from rplab.domains import presence
        path = Path(__file__).resolve().parents[2] / ".agents/skills/rplab-v4-creator/assets/world.template.json"
        pack, _ = rpformat.load_world(json.loads(path.read_text(encoding="utf-8")))
        state = presence.ensure_v3_state(pack, rpformat.bootstrap_session(pack))
        self.assertEqual(state["locations"]["phong_1203"]["adjacent"][0]["to"], "phong_1204")
        self.assertEqual(state["locations"]["quan_ca_phe"]["routes"][0]["to"], "sanh")


if __name__ == "__main__":
    unittest.main()
