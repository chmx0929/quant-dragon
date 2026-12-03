# -*- coding: utf-8 -*-
"""因子注册表与纯函数的契约测试（离线、秒级）。

这些断言对应两类真实缺陷：
1. 手写因子集合与分组字典不同步（`net_inflow_5d` 漏组、37 维标成 36 维）；
2. 量价公式在重构时被「顺手统一口径」（均额窗口含/不含当日、样本/总体标准差）。
"""
from __future__ import annotations

import math
import statistics
import unittest

import numpy as np

from quant.factors import audit, spec_of
from quant.factors.spec import (FACTOR_GROUPS, FEATURES_CANDIDATES, FEATURES_EXT,
                                FEATURES_FULL, FEATURES_PROD, FEATURES_RESEARCH,
                                FEATURES_SEL, FEATURES_V2)
from quant.factors import altdata as AD
from quant.factors import context as CF
from quant.factors import price as PF


class RegistryTests(unittest.TestCase):
    def test_audit_clean(self):
        rep = audit()
        self.assertTrue(rep["ok"], rep["issues"])

    def test_feature_counts(self):
        self.assertEqual(len(FEATURES_PROD), 13)
        self.assertEqual(len(FEATURES_EXT), 24)
        self.assertEqual(len(FEATURES_V2), 37)   # 2026-11-12 加入 net_inflow_5d 后
        self.assertEqual(len(FEATURES_FULL), 19)

    def test_every_v2_factor_has_group(self):
        grouped = {n for names in FACTOR_GROUPS.values() for n in names}
        self.assertEqual(set(FEATURES_V2) - grouped, set(),
                         "V2 因子必须全部归组，否则消融会漏因子")

    def test_group_sizes(self):
        self.assertEqual({k: len(v) for k, v in FACTOR_GROUPS.items()},
                         {"base": 13, "value": 2, "flow": 7, "fin": 2, "ind": 4, "price": 9})

    def test_sets_are_subsets(self):
        self.assertTrue(set(FEATURES_PROD) <= set(FEATURES_EXT))
        self.assertTrue(set(FEATURES_EXT) <= set(FEATURES_V2))
        self.assertTrue(set(FEATURES_SEL) <= set(FEATURES_V2))

    def test_unknown_factor_fails_closed(self):
        with self.assertRaises(KeyError):
            spec_of("not_a_factor")

    def test_net_inflow_missing_policy_documented(self):
        # 缺面板时填 0，与真实 0 不可区分：这是已知口径缺陷，必须显式记录
        self.assertEqual(spec_of("net_inflow_5d").missing, "zero")


class PriceFactorTests(unittest.TestCase):
    def setUp(self):
        # 25 天，确定性地构造趋势 + 波动
        self.cl = [10 + 0.1 * i + (0.3 if i % 3 == 0 else 0) for i in range(25)]
        self.hi = [c + 0.2 for c in self.cl]
        self.lo = [c - 0.2 for c in self.cl]
        self.am = [1_000_000 + 10_000 * i for i in range(25)]
        self.p = 24

    def test_ma_and_dist(self):
        m = sum(self.cl[5:25]) / 20
        self.assertAlmostEqual(PF.ma(self.cl, self.p), m)
        self.assertAlmostEqual(PF.dist_ma_pct(self.cl, self.p), (self.cl[-1] / m - 1) * 100)

    def test_vol_ratio_uses_prior_five_days(self):
        a5 = sum(self.am[19:24]) / 5          # 不含当日
        self.assertAlmostEqual(PF.vol_ratio(self.am, self.p), self.am[24] / a5)

    def test_close_position_edges(self):
        self.assertAlmostEqual(PF.close_position(self.cl, self.hi, self.lo, self.p),
                               (self.cl[-1] - self.lo[-1]) / (self.hi[-1] - self.lo[-1]))
        flat = [10.0] * 25
        self.assertEqual(PF.close_position(flat, flat, flat, 24), 0.5)

    def test_momentum(self):
        self.assertAlmostEqual(PF.momentum(self.cl, self.p, 5),
                               (self.cl[24] / self.cl[19] - 1) * 100)
        self.assertAlmostEqual(PF.momentum(self.cl, self.p, 20),
                               (self.cl[24] / self.cl[4] - 1) * 100)

    def test_vol_matches_sample_stdev(self):
        rets = [self.cl[j] / self.cl[j - 1] - 1 for j in range(5, 25)]
        self.assertAlmostEqual(PF.realized_vol(self.cl, self.p), statistics.stdev(rets) * 100)

    def test_rsi_bounds_and_flat(self):
        self.assertTrue(0 <= PF.rsi(self.cl, self.p) <= 100)
        flat = [10.0] * 25
        self.assertEqual(PF.rsi(flat, 24), 50.0)

    def test_boll_and_new_high(self):
        m = PF.ma(self.cl, self.p)
        sd = statistics.stdev(self.cl[5:25])
        self.assertAlmostEqual(PF.boll_position(self.cl, self.p, m),
                               (self.cl[-1] - (m - 2 * sd)) / (4 * sd))
        self.assertEqual(PF.new_high(self.cl, self.p), 1.0)

    def test_amount_ratio_and_log_amount(self):
        a5 = sum(self.am[19:24]) / 5
        a20 = sum(self.am[4:24]) / 20
        self.assertAlmostEqual(PF.amount_ratio(self.am, self.p), a5 / a20)
        self.assertAlmostEqual(PF.log_amount(self.am, self.p), math.log(a20))


