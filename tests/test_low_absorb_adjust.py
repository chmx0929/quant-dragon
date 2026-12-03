# -*- coding: utf-8 -*-
"""复权价链测试：拆股/分红不应被算成 -50% 或暴涨。"""
import unittest

from scripts.low_absorb import adjusted_closes


class AdjustedClosesTests(unittest.TestCase):
    def test_split(self):
        rows = [{"close": 10.0, "pre_close": 10.0},
                {"close": 5.0, "pre_close": 5.0}]
        self.assertEqual(adjusted_closes(rows), [5.0, 5.0])

    def test_dividend(self):
        rows = [{"close": 10.0, "pre_close": 10.0},
                {"close": 9.5, "pre_close": 9.5}]
        self.assertEqual(adjusted_closes(rows), [9.5, 9.5])

    def test_missing_pre_close_falls_back(self):
        rows = [{"close": 10.0}, {"close": 11.0}]
        self.assertEqual(adjusted_closes(rows), [10.0, 11.0])

    def test_empty(self):
        self.assertEqual(adjusted_closes([]), [])


if __name__ == "__main__":
    unittest.main()
