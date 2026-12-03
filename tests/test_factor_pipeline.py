# -*- coding: utf-8 -*-
"""`_build_rows` 编排层的合成数据测试（不联网、不读大盘缓存）。

作用：锁住「取截面 → 调纯函数 → 拼行」这条链路。
2026-11-12 把 190 行内联公式拆到 `quant/factors/{price,context}.py` 时，
如果不加这层测试，公式抽错（窗口边界、单位、缺失默认值）只能等到
下一次完整回测才会暴露，而单次回测的噪声（σ≈13.8pp）根本分辨不出来。
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

import numpy as np

from quant.factors import price as PF
from scripts import excess_model as EM

CODE = "600000.SH"
THEME = "测试题材"
N = 30
K = 20          # 需要 20 根历史 bar 才能算 MA20/RSI14 等因子


def fixture():
    days = [f"2026-03-{i + 1:02d}" for i in range(N)]
    closes = [10 + 0.05 * i + (0.2 if i % 4 == 0 else 0) for i in range(N)]
    amounts = [1_000_000 + 20_000 * i for i in range(N)]
    highs = [c + 0.15 for c in closes]
    lows = [c - 0.15 for c in closes]
    pcts = [0.0] + [(closes[i] / closes[i - 1] - 1) * 100 for i in range(1, N)]

    mkt = {}
    for i, d in enumerate(days):
        pc = closes[i - 1] if i else closes[0]
        mkt[d] = {CODE: {"open": pc, "pre_close": pc, "close": closes[i],
                         "pct_chg": pcts[i], "amount": amounts[i] / 1000,
                         "turnover_rate": 3.0, "circ_mv": 800_000.0}}
    hist = {CODE: {"idx": list(range(N)), "c": closes, "amt": amounts,
                   "h": highs, "l": lows, "pc": pcts}}
    idxmap = {days[i]: {"open": 100.0, "pct_chg": 0.5} for i in range(K, K + 4)}
    plan = {K: [{"code": CODE, "theme": THEME, "atr": 0.3, "entry_mid": 10.5}]}
    lims = {d: set() for d in days}
    regime = {d: "up" for d in days}
    return days, mkt, hist, idxmap, plan, lims, regime, closes, amounts, highs, lows


def aux_fixture(days):
    """最小扩展面板：PE 矩阵 / 资金流 / 财务 PIT / 行业。"""
    return {
        "pe": {"dates": days, "codes": [CODE],
               "mat": np.asarray([[10.0 + i] for i in range(len(days))])},
        "pe_date": {d: i for i, d in enumerate(days)},
        "pe_code": {CODE: 0},
        "flow": {d: {CODE: {"lg": 1.0, "elg": 2.0, "sm": -1.0}} for d in days},
        "fin": {CODE: [[days[0], 10.0, 100.0, 120.0]]},
        "fin_dates": {CODE: [days[0]]},
        "ind": {CODE: "银行"},
    }


class BuildRowsTests(unittest.TestCase):
    def setUp(self):
        (self.days, self.mkt, self.hist, self.idxmap, self.plan,
         self.lims, self.regime, self.closes, self.amounts,
         self.highs, self.lows) = fixture()
        self.mf = patch.object(EM, "_mf_panel", return_value={})
        self.mf.start()
        self.addCleanup(self.mf.stop)

    def _run(self, aux=None, horizons=None):
        return EM._build_rows(self.days, self.mkt, self.lims, {THEME: {CODE}},
                              self.hist, self.plan, self.idxmap, self.regime,
                              gate=None, aux=aux, horizons=horizons)

    def test_base_features_match_pure_functions(self):
        rows = self._run()
        self.assertEqual(list(rows), [K])
        r = rows[K][0]
        p = K
        self.assertAlmostEqual(r["dist20"], PF.dist_ma_pct(self.closes, p))
        self.assertAlmostEqual(r["ma20_abs"], abs(r["dist20"]))
        self.assertAlmostEqual(r["lnamt"], PF.log_amount(self.amounts, p))
        self.assertAlmostEqual(r["vr"], PF.vol_ratio(self.amounts, p))
        self.assertAlmostEqual(r["mom3"], PF.momentum(self.closes, p, 3))
        self.assertAlmostEqual(r["ret5"], PF.momentum(self.closes, p, 5))
        self.assertAlmostEqual(r["close_pos"],
                               PF.close_position(self.closes, self.highs, self.lows, p))

    def test_label_and_rank(self):
        r = self._run()[K][0]
        # T+1 开盘 = closes[K]，T+3 开盘 = closes[K+2]（无跳空、无除权）
        self.assertAlmostEqual(r["stock_ret"], self.closes[K + 2] / self.closes[K] - 1)
        self.assertAlmostEqual(r["excess"], r["stock_ret"])   # 指数两日开盘相同 ⇒ 0
        self.assertEqual(r["c3_rank"], 0.0)                   # 单行截面
        self.assertEqual(r["signal_date"], self.days[K])

    def test_extended_features_present(self):
        rows = self._run(aux=aux_fixture(self.days))
        r = rows[K][0]
        for name in ("pe_ttm", "lg", "elg", "sm", "roe", "ocf_to_np",
                     "ind_rel", "breadth", "lu_ratio",
                     "mom5", "mom10", "mom20", "vol20", "skew20", "rsi14",
                     "boll_pos", "new_high20", "amt_ratio", "pe_pct",
                     "ind_mom5", "lg_days", "net_inflow_5d"):
            self.assertIn(name, r)
        self.assertAlmostEqual(r["roe"], 10.0)
        self.assertAlmostEqual(r["ocf_to_np"], 1.2)
        self.assertAlmostEqual(r["pe_ttm"], 10.0 + K)
        self.assertAlmostEqual(r["ind_mom5"], self.closes[K] / self.closes[K - 5] - 1)
        self.assertTrue(0.0 <= r["pe_pct"] <= 1.0)

    def test_missing_aux_keeps_base_only(self):
        r = self._run(aux=None)[K][0]
        self.assertNotIn("mom5", r)
        self.assertNotIn("pe_ttm", r)

    def test_multi_horizon_labels(self):
        r = self._run(horizons=(2, 3, 5))[K][0]
        self.assertAlmostEqual(r["excess_3"], r["excess"])
        # T+1 开盘 = closes[K]；T+h 开盘 = closes[K+h-1]
        self.assertAlmostEqual(r["stock_ret_2"], self.closes[K + 1] / self.closes[K] - 1)
        self.assertAlmostEqual(r["stock_ret_5"], self.closes[K + 4] / self.closes[K] - 1)
        self.assertIn("excess_5", r)

    def test_candidate_fields_injected(self):
        aux = aux_fixture(self.days)
        aux["alt"] = {}          # 没有候选面板时也必须补齐 23 个键（NaN）
        r = self._run(aux=aux)[K][0]
        from quant.factors.altdata import CANDIDATE_NAMES
        for name in CANDIDATE_NAMES:
            self.assertIn(name, r)

    def test_horizon_1_is_rejected(self):
        r = self._run(horizons=(1, 3))[K][0]
        self.assertNotIn("excess_1", r)   # 同日开盘恒为 0，不生成
        self.assertIn("excess_3", r)


if __name__ == "__main__":
    unittest.main()
