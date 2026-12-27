import unittest

from shop.stock import reorder


class StockTests(unittest.TestCase):
    def test_low_stock_is_reordered(self):
        self.assertTrue(reorder("2", 5))

    def test_enough_stock_is_left_alone(self):
        self.assertFalse(reorder(9, 5))
