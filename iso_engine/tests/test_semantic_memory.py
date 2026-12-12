import copy
import importlib.util
import os
import unittest
from unittest.mock import patch

from iso_engine import semantic_memory
from iso_engine.event_memory import inspect_memories, recall


def entry(turn, text, witnesses=("user", "vy")):
    return {"speaker": "user", "turn_id": turn, "events": [{
        "actor_id": "user", "kind": "speech", "text": text,
        "witnesses": list(witnesses), "clock": {"mode": "day_counter", "day": 1, "hour": 8, "minute": 0}}]}


class SemanticMemoryTests(unittest.TestCase):
    def test_inspector_labels_semantic_supplement_after_scope_filter(self):
        history = [entry(1, "Linh thích vẽ tranh thủy mặc."),
                   entry(2, "Linh đi học đàn buổi chiều."),
                   entry(3, "Riêng Tuấn chơi piano.", ("user", "tuan"))]
        captured = []
        def fake(query, texts):
            captured.extend(texts)
            return [0.9] * len(texts)
        with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "fake"}), \
             patch.object(semantic_memory, "similarities", side_effect=fake):
            result = inspect_memories(history, "vy", "tranh")
        self.assertEqual([(x["turn_id"], x["retrieval_reason"]) for x in result],
                         [(1, "keyword"), (2, "semantic")])
        self.assertNotIn("Riêng Tuấn chơi piano.", captured)

    def test_scope_and_recent_filter_happen_before_inference(self):
        history = [entry(1, "Vy yêu thích tranh sơn dầu."),
                   entry(2, "BÍ MẬT CHỈ TUẤN BIẾT", ("user", "tuan")),
                   entry(3, "Tin rất mới", ("user", "vy"))]
        original = copy.deepcopy(history)
        captured = []
        def fake(query, texts):
            captured.extend(texts)
            return [0.8] * len(texts)
        with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "fake"}), \
             patch.object(semantic_memory, "similarities", side_effect=fake):
            found = recall(history, ["vy"], "Đam mê hội họa?", recent=1)
        self.assertEqual([item["turn_id"] for item in found], [1])
        self.assertEqual(captured, ["Vy yêu thích tranh sơn dầu."])
        self.assertEqual(history, original)

    def test_superseded_is_never_encoded_even_for_inspection(self):
        history = [entry(1, 'Tôi nói “Mã là HOA-17”'), entry(2, 'Đính chính: Mã là HOA-18.')]
        captured = []
        def fake(query, texts):
            captured.extend(texts)
            return [0.8] * len(texts)
        with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "fake"}), \
             patch.object(semantic_memory, "similarities", side_effect=fake):
            inspect_memories(history, "vy", "Mã")
        self.assertEqual(captured, ['Đính chính: Mã là HOA-18.'])

    def test_errors_invalid_vectors_and_missing_model_fall_back_exactly(self):
        history = [entry(1, 'Tôi nói “Mã là HOA-17”'), entry(2, "Một câu khác")]
        with patch.dict(os.environ, {}, clear=True):
            expected = recall(history, ["vy"], "Mã", recent=0)
        for result in (None, [float("nan"), 0.9], [2.0, 0.9], [0.8], RuntimeError("failed")):
            with self.subTest(result=repr(result)):
                effect = result if isinstance(result, Exception) else None
                with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "fake"}), \
                     patch.object(semantic_memory, "similarities", return_value=result, side_effect=effect):
                    self.assertEqual(recall(history, ["vy"], "Mã", recent=0), expected)
        with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "a_nonexistent_directory"}):
            self.assertEqual(recall(history, ["vy"], "Mã", recent=0), expected)

    def test_low_similarity_does_not_inject_chitchat_and_exact_subject_wins(self):
        history = [entry(1, 'Tôi nói “Mã cửa là A-12”'), entry(2, "Trời hôm nay dễ chịu")]
        def fake(query, texts):
            return [0.2 if "Trời" in text else 0.8 for text in texts]
        with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "fake"}), \
             patch.object(semantic_memory, "similarities", side_effect=fake):
            self.assertEqual(recall(history, ["vy"], "Mã cửa là gì?", recent=0)[0]["turn_id"], 1)
            self.assertEqual(recall([history[1]], ["vy"], "Nhân vật ưa món nào?", recent=0), [])

    def test_full_keyword_results_skip_inference(self):
        history = [entry(i, f'Tôi nói “Mã là SO-{i}”') for i in range(1, 7)]
        with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "fake"}), \
             patch.object(semantic_memory, "similarities") as inference:
            result = recall(history, ["vy"], "mã là gì", recent=0)
        self.assertEqual(len(result), 5)
        inference.assert_not_called()

    def test_semantic_supplement_never_displaces_keyword_results(self):
        history = [entry(1, "Linh thích vẽ tranh thủy mặc."), entry(2, "Linh đi học đàn buổi chiều.")]
        with patch.dict(os.environ, {}, clear=True):
            baseline = recall(history, ["vy"], "tranh", recent=0)
        with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "fake"}), \
             patch.object(semantic_memory, "similarities", return_value=[0.95, 0.99]):
            combined = recall(history, ["vy"], "tranh", recent=0)
        self.assertEqual(combined[:len(baseline)], baseline)

    def test_inference_has_bounded_distinct_candidates(self):
        history = [entry(i, f"Thông tin riêng thứ {i}") for i in range(1, 220)]
        sizes = []
        def fake(query, texts):
            sizes.append(len(texts))
            return [0.0] * len(texts)
        with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "fake"}), \
             patch.object(semantic_memory, "similarities", side_effect=fake):
            recall(history, ["vy"], "truy vấn khác", recent=0)
        self.assertEqual(sizes, [semantic_memory.MAX_CANDIDATES])

    def test_disabled_backend_does_not_load_optional_dependencies(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(semantic_memory, "_load_backend") as load:
            self.assertIsNone(semantic_memory.similarities("query", ["text"]))
            load.assert_not_called()

    @unittest.skipUnless(importlib.util.find_spec("numpy") is not None, "numpy is optional")
    def test_inference_pools_masked_tokens_and_limits_batch_size(self):
        import numpy as np

        class Encoding:
            ids = [2, 1]
            attention_mask = [1, 0]
            type_ids = [0, 0]

        class Tokenizer:
            def encode_batch(self, texts):
                return [Encoding() for _ in texts]

        class Session:
            sizes = []
            def get_inputs(self):
                return [type("Input", (), {"name": name}) for name in ("input_ids", "attention_mask")]
            def run(self, _, inputs):
                size = len(inputs["input_ids"])
                self.sizes.append(size)
                # Large padding activations must not affect pooling.
                return [np.tile(np.array([[[1.0, 0.0], [0.0, 100.0]]]), (size, 1, 1))]

        session = Session()
        with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "fake"}), \
             patch.object(semantic_memory, "_load_backend", return_value=(np, Tokenizer(), session)):
            result = semantic_memory.similarities("query", ["text"] * 35)
        self.assertEqual(len(result), 35)
        self.assertTrue(all(abs(score - 1.0) < 1e-6 for score in result))
        self.assertEqual(session.sizes, [1, 16, 16, 3])

    @unittest.skipUnless(importlib.util.find_spec("numpy") is not None, "numpy is optional")
    def test_inference_rejects_zero_vector(self):
        import numpy as np

        class Encoding:
            ids, attention_mask, type_ids = [2], [1], [0]
        class Tokenizer:
            def encode_batch(self, texts):
                return [Encoding() for _ in texts]
        class Session:
            def get_inputs(self):
                return [type("Input", (), {"name": name}) for name in ("input_ids", "attention_mask")]
            def run(self, _, inputs):
                return [np.zeros((len(inputs["input_ids"]), 1, 2))]
        with patch.dict(os.environ, {"RPLAB_EMBEDDING_DIR": "fake"}), \
             patch.object(semantic_memory, "_load_backend", return_value=(np, Tokenizer(), Session())):
            self.assertIsNone(semantic_memory.similarities("query", ["text"]))


if __name__ == "__main__":
    unittest.main()
