# -*- coding: utf-8 -*-
"""因子有效性评估的统计契约测试（合成数据，离线）。

覆盖四类容易出错的语义：
1. 秩相关方向：因子与标签同向 ⇒ IC 为正，反向 ⇒ 为负；
2. 覆盖度：全 NaN 因子不得被当成「IC=0 的有效因子」；
3. 分位价差：单调因子 Q5−Q1 必须为正，U 型因子价差接近 0；
4. 多重检验：BH q 值必须不小于原始 p 值，且随 p 单调。
"""
from __future__ import annotations

import random
import unittest

from quant.factors import evaluate as EV


def panel(days=12, rows_per_day=20, sign=1.0, noise=0.0, seed=7):
    """构造 rows_by_day：feature 与 excess 的秩关系由 sign 控制。"""
    rng = random.Random(seed)
    rows_by_day, dates = {}, []
    for d in range(days):
        date = f"2026-01-{d + 1:02d}"
        dates.append(date)
        rows = []
        for i in range(rows_per_day):
            x = float(i)
            y = sign * x / rows_per_day + (rng.random() - 0.5) * noise
            rows.append({"f": x, "excess": y})
        rows_by_day[d] = rows
    return rows_by_day, dates


class ICTests(unittest.TestCase):
    def test_positive_signal(self):
        rows, days = panel(sign=1.0)
        series = EV.daily_ic(rows, days, "f")
        self.assertEqual(len(series), len(days))
        self.assertGreater(sum(c for _, c in series) / len(series), 0.9)

    def test_negative_signal(self):
        rows, days = panel(sign=-1.0, noise=0.6)
        rec = EV.evaluate(rows, days, "f", folds=[("all", "2026-01-01", "2026-12-31")])
        self.assertLess(rec["ic"]["mean"], -0.5)
        self.assertLessEqual(rec["ic"]["t_nw"], -2.0)  # 方向为负且显著
        self.assertEqual(rec["strength"], "显著")

    def test_nan_coverage_is_reported(self):
        rows, days = panel()
        for r in rows[0]:
            r["f"] = float("nan")
        cov = EV.coverage(rows, "f")
        self.assertAlmostEqual(cov["ratio"], 11 / 12, places=4)
        rec = EV.evaluate(rows, days, "f")
        self.assertLess(rec["coverage"]["ratio"], 1.0)

    def test_all_nan_has_no_ic(self):
        rows, days = panel()
        for rr in rows.values():
            for r in rr:
                r["f"] = float("nan")
        rec = EV.evaluate(rows, days, "f")
        self.assertEqual(rec["ic"]["n"], 0)
        self.assertEqual(rec["strength"], "无样本")

    def test_market_state_variable_is_not_missing_data(self):
        """同一天所有股票取值相同（如 regime/breadth）⇒ 无横截面差异，不是缺数据。"""
        rows, days = panel()
        for rr in rows.values():
            for r in rr:
                r["f"] = 1.0
        rec = EV.evaluate(rows, days, "f")
        self.assertEqual(rec["ic"]["n"], 0)
        self.assertEqual(rec["variation"]["constant_ratio"], 1.0)
        self.assertEqual(rec["strength"], "无横截面差异")

    def test_fold_split(self):
        rows, days = panel(days=10)
        rec = EV.evaluate(rows, days, "f",
                          folds=[("early", "2026-01-01", "2026-01-05"),
                                 ("late", "2026-01-06", "2026-01-10")])
        self.assertEqual(rec["folds"]["early"]["n"], 5)
        self.assertEqual(rec["folds"]["late"]["n"], 5)


