# -*- coding: utf-8 -*-
"""题材闸门与执行口径的纯函数测试（2026-11-13）。"""
import unittest

from engine.theme_pick import buy_blocked_layer, theme_gate_ok


class ThemeGateTests(unittest.TestCase):
    def test_pass(self):
        self.assertTrue(theme_gate_ok({"above_ma20": True, "limit_count": 5,
                                       "broken_ratio": 0.17}))

    def test_below_ma20_blocks(self):
        self.assertFalse(theme_gate_ok({"above_ma20": False, "limit_count": 10,
                                        "broken_ratio": 0.0}))

    def test_too_few_limits_blocks(self):
        self.assertFalse(theme_gate_ok({"above_ma20": True, "limit_count": 1,
                                        "broken_ratio": 0.0}))

    def test_broken_ratio_blocks(self):
        self.assertFalse(theme_gate_ok({"above_ma20": True, "limit_count": 5,
                                        "broken_ratio": 0.5}))

    def test_missing_metrics_blocks(self):
        self.assertFalse(theme_gate_ok(None))
        self.assertFalse(theme_gate_ok({}))

    def test_block_layer_precedence(self):
        # ★ 2026-11-14：数据缺失必须与「闸门拦住」分开，优先级：未绑定 > 数据缺失 > 闸门 > 阶段
        self.assertEqual(buy_blocked_layer(unbound=True, data_missing=True,
                                          gate_ok=False, stage_ok=False),
                         "theme_unbound")
        self.assertEqual(buy_blocked_layer(data_missing=True, gate_ok=False),
                         "theme_data_missing")
        self.assertEqual(buy_blocked_layer(gate_ok=False), "theme_gate")
        self.assertEqual(buy_blocked_layer(stage_ok=False), "theme_stage")
        self.assertEqual(buy_blocked_layer(), "ok")


if __name__ == "__main__":
    unittest.main()
