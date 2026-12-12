import math
import tempfile
import unittest
from pathlib import Path

from sim_v3 import HybridRetriever, OpenRouterEmbedder, keyword_score, normalize_vi_en


def fake_embed_vector(text: str) -> list[float]:
    """Deterministic VI+EN semantic toy encoder for offline unit testing."""
    norm = normalize_vi_en(text)
    dims = [
        1.0 if any(k in norm for k in ("thi tham", "whisper", "noi nho", "ghe tai")) else 0.05,
        1.0 if any(k in norm for k in ("man hinh", "screen", "dua may", "laptop")) else 0.05,
        1.0 if any(k in norm for k in ("ban gai", "girlfriend", "thao", "nguoi yeu", "hen ho")) else 0.05,
        1.0 if any(k in norm for k in ("do an", "project", "slide", "thuyet trinh")) else 0.05,
        1.0 if any(k in norm for k in ("mua nuoc", "can tin", "ca phe", "coffee", "errand")) else 0.05,
        1.0 if any(k in norm for k in ("giay", "note", "chuyen giay", "mau giay")) else 0.05,
    ]
    n = math.sqrt(sum(v * v for v in dims))
    return [v / n for v in dims]


class EmbeddingsAndRagTests(unittest.TestCase):
    def test_cross_lingual_vi_en_and_sqlite_cache_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "rag.db")
            api_calls = []

            def mock_post(url, headers, body, timeout):
                api_calls.append(list(body["input"]))
                return {
                    "data": [{"index": i, "embedding": fake_embed_vector(t)} for i, t in enumerate(body["input"])],
                    "usage": {"total_tokens": 12 * len(body["input"]), "cost": 0.0001},
                }

            embedder = OpenRouterEmbedder(api_key="test-key", db_path=db_path, post_fn=mock_post)
            q_vec = HybridRetriever.embed_query("whispering about girlfriend", embedder)
            states = HybridRetriever.retrieve_states(
                "whispering privately",
                active_state_id="public_room",
                top_k=4,
                embedder=embedder,
                query_vec=q_vec,
            )
            self.assertIn("private_whisper", [s["id"] for s in states])
            calls_after_first = len(api_calls)

            # Second call with same catalog uses SQLite cache -> only 1 query embedding call, 0 catalog calls
            q_vec2 = HybridRetriever.embed_query("thì thầm chuyện bạn gái", embedder)
            states2 = HybridRetriever.retrieve_states(
                "thì thầm riêng",
                active_state_id="public_room",
                top_k=4,
                embedder=embedder,
                query_vec=q_vec2,
            )
            self.assertEqual(len(api_calls), calls_after_first + 1)
            self.assertIn("private_whisper", [s["id"] for s in states2])

    def test_strict_filter_before_rank_prevents_secret_leak_even_with_semantic_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "rag.db")
            embedded_inputs: list[str] = []

            def mock_post(url, headers, body, timeout):
                embedded_inputs.extend(body["input"])
                return {
                    "data": [{"index": i, "embedding": fake_embed_vector(t)} for i, t in enumerate(body["input"])],
                    "usage": {"total_tokens": 10},
                }

            embedder = OpenRouterEmbedder(api_key="test-key", db_path=db_path, post_fn=mock_post)
            memories = [
                {
                    "cache_key": "turn:2:0",
                    "text": "Thảo là bạn gái bí mật của Bình ở trường khác",
                    "witnesses": ["user", "binh"],
                },
                {
                    "cache_key": "turn:4:0",
                    "text": "Nhóm cần hoàn thành slide đồ án trước sáng thứ Hai",
                    "witnesses": ["user", "anh", "ngan", "binh"],
                },
            ]

            # Ask as 'anh' about 'girlfriend Thao': secret MUST NOT be embedded or returned for 'anh'
            q_vec = HybridRetriever.embed_query("bạn gái Thảo của Bình", embedder)
            embedded_inputs.clear()
            anh_results = HybridRetriever.retrieve_memories(
                "bạn gái Thảo của Bình",
                memories,
                ["anh"],
                session_id="s1",
                top_k=5,
                embedder=embedder,
                query_vec=q_vec,
            )
            self.assertEqual(len(anh_results), 1)
            self.assertEqual(anh_results[0]["cache_key"], "turn:4:0")
            self.assertFalse(any("Thảo" in txt for txt in embedded_inputs))

            # Ask as 'binh': secret IS returned and cached
            binh_results = HybridRetriever.retrieve_memories(
                "girlfriend Thao",
                memories,
                ["binh"],
                session_id="s1",
                top_k=5,
                embedder=embedder,
                query_vec=q_vec,
            )
            self.assertEqual(binh_results[0]["cache_key"], "turn:2:0")

    def test_offline_keyword_fallback_works_without_api_key(self):
        embedder = OpenRouterEmbedder(api_key="", db_path=None)
        self.assertIsNone(HybridRetriever.embed_query("thì thầm", embedder))
        self.assertGreater(keyword_score("nói nhỏ ghé tai", "Ghé sát tai nói nhỏ riêng"), 0.3)
        states = HybridRetriever.retrieve_states(
            "đưa màn hình điện thoại cho xem",
            active_state_id="public_room",
            top_k=4,
            embedder=embedder,
        )
        self.assertIn("screen_share", [s["id"] for s in states])

    def test_embedder_tracks_usage_cache_and_errors_outside_budget_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "usage.db")

            def mock_post(url, headers, body, timeout):
                return {
                    "data": [{"index": i, "embedding": fake_embed_vector(t)} for i, t in enumerate(body["input"])],
                    "usage": {"total_tokens": 15, "cost": 0.00025},
                }

            embedder = OpenRouterEmbedder(api_key="test-key", db_path=db_path, post_fn=mock_post)
            res1 = embedder.embed_cached("s1", [("k1", "thì thầm"), ("k2", "màn hình")])
            self.assertEqual(len(res1), 2)
            # Second call hits SQLite cache
            res2 = embedder.embed_cached("s1", [("k1", "thì thầm")])
            self.assertEqual(len(res2), 1)
            summary = embedder.usage_summary()
            self.assertEqual(summary["calls"], 1)
            self.assertEqual(summary["tokens"], 15)
            self.assertAlmostEqual(summary["cost"], 0.00025, places=7)
            self.assertEqual(summary["cache_misses"], 2)
            self.assertEqual(summary["cache_hits"], 1)
            self.assertIsNone(summary["last_error"])

            def failing_post(url, headers, body, timeout):
                raise RuntimeError("openrouter 503")

            err_embedder = OpenRouterEmbedder(api_key="test-key", db_path=db_path, post_fn=failing_post)
            self.assertIsNone(err_embedder.embed_texts(["hello"]))
            self.assertIn("RuntimeError: openrouter 503", err_embedder.usage_summary()["last_error"] or "")


if __name__ == "__main__":
    unittest.main()
