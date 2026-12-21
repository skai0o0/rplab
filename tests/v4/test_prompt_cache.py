"""Writer prompt giu prefix on dinh giua cac luot de nha cung cap (vLLM / OpenRouter) cache duoc."""

from __future__ import annotations

import copy
import unittest

from rplab import schemas as rpformat
from rplab.pipeline import golden, group, orchestrator
from rplab.pipeline.compiler import WINDOW_KEEP_CHARS, WINDOW_MAX_CHARS, WINDOW_MIN_MESSAGES, v3_window_start
from rplab.world.state import new_state


def common_prefix(a: str, b: str) -> int:
    n = min(len(a), len(b))
    return next((i for i in range(n) if a[i] != b[i]), n)


class PromptCacheTests(unittest.TestCase):
    def test_window_is_a_sawtooth_over_the_size_of_the_conversation(self):
        history = [{"content": "x" * 300} for _ in range(160)]
        starts = [v3_window_start(history[:n]) for n in range(len(history) + 1)]
        self.assertTrue(all(b >= a for a, b in zip(starts, starts[1:])))
        shown = [300 * (n - start) for n, start in enumerate(starts)]
        self.assertLessEqual(max(shown), WINDOW_MAX_CHARS)
        moved = [n for n in range(1, len(starts)) if starts[n] != starts[n - 1]]
        # It moves about once per (MAX - KEEP) characters, and then keeps about KEEP of them.
        self.assertGreaterEqual(min(b - a for a, b in zip(moved, moved[1:])), (WINDOW_MAX_CHARS - WINDOW_KEEP_CHARS) // 300 - 1)
        self.assertTrue(all(shown[n] >= WINDOW_KEEP_CHARS - 300 for n in moved))

    def test_short_story_is_always_shown_whole_and_long_messages_have_a_ceiling(self):
        self.assertEqual(v3_window_start([{"content": "x" * 300}] * 50), 0)
        long_ones = [{"content": "x" * 900}] * 40
        self.assertGreaterEqual(40 - v3_window_start(long_ones), WINDOW_MIN_MESSAGES)
        huge = [{"content": "x" * 6000}] * 40
        self.assertLessEqual(6000 * (40 - v3_window_start(huge)), 2 * WINDOW_MAX_CHARS)

    def test_next_turn_only_appends_to_the_conversation_block(self):
        pack, _ = golden.load_golden()
        state = new_state(pack)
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
