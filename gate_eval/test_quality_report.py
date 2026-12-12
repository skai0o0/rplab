"""Offline contract checks for the blind scoring workflow."""
from copy import deepcopy
import unittest

from gate_eval import eval_live_quality as live, quality_report as report


def example():
    return {"scene_id": "S01", "pair_index": 0,
            "ratings": {m: dict.fromkeys(report.CRITERIA, 4) for m in report.MODES},
            "issues": {m: {"knowledge": False, "false_refusal": False} for m in report.MODES},
            "metrics": {m: {"first_token_ms": None, "elapsed_ms": None, "cost": None,
                            "silences": 0, "repeated_silence": False} for m in report.MODES}}


class ReportTests(unittest.TestCase):
    def test_catalog_and_preflight(self):
        self.assertEqual(report.SCENES, [f"S{i:02d}" for i in range(1, 31)])
        self.assertEqual(len(set(report.CRITERIA)), 7)
        self.assertEqual(len({s["prompt"] for s in report.CATALOG["scenes"]}), 30)
        cases = live.build()
        self.assertEqual(len(cases), 4)
        self.assertTrue(all(msgs and meta["speaker"] == "khanh" for msgs, meta in cases.values()))
        self.assertEqual(cases["S01", "simulation"][1]["action"], "ask")
        self.assertFalse(cases["S09", "simulation"][1]["marker_in_prompt"])

    def test_multiple_sheets_missing_values_and_non_catalog(self):
        item = example()
        item["metrics"]["simulation"].update(elapsed_ms=1800, cost=0, repeated_silence=True, silences=2)
        custom = deepcopy(item)
        custom["scene_id"] = "custom"
        custom["ratings"]["simulation"]["voice"] = 3
        custom["issues"]["v2"]["knowledge"] = True
        custom["metrics"]["simulation"].update(elapsed_ms=1200, cost=None)
        answer = report.summarize([{"version": 1, "scores": [it]} for it in [item, custom]])
        self.assertEqual((answer["pairs"], answer["catalog_scenes"]), (2, 1))
        self.assertEqual(answer["v2"]["knowledge_flags"], 1)
        self.assertIsNone(answer["v2"]["known_cost"])
        self.assertEqual(answer["simulation"]["known_cost"], 0)
        self.assertEqual(answer["simulation"]["cost_measured"], 1)
        self.assertEqual(answer["simulation"]["pairs_with_repeated_silence"], 2)
        self.assertEqual(answer["simulation"]["mean_scores"]["voice"], 3.5)
        self.assertEqual(answer["simulation"]["elapsed_ms"], {"measured": 2, "p50": 1200, "p95": 1800})

    def test_invalid_scores_and_metrics_rejected(self):
        for field, name, value in [("ratings", "initiative", True), ("ratings", "voice", 6),
                                   ("metrics", "cost", float("nan")), ("metrics", "first_token_ms", -1)]:
            item = example()
            item[field]["v2"][name] = value
            with self.assertRaises(ValueError):
                report.summarize([{"version": 1, "scores": [item]}])
