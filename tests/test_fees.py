# -*- coding: utf-8 -*-
"""费率模型的数值断言（2026-11-02 审计 B1-1）。

为什么单独建这个文件
--------------------
`config/fees.py` 决定**所有回测收益数字**（往返成本直接扣在每笔交易上），
但在补这份测试之前，全库对它的断言数是 **0** —— 唯一相关的一项
（`selftest.py:3234`）只验证源码里出现过 `"config.fees"` 这个字符串。

一处符号/单位写反（% ↔ 小数、单边 ↔ 双边）会让所有回测收益率整体平移，
而报告仍然自洽、仍然好看。这里用最小成本锁住 8 条铁律：

1. 佣金最低 5 元（金额低于盈亏平衡点 58,548 元时按 5 元收）
2. 佣金率 万分之 0.854 ⇒ 100 万元成交额收 85.4 元
3. 印花税只在卖出单边收 0.05%
4. 沪市过户费 0.001%/边，深市为 0
5. 滑点 0.15%/边，买卖各一次
6. buy_cash / sell_cash 的方向（买入多付、卖出少收）
7. round_trip_pct 在盈亏平衡点两侧的单调性
8. 平方根冲击模型的退化行为（adv=0 时只剩半价差）
"""
from __future__ import annotations

import math
import unittest

from config import fees


class CommissionTests(unittest.TestCase):
    def test_minimum_five_yuan_kicks_in_below_break_even(self):
        """1,000 元成交额：0.0854 元 < 5 元 ⇒ 按最低 5 元收。"""
        self.assertEqual(fees.commission(1_000), 5.0)

    def test_break_even_notional_is_exactly_five_yuan(self):
        """盈亏平衡额 = 5 / 0.0000854 = 58,548 元（这个数是文档里写死的铁律）。"""
        self.assertAlmostEqual(fees.BREAK_EVEN_NOTIONAL, 58_548.0, places=1)
        self.assertAlmostEqual(fees.commission(fees.BREAK_EVEN_NOTIONAL), 5.0, places=6)

    def test_one_million_notional(self):
        """100 万元：1e6 × 0.0000854 = 85.4 元（最低 5 元不再生效）。"""
        self.assertAlmostEqual(fees.commission(1_000_000), 85.4, places=6)


class TransferFeeTests(unittest.TestCase):
    def test_shanghai_has_transfer_fee(self):
        self.assertAlmostEqual(fees.transfer_fee(1_000_000, "600000.SH"), 10.0, places=6)

    def test_shenzhen_has_no_separate_transfer_fee(self):
        """深市过户费已含在佣金里 ⇒ 单列项必须为 0，否则会重复扣。"""
        self.assertEqual(fees.transfer_fee(1_000_000, "000001.SZ"), 0.0)


class RoundTripTests(unittest.TestCase):
    def test_buy_pays_more_than_notional(self):
        """买入占用现金 = 成交额 + 佣金 + 过户费 + 滑点，必然大于成交额。"""
        self.assertGreater(fees.buy_cash(1_000_000, "600000.SH"), 1_000_000)

    def test_sell_receives_less_than_notional(self):
        self.assertLess(fees.sell_cash(1_000_000, "600000.SH"), 1_000_000)

    def test_buy_side_composition(self):
        """100 万元沪市买入 = 1e6 + 85.4(佣金) + 10(过户) + 1500(滑点)。"""
        self.assertAlmostEqual(fees.buy_cash(1_000_000, "600000.SH"),
                               1_001_595.4, places=4)

    def test_sell_side_composition(self):
        """100 万元沪市卖出 = 1e6 − 85.4 − 10 − 500(印花) − 1500(滑点)。"""
        self.assertAlmostEqual(fees.sell_cash(1_000_000, "600000.SH"),
                               997_904.6, places=4)

    def test_stamp_tax_is_sell_side_only(self):
        """买卖差额必须等于「佣金×2 + 过户费×2 + 印花税 + 滑点×2」。"""
        notional = 1_000_000.0
        diff = fees.buy_cash(notional, "600000.SH") - fees.sell_cash(notional, "600000.SH")
        expect = (2 * fees.commission(notional)
                  + 2 * fees.transfer_fee(notional, "600000.SH")
                  + notional * fees.STAMP_TAX
                  + 2 * notional * fees.SLIPPAGE)
        self.assertAlmostEqual(diff, expect, places=4)

    def test_round_trip_pct_matches_cash_model(self):
        """往返成本% 必须能由 buy_cash/sell_cash 复算出来（防止两套口径漂移）。"""
        notional = 1_000_000.0
        expect = (fees.buy_cash(notional, "600000.SH")
                  - fees.sell_cash(notional, "600000.SH")) / notional * 100
        self.assertAlmostEqual(fees.round_trip_pct(notional), expect, places=9)

    def test_small_orders_are_relatively_more_expensive(self):
        """最低 5 元让费率非线性：1 万元的往返成本率必须高于 100 万元。"""
        self.assertGreater(fees.round_trip_pct(10_000), fees.round_trip_pct(1_000_000))

    def test_zero_notional_is_not_a_division_error(self):
        self.assertEqual(fees.round_trip_pct(0), 0.0)


class ImpactTests(unittest.TestCase):
    def test_half_spread_at_ten_yuan(self):
        """10 元股价、1 分钱 tick ⇒ 单边半档 = 5bp。"""
        self.assertAlmostEqual(fees.half_spread_bps(10.0), 5.0, places=6)

    def test_impact_degrades_to_half_spread_without_adv(self):
        """adv=0 时不应除零，退化为半价差。"""
        self.assertAlmostEqual(fees.impact_bps(10.0, 1e5, 0.0, 2.0),
                               fees.half_spread_bps(10.0), places=6)

    def test_impact_grows_with_participation_rate(self):
        """参与率越高冲击越大（平方根定律的基本方向）。"""
        small = fees.impact_bps(10.0, 1e4, 1e8, 2.0)
        large = fees.impact_bps(10.0, 1e7, 1e8, 2.0)
        self.assertGreater(large, small)

    def test_impact_model_matches_sqrt_law(self):
        """逐项复算：半价差 + k × 日波动(bp) × sqrt(参与率)。"""
        price, notional, adv, sigma, k = 10.0, 1e6, 5e7, 3.0, 1.0
        part = notional / adv
        expect = fees.half_spread_bps(price) + k * (sigma * 100.0) * math.sqrt(part)
        self.assertAlmostEqual(fees.impact_bps(price, notional, adv, sigma), expect, places=9)


if __name__ == "__main__":
    unittest.main()
