# -*- coding: utf-8 -*-
"""最新页角色与配置指纹测试（2026-11-17）。"""
import unittest

from config.production import CONTRACT
from engine.pick import latest_html_name
from scripts.daily_panorama import _pick_html_path


class ArtifactRoleTests(unittest.TestCase):
    def test_latest_name(self):
        self.assertEqual(latest_html_name("preopen"), "pick-latest.html")
        self.assertEqual(latest_html_name("intraday"), "pick-intraday-latest.html")
        self.assertEqual(latest_html_name("auction"), "pick-intraday-latest.html")
        self.assertEqual(latest_html_name("closed"), "pick-close-latest.html")

    def test_daily_panorama_path_exists(self):
        self.assertTrue(_pick_html_path().endswith("pick-latest.html"))

    def test_contract_gate_flags(self):
        self.assertIn("theme_gate_enabled", CONTRACT)
        self.assertIn("stage_gate_enabled", CONTRACT)
        self.assertIn("market_theme_top_k", CONTRACT)
        self.assertIn("exec_stop_pct", CONTRACT)


if __name__ == "__main__":
    unittest.main()
