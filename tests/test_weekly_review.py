# -*- coding: utf-8 -*-
"""每周复盘统计的纯函数测试。"""
import unittest

from scripts.weekly_review import advice, summarize_closed


class WeeklyReviewTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(summarize_closed([]), {"n": 0})

    def test_win_rate_and_pf(self):
        s = summarize_closed([{"ret": 0.05}, {"ret": 0.03}, {"ret": -0.02},
                              {"ret": -0.01}, {"ret": 0.04}])
        self.assertEqual(s["n"], 5)
        self.assertEqual(s["win_rate"], 60.0)
        self.assertAlmostEqual(s["profit_factor"], 4.0)
        self.assertEqual(s["worst_streak"], 2)

    def test_advice_negative(self):
        self.assertIn("期望为负", advice({"n": 10, "mean": -0.1,
                                          "profit_factor": 0.8,
                                          "win_rate": 40, "mdd": -2}))

    def test_advice_small_sample(self):
        self.assertIn("样本不足", advice({"n": 3}))


if __name__ == "__main__":
    unittest.main()
