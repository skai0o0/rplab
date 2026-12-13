import unittest

from rplab.pipeline.benchmark import run_suite


class BenchmarkSuiteTests(unittest.TestCase):
    def test_offline_benchmark_all_6_scenarios_pass_zero_leaks(self):
        report = run_suite(live=False)
        self.assertEqual(report["total_scenarios"], 6)
        self.assertEqual(report["passed_scenarios"], 6, report)
        self.assertEqual(report["leaks"], 0)
        self.assertEqual(report["budget_violations"], 0)


if __name__ == "__main__":
    unittest.main()