class QuantileTests(unittest.TestCase):
    def test_monotonic_spread_positive(self):
        rows, dates = panel(sign=1.0)
        qp = EV.quantile_profile(rows, "f", q=5)
        self.assertGreater(qp["spread"], 0)
        self.assertAlmostEqual(qp["monotonic"], 1.0, places=6)
        self.assertEqual(qp["q"], 5)

    def test_u_shape_has_no_monotonicity(self):
        rng = random.Random(3)
        rows = {}
        for d in range(10):
            rr = []
            for i in range(25):
                x = i / 24
                y = abs(x - 0.5)  # U 型：两端高、中间低
                rr.append({"f": x, "excess": y + (rng.random() - 0.5) * 0.01})
            rows[d] = rr
        qp = EV.quantile_profile(rows, "f", q=5)
        self.assertLess(abs(qp["spread"]), 0.1)
        self.assertLess(abs(qp["monotonic"]), 0.9)


class DecayTests(unittest.TestCase):
    def _panel(self, horizons=(2, 3, 5, 10)):
        """用确定性置换降低长周期秩相关：h=2/3 保持单调，h=5/10 打乱。"""
        mult = {2: 1, 3: 1, 5: 3, 10: 7}
        rows_by_day, dates = {}, []
        for d in range(12):
            date = f"2026-02-{d + 1:02d}"
            dates.append(date)
            rows = []
            for i in range(20):
                row = {"f": float(i)}
                for h in horizons:
                    row[f"excess_{h}"] = ((i * mult[h]) % 20) / 20
                rows.append(row)
            rows_by_day[d] = rows
        return rows_by_day, dates

    def test_decay_reads_each_horizon(self):
        rows, days = self._panel()
        rec = EV.ic_decay(rows, days, "f", horizons=(2, 3, 5, 10))
        for h in (2, 3, 5, 10):
            self.assertEqual(rec["ic"][str(h)]["n"], 12)
        self.assertAlmostEqual(rec["ic"]["2"]["mean"], 1.0, places=6)
        self.assertLess(rec["ic"]["10"]["mean"], 0.5)   # 一半反转 ⇒ 秩相关显著下降

    def test_half_life_rule(self):
        self.assertEqual(EV._half_life({2: 1.0, 3: 0.7, 5: 0.4, 10: 0.1},
                                       (2, 3, 5, 10)), 5)
        # 首周期本身很弱（0.02），第二周期 0.01 即触发
        self.assertEqual(EV._half_life({2: 0.02, 3: 0.01}, (2, 3)), 3)
        self.assertIsNone(EV._half_life({2: None, 3: 0.1}, (2, 3)))
        self.assertIsNone(EV._half_life({2: 0.0, 3: 0.0}, (2, 3)))

    def test_missing_horizon_is_nan_not_zero(self):
        rows, days = self._panel()
        for rr in rows.values():
            for r in rr:
                r.pop("excess_10")
        rec = EV.ic_decay(rows, days, "f", horizons=(2, 3, 5, 10))
        self.assertEqual(rec["ic"]["10"]["n"], 0)
        self.assertIsNone(rec["ic"]["10"]["mean"])
        self.assertIsNone(rec["decay_ratio"])


class SignificanceTests(unittest.TestCase):
    def test_newey_west_needs_samples(self):
        self.assertIsNone(EV.newey_west_t([0.1] * 5))

    def test_newey_west_positive_for_stable_series(self):
        vals = [0.05 + (0.001 if i % 2 else -0.001) for i in range(40)]
        self.assertGreater(EV.newey_west_t(vals), 10)

    def test_bh_q_values(self):
        p = [0.001, 0.02, 0.04, None, 0.5]
        q = EV.benjamini_hochberg(p)
        self.assertIsNone(q[3])
        for pi, qi in zip(p, q):
            if pi is not None:
                self.assertGreaterEqual(qi, pi)
        self.assertLessEqual(q[0], q[1])
        self.assertLessEqual(q[1], q[2])

    def test_summarize_empty(self):
        rec = EV.summarize_ic([])
        self.assertEqual(rec["n"], 0)
        self.assertIsNone(rec["mean"])


if __name__ == "__main__":
    unittest.main()
