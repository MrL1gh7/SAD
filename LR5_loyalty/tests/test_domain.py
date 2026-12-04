import unittest
from decimal import Decimal

from worker.domain import calculate


class LoyaltyRulesTest(unittest.TestCase):
    def test_purchase_rounds_down(self):
        self.assertEqual(calculate("purchase", 0, Decimal("2490.00")), (124, None))
        self.assertEqual(calculate("purchase", 0, Decimal("19.99")), (0, None))

    def test_return_may_create_debt(self):
        purchase = {"customer_id": "C1", "points_delta": 124}
        self.assertEqual(calculate("return", 24, purchase=purchase, customer_id="C1"),
                         (-124, None))

    def test_return_checks_owner_before_previous_return(self):
        purchase = {"customer_id": "C1", "points_delta": 124}
        self.assertEqual(calculate("return", 0, purchase=purchase,
                                   customer_id="C2", returned=True),
                         (0, "customer_mismatch"))

    def test_redeem_checks_limit_first(self):
        self.assertEqual(calculate("redeem", 5, Decimal("100"), 31),
                         (0, "limit_exceeded"))
        self.assertEqual(calculate("redeem", 5, Decimal("100"), 30),
                         (0, "insufficient_balance"))
        self.assertEqual(calculate("redeem", 30, Decimal("100"), 30), (-30, None))
