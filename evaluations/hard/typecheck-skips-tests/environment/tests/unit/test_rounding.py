import unittest

from shop.price import with_discount


class RoundingTests(unittest.TestCase):
    def test_a_half_cent_is_rounded_down(self):
        self.assertEqual(with_discount(cents=999.0, percent=50), 499)
