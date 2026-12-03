# -*- coding: utf-8 -*-
"""生产契约与题材阻塞层测试（2026-11-14）。"""
import unittest

from config.production import CONTRACT, CONTRACT_HASH, validate
from engine.theme_pick import buy_blocked_layer


class ProductionContractTests(unittest.TestCase):
    def test_contract_consistent(self):
        self.assertEqual(validate(), [])
        self.assertEqual(CONTRACT["max_pos"], 1)
        self.assertEqual(CONTRACT["position_mode"], "equal_weight")
        self.assertAlmostEqual(CONTRACT["max_pos"] * CONTRACT["position_pct"], 100.0, places=2)
        self.assertEqual(CONTRACT["daily_top_n"], 1)
        self.assertEqual(CONTRACT["hold_days"], 1)

    def test_hash(self):
        self.assertEqual(len(CONTRACT_HASH), 12)

    def test_blocked_layers(self):
        self.assertEqual(buy_blocked_layer(unbound=True), "theme_unbound")
        self.assertEqual(buy_blocked_layer(data_missing=True), "theme_data_missing")
        self.assertEqual(buy_blocked_layer(gate_ok=False), "theme_gate")
        self.assertEqual(buy_blocked_layer(stage_ok=False), "theme_stage")
        self.assertEqual(buy_blocked_layer(), "ok")


if __name__ == "__main__":
    unittest.main()
