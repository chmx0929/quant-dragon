# -*- coding: utf-8 -*-
"""当前策略健康读数的纯函数测试。"""
import unittest

from scripts.current_strategy_health import cagr_monthly, monthly_curve


class CurrentHealthTests(unittest.TestCase):
    def test_cagr_monthly(self):
        # 1 个月 +10% ⇒ 年化 (1.1^12 - 1) = 213.84%
        self.assertAlmostEqual(cagr_monthly([[0, 100.0], [1, 110.0]]), 213.84, places=2)

    def test_monthly_curve_keeps_last(self):
        m = monthly_curve(["20260102", "20260130", "20260202"],
                          [100.0, 110.0, 120.0])
        self.assertEqual(m, [["20260130", 110.0], ["20260202", 120.0]])


if __name__ == "__main__":
    unittest.main()
