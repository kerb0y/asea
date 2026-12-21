import unittest

from pricing.core import apply_discount, total_with_tax


class TestPricing(unittest.TestCase):
    def test_discount_percent(self):
        self.assertEqual(apply_discount(200, 10), 180)

    def test_discount_zero(self):
        self.assertEqual(apply_discount(200, 0), 200)

    def test_total_with_tax(self):
        self.assertAlmostEqual(total_with_tax(200, 10, 0.1), 198.0)


if __name__ == "__main__":
    unittest.main()
