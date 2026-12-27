import unittest

from shop.price import label, with_discount


class PriceTests(unittest.TestCase):
    def test_discount(self):
        self.assertEqual(with_discount(1000, "15"), 850)

    def test_label(self):
        self.assertEqual(label(1250, "CHF"), "12.50 CHF")
