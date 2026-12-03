# -*- coding: utf-8 -*-
"""资金流一票否决的纯函数测试（2026-11-14）。"""
import unittest
from unittest.mock import patch

from quant.flow import moneyflow as MF


class FlowVetoTests(unittest.TestCase):
    @staticmethod
    def _res():
        return {
            "themes": {
                "T1": {"picks": [
                    {"ts_code": "600001.SH", "feasible": True},
                    {"ts_code": "600002.SH", "feasible": False},
                ]},
                "T2": {"picks": [{"ts_code": "600003.SH", "feasible": True}]},
            },
            "buy_recommendations": [{"ts_code": "600004.SH"}],
        }

    def test_veto_and_unknown(self):
        calls = []

        def fake(code, as_of):
            calls.append(code)
            return {"600001.SH": -0.5, "600003.SH": -0.1, "600004.SH": None}.get(code)

        with patch.object(MF, "outflow_ratio", side_effect=fake):
            veto, meta = MF.flow_veto_candidates(self._res(), "20261114")
        self.assertEqual(veto, {"600001.SH"})
        self.assertEqual(meta["checked"], 3)       # 不可下单的 600002 不查
        self.assertEqual(meta["unknown"], 1)       # 600004 取数失败
        self.assertNotIn("600002.SH", calls)
        self.assertEqual(meta["threshold_pct"], MF.OUTFLOW_TH_PCT)

    def test_no_candidates(self):
        veto, meta = MF.flow_veto_candidates({"themes": {}, "buy_recommendations": []}, "20261114")
        self.assertEqual(veto, set())
        self.assertEqual(meta["checked"], 0)


if __name__ == "__main__":
    unittest.main()