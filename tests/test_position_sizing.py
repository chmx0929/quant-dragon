# -*- coding: utf-8 -*-
"""单笔风险定仓公式测试（2026-11-14）。"""
import unittest

from config.strategy import position_pct


class PositionSizingTests(unittest.TestCase):
    def test_risk_based(self):
        self.assertAlmostEqual(position_pct(50), 2.0, places=2)
        self.assertAlmostEqual(position_pct(20), 5.0, places=2)
        self.assertAlmostEqual(position_pct(10), 5.0, places=2)  # 触顶

    def test_invalid(self):
        self.assertEqual(position_pct(0), 0.0)
        self.assertEqual(position_pct(-1), 0.0)
        self.assertEqual(position_pct(None), 0.0)


if __name__ == "__main__":
    unittest.main()
