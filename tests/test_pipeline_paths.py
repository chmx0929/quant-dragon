# -*- coding: utf-8 -*-
"""三条离线路径：1 候选 / 0 候选（阶段拦）/ 等权仓位。"""
import unittest

import scripts.build_playbook as PB
from config.production import CONTRACT


def item(code, risk=50.0, feasible=True):
    return {"ts_code": code, "name": code, "last_close": 10.0,
            "route": "低吸(未涨停放量)", "buy_low": 9.7, "buy_high": 10.0,
            "stop_loss": 5.0, "take_profit_1": 12.0, "take_profit_2": 13.0,
            "rr_ratio": 1.0, "feasible": feasible, "verdict": "",
            "metrics": {"risk_pct": risk, "reward_pct": 20.0}}


def pick(buy_allowed=True):
    return {"themes": {"T1": {"stage_cn": "发酵期" if buy_allowed else "退潮期",
                             "buy_allowed": buy_allowed,
                             "metrics": {"limit_count": 3, "max_boards": 2,
                                         "vol_ratio_5v20": 1.1},
                             "picks": [item("600001.SH")]}}}


class PipelinePathTests(unittest.TestCase):
    def test_one_candidate_equal_weight(self):
        o = PB.build_orders(pick(True), {}, 100000.0, per_theme=0, daily_top_n=0)
        self.assertEqual(len(o["rows"]), 1)
        r = o["rows"][0]
        self.assertAlmostEqual(r["w_target_pct"], CONTRACT["position_pct"], places=2)
        self.assertEqual(r["position_mode"], "equal_weight")
        self.assertIn("账户", r["risk_warning"])
        self.assertGreater(r["est_loss_pct_of_acct"], 2)

    def test_stage_gate_switch(self):
        """阶段闸门开/关两种口径都要成立（2026-11-17 用户决定关闭）。"""
        from config.strategy import STAGE_GATE_ENABLED
        o = PB.build_orders(pick(False), {}, 100000.0, per_theme=0, daily_top_n=0)
        if STAGE_GATE_ENABLED:
            self.assertEqual(o["rows"], [])
            self.assertTrue(any(d["drop_reason"].startswith("题材处于") for d in o["dropped"]))
        else:
            self.assertEqual(len(o["rows"]), 1)
            self.assertFalse(any(d["drop_reason"].startswith("题材处于") for d in o["dropped"]))

    def test_contract_hash(self):
        self.assertEqual(CONTRACT["max_pos"], 1)
        self.assertEqual(CONTRACT["position_mode"], "equal_weight")


if __name__ == "__main__":
    unittest.main()
