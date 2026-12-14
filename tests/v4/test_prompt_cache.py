"""Writer prompt giu prefix on dinh giua cac luot de nha cung cap (vLLM / OpenRouter) cache duoc."""

from __future__ import annotations

import copy
import unittest

from rplab import schemas as rpformat
from rplab.pipeline import golden, group, orchestrator
from rplab.pipeline.compiler import V3_WINDOW_MAX, V3_WINDOW_MIN, v3_window_start


def common_prefix(a: str, b: str) -> int:
    n = min(len(a), len(b))
    return next((i for i in range(n) if a[i] != b[i]), n)


class PromptCacheTests(unittest.TestCase):
    def test_window_is_a_sawtooth_not_a_sliding_window(self):
        starts = [v3_window_start(n) for n in range(0, 60)]
        self.assertTrue(all(b >= a for a, b in zip(starts, starts[1:])))
        sizes = [n - v3_window_start(n) for n in range(V3_WINDOW_MAX + 1, 60)]
        self.assertGreaterEqual(min(sizes), V3_WINDOW_MIN)
        self.assertLess(max(sizes), V3_WINDOW_MAX)
        # diem dau chi doi 1 lan moi (MAX - MIN) tin
        self.assertEqual(len(set(starts)), 1 + (59 - V3_WINDOW_MIN) // (V3_WINDOW_MAX - V3_WINDOW_MIN))

    def test_next_turn_only_appends_to_the_conversation_block(self):
        pack, _ = golden.load_golden()
        state = group.ensure_v2_state(pack, rpformat.bootstrap_session(pack))
        state["simulation_enabled"] = True
        hist = []
        for i in range(17):
            sp = "user" if i % 2 == 0 else "vy"
            hist.append({"speaker": sp, "content": f"Câu thứ {i} của {sp}.", "turn_id": i + 1,
                         "witnesses": ["user", "vy"]})
        dec = {"speaker": "vy"}
        a = orchestrator.compile_turn(pack, copy.deepcopy(state), hist[:-1], dec, [], {})[0]
        b = orchestrator.compile_turn(pack, copy.deepcopy(state), hist, dec, [], {})[0]
        self.assertEqual(a[0]["content"], b[0]["content"])
        self.assertTrue(b[1]["content"].startswith(a[1]["content"]), "Zone 2/3 phải chỉ nối thêm ở cuối")


if __name__ == "__main__":
    unittest.main()
