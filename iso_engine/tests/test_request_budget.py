import asyncio
import json
import unittest
from unittest.mock import patch

from iso_engine import request_budget as rb


class RequestBudgetTests(unittest.TestCase):
    def test_each_role_once_failure_and_blocked_attempts(self):
        with rb.turn() as budget:
            with self.assertRaises(rb.BudgetExceeded):
                rb.before_send()
            with rb.role("unknown"):
                with self.assertRaises(rb.BudgetExceeded):
                    rb.before_send()
            for role in ("logic", "decision", "writer"):
                with rb.role(role):
                    rb.before_send()
                    # Failure or retry cannot refund the request.
                    with self.assertRaises(rb.BudgetExceeded):
                        rb.before_send()
            report = budget.report()
            self.assertEqual(report["requests"], 3)
            self.assertEqual(report["roles"], {"logic": 1, "decision": 1, "writer": 1})
            self.assertEqual(report["blocked"], 5)
            self.assertIsNone(report["total_tokens"])
            self.assertIsNone(report["cost"])
            self.assertFalse(report["tokens_complete"])
            self.assertFalse(report["cost_complete"])
            json.dumps(report, allow_nan=False)
        self.assertIsNone(rb.current())

    def test_reset_on_exception_nested_turn_and_role(self):
        with rb.turn() as outer:
            with rb.role("logic"):
                rb.before_send()
                with self.assertRaises(ValueError):
                    with rb.turn() as inner:
                        with rb.role("writer"):
                            rb.before_send()
                        self.assertEqual(inner.report()["requests"], 1)
                        raise ValueError("error")
                self.assertIs(rb.current(), outer)
                with self.assertRaises(rb.BudgetExceeded):
                    rb.before_send()
        rb.before_send()
        with rb.role("invalid"):
            rb.before_send()
        self.assertIsNone(rb.current())

    def test_tokens_cost_and_first_token_are_bounded_and_not_duplicated(self):
        with patch.object(rb.time, "monotonic", side_effect=[10, 10.25, 11]):
            with rb.turn() as budget:
                with rb.role("logic"):
                    rb.before_send()
                    rb.record_usage({"input_tokens": 10, "output_tokens": 5, "cost": 0.1})
                    rb.record_usage({"total_tokens": 999, "cost": 999})
                    rb.first_token()
                    rb.first_token()
                report = budget.report()
        self.assertEqual(report["total_tokens"], 15)
        self.assertEqual(report["cost"], 0.1)
        self.assertEqual(report["first_token_ms"], 250)
        self.assertEqual(report["elapsed_ms"], 1000)

    def test_bad_or_incomplete_usage_not_invented(self):
        with rb.turn() as budget:
            with rb.role("writer"):
                rb.record_usage({"total_tokens": 100})
                rb.before_send()
                rb.record_usage({"input_tokens": 1, "cost": float("nan")})
                self.assertIsNone(budget.report()["total_tokens"])
                self.assertIsNone(budget.report()["cost"])
                rb.record_usage({"prompt_tokens": 2, "completion_tokens": 3})
                rb.record_usage({"total_tokens": 50, "cost": 0.25})
            self.assertEqual(budget.report()["total_tokens"], 5)
            self.assertEqual(budget.report()["cost"], 0.25)
            self.assertTrue(budget.report()["tokens_complete"])
            self.assertTrue(budget.report()["cost_complete"])

    def test_partial_usage_marks_totals_incomplete(self):
        with rb.turn() as budget:
            with rb.role("logic"):
                rb.before_send()
                rb.record_usage({"total_tokens": 10, "cost": 0.2})
            with rb.role("writer"):
                rb.before_send()
                rb.record_usage({"total_tokens": 20})
            report = budget.report()
        self.assertEqual(report["total_tokens"], 30)
        self.assertTrue(report["tokens_complete"])
        self.assertEqual(report["cost"], 0.2)
        self.assertFalse(report["cost_complete"])

    def test_async_turns_are_isolated(self):
        async def worker(role):
            with rb.turn() as budget:
                with rb.role(role):
                    await asyncio.sleep(0)
                    rb.before_send()
                    await asyncio.sleep(0)
                    return budget.report()
        async def run():
            return await asyncio.gather(worker("logic"), worker("writer"))
        first, second = asyncio.run(run())
        self.assertEqual(first["roles"], {"logic": 1, "decision": 0, "writer": 0})
        self.assertEqual(second["roles"], {"logic": 0, "decision": 0, "writer": 1})
        self.assertIsNone(rb.current())


if __name__ == "__main__":
    unittest.main()