class ContextFactorTests(unittest.TestCase):
    def test_breadth_skips_missing_close(self):
        quotes = {"A": {"close": 10, "pct_chg": 2},
                  "B": {"close": 9, "pct_chg": -1},
                  "C": {"close": None, "pct_chg": 5}}
        ratio, total = CF.breadth(quotes)
        self.assertEqual(total, 2)
        self.assertAlmostEqual(ratio, 0.5)

    def test_industry_median(self):
        quotes = {"A": {"close": 10, "pct_chg": 2}, "B": {"close": 9, "pct_chg": 4},
                  "C": {"close": 8, "pct_chg": 9}}
        ind = {"A": "银行", "B": "银行", "C": None}
        med = CF.industry_median(quotes, ind)
        self.assertEqual(med["银行"], 3)
        self.assertEqual(med["未知"], 9)

    def test_industry_momentum_requires_both_days(self):
        today = {"A": {"close": 11}, "B": {"close": 20}}
        prev = {"A": {"close": 10}, "B": {"close": 0}}
        ind = {"A": "银行", "B": "银行"}
        mom = CF.industry_momentum(today, prev, ind)
        self.assertAlmostEqual(mom["银行"], 0.1)


class CandidateTests(unittest.TestCase):
    def test_registry_is_isolated_from_production(self):
        rep = audit()
        self.assertEqual(rep["n_registered"], 70)
        self.assertEqual(len(FEATURES_CANDIDATES), 27)
        self.assertEqual(len(FEATURES_RESEARCH), 64)
        self.assertEqual(set(FEATURES_CANDIDATES) & set(FEATURES_V2), set())
        for name in FEATURES_CANDIDATES:
            self.assertEqual(spec_of(name).group in
                             ("tech", "quality", "analyst", "chips", "margin", "event", "valuation"), True)

    def test_candidate_features_pit_and_derived(self):
        cols = list(AD.TECH_COLS)
        mat = np.zeros((1, 1, len(cols)), dtype=np.float32)
        vals = {"dmi_adx_bfq": 30, "dmi_pdi_bfq": 60, "dmi_mdi_bfq": 20,
                "cci_bfq": 120, "mfi_bfq": 55, "bias1_bfq": -3,
                "kdj_k_bfq": 80, "kdj_d_bfq": 70, "wr_bfq": 20}
        for k, v in vals.items():
            mat[0, 0, cols.index(k)] = v
        fina_cols = list(AD.FINA_COLS)
        fina_vals = [35.0, 12.0, 40.0, 1.5, 12.0, 8.0, 1.2, 1.5]
        alt = {
            "tech": {"dates": ["20240115"], "codes": ["600000.SH"],
                     "cols": cols, "col_idx": {c: i for i, c in enumerate(cols)},
                     "date_idx": {"20240115": 0}, "code_idx": {"600000.SH": 0},
                     "mat": mat},
            "fina": {"cols": fina_cols, "col_idx": {c: i for i, c in enumerate(fina_cols)},
                     "rows": {"600000.SH": (["20231231"], [fina_vals])}},
            "analyst": {"cols": list(AD.ANALYST_COLS),
                        "rows": {"600000.SH": (["20240101"],
                                               {"rc_cov_30": [5], "rc_org_30": [3],
                                                "rc_eps_rev_90": [0.02],
                                                "rc_buy_30": [0.8]})}},
            "chips": {"20240115": {"600000.SH": (0.12, -0.05)}},
            "margin": {"dates": ["20240108", "20240109", "20240110", "20240111",
                                 "20240112", "20240115"],
                       "pos": {"20240108": 0, "20240109": 1, "20240110": 2,
                               "20240111": 3, "20240112": 4, "20240115": 5},
                       "data": {d: {"600000.SH": 100.0} for d in
                                ["20240108", "20240109", "20240110", "20240111", "20240112"]}
                       | {"20240115": {"600000.SH": 110.0}}},
            "events": {"20240115": {"600000.SH": {"fc_type": 1.0, "fc_pct": 0.35}}},
            "basic": {"dates": ["20240115"], "codes": ["600000.SH"],
                      "cols": ["pb", "ps_ttm", "dv_ttm", "total_mv"],
                      "col_idx": {"pb": 0, "ps_ttm": 1, "dv_ttm": 2, "total_mv": 3},
                      "date_idx": {"20240115": 0}, "code_idx": {"600000.SH": 0},
                      "mat": np.asarray([[[2.0, 4.0, 2.1, 1_000_000.0]]], dtype=np.float32)},
        }
        f = AD.candidate_features(alt, "600000.SH", "20240115")
        self.assertAlmostEqual(f["adx14"], 30)
        self.assertAlmostEqual(f["dmi_dir"], 0.5)
        self.assertAlmostEqual(f["cci14"], 1.2)
        self.assertAlmostEqual(f["kdj_j"], 100)
        self.assertAlmostEqual(f["gross_margin"], 35.0)
        self.assertAlmostEqual(f["ocf_to_eps"], 0.8)
        self.assertAlmostEqual(f["rc_cov_30"], 5)
        self.assertAlmostEqual(f["chip_cost15"], 0.12)
        self.assertAlmostEqual(f["margin_chg_5d"], 0.1)
        self.assertAlmostEqual(f["forecast_pct"], 0.35)
        self.assertAlmostEqual(f["bp"], 0.5, places=5)
        self.assertAlmostEqual(f["sp"], 0.25, places=5)
        self.assertAlmostEqual(f["div_yield"], 2.1, places=5)
        self.assertAlmostEqual(f["ln_total_mv"], math.log(1_000_000.0), places=5)

    def test_missing_panels_are_nan(self):
        f = AD.candidate_features({}, "600000.SH", "20240115")
        self.assertEqual(set(f), set(AD.CANDIDATE_NAMES))
        self.assertTrue(all(math.isnan(v) for v in f.values()))


if __name__ == "__main__":
    unittest.main()
