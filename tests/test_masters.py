# -*- coding: utf-8 -*-
"""大佬经验评分卡单测（2026-11-16，九位大佬版）。

锁五件事：
  1. 数据不足 / 无规则成立时返回 None（不硬凑信号）
  2. 单条规则命中时按 0.8 折（不能被当成「多位大佬共识」）
  3. 多位规则同时成立时不再打折，且分数更高
  4. A 股本土规则的行为：段永平/张磊/陈小群 各自的 gating
  5. percentile_map 的分位方向（越大越靠前）
"""
from quant.screen.masters import (MASTERS, industry_momentum, percentile_map,
                                  score_masters)


def _q(close=11.0, pct=5.0, amount=30000.0, turnover=1.0, circ=10.0):
    """amount 千元、circ_mv 万元（circ 以亿为单位传入）。"""
    return {"close": close, "pct_chg": pct, "amount": amount,
            "turnover_rate": turnover, "circ_mv": circ * 1e4}


def _breakout():
    """20 天横盘 10 元 + 当日放量突破到 11 元。"""
    return [10.0] * 20 + [11.0], [100.0] * 20 + [300.0]


def test_insufficient_history_returns_none():
    assert score_masters(_q(), [10.0] * 20, [100.0] * 20) is None


def test_flat_market_returns_none():
    closes = [10.0] * 21
    amts = [100.0] * 21
    assert score_masters(_q(close=10.0, pct=0.0), closes, amts) is None


def test_single_master_is_discounted():
    closes, amts = _breakout()
    r = score_masters(_q(turnover=1.0, circ=10.0), closes, amts)
    assert r is not None
    assert r["hits"] == 1 and r["masters"] == ["利弗莫尔"]
    assert r["score"] == 80.0            # 利弗莫尔满分 100 x 0.8 折


def test_two_masters_no_discount_and_higher():
    closes, amts = _breakout()
    r = score_masters(_q(turnover=1.0, circ=150.0), closes, amts)
    assert r is not None and r["hits"] >= 2
    assert "巴菲特" in r["masters"]
    assert r["score"] > 80.0


def test_fengliu_is_contrarian():
    closes, amts = _breakout()
    r = score_masters(_q(turnover=7.0, circ=150.0), closes, amts)
    assert r is not None
    assert r["detail"]["fengliu"] == 0.0


def test_duan_requires_big_cap_and_low_turnover():
    closes, amts = _breakout()
    ok = score_masters(_q(turnover=3.0, circ=500.0), closes, amts)
    assert ok is not None and "段永平" in ok["masters"]
    small = score_masters(_q(turnover=3.0, circ=100.0), closes, amts)
    assert small is None or "段永平" not in small["masters"]
    hot = score_masters(_q(turnover=12.0, circ=500.0), closes, amts)
    assert hot is None or "段永平" not in hot["masters"]


def test_zhang_needs_industry_momentum():
    closes = [10.0] * 20 + [10.5]
    amts = [100.0] * 21
    up = score_masters(_q(close=10.5, pct=5.0, turnover=7.0, circ=150.0), closes, amts,
                       mom20_pct=0.70, industry_mom=0.05)
    assert up is not None and "张磊" in up["masters"]
    down = score_masters(_q(close=10.5, pct=5.0, turnover=7.0, circ=150.0), closes, amts,
                         mom20_pct=0.70, industry_mom=-0.01)
    assert down is None or "张磊" not in down["masters"]


def test_chen_is_reversal_limit_up_with_sentiment_gate():
    closes = [10.0] * 19 + [9.9, 10.9]      # 昨跌 -1%，今涨停 +10.1%
    amts = [100.0] * 20 + [500000.0]        # 5 亿（amount 单位：千元）
    r = score_masters(_q(close=10.9, pct=10.1, amount=500000.0, turnover=10.0, circ=100.0),
                      closes, amts, market_ctx={"limit_up": 60, "up_ratio": 0.5})
    assert r is not None and "陈小群" in r["masters"]
    cold = score_masters(_q(close=10.9, pct=10.1, amount=500000.0, turnover=10.0, circ=100.0),
                         closes, amts, market_ctx={"limit_up": 10, "up_ratio": 0.2})
    assert cold is None or "陈小群" not in cold["masters"]


def test_zhao_needs_second_board():
    closes = [10.0] * 19 + [11.0, 12.1]     # 连续两天涨停（+10% / +10%）
    amts = [100.0] * 20 + [500000.0]
    r = score_masters(_q(close=12.1, pct=10.0, amount=500000.0, turnover=10.0, circ=100.0),
                      closes, amts)
    assert r is not None and "赵老哥" in r["masters"]


def test_percentile_map_direction():
    pm = percentile_map({"a": 1.0, "b": 3.0, "c": 2.0})
    assert pm["a"] == 0.0 and pm["b"] == 1.0 and pm["c"] == 0.5
    assert percentile_map({}) == {}


def test_industry_momentum_median():
    moms = {"a": 0.01, "b": 0.03, "c": -0.02, "d": 0.10}
    ind = {"a": "X", "b": "X", "c": "Y", "d": "Y"}
    im = industry_momentum(moms, ind)
    assert abs(im["X"] - 0.02) < 1e-9 and abs(im["Y"] - 0.04) < 1e-9


def test_weights_sum_to_one():
    assert abs(sum(m["weight"] for m in MASTERS) - 1.0) < 1e-9

def test_duan_uses_pit_quality_when_available():
    closes, amts = _breakout()
    weak = score_masters(_q(turnover=3.0, circ=500.0), closes, amts,
                         fund={"roe_pct": 0.30, "debt": 30.0, "ocfps": 1.0, "np_margin": 10.0})
    assert weak is None or "段永平" not in weak["masters"]
    strong = score_masters(_q(turnover=3.0, circ=500.0), closes, amts,
                           fund={"roe_pct": 0.90, "debt": 30.0, "ocfps": 1.0, "np_margin": 10.0})
    assert strong is not None and "段永平" in strong["masters"]


def test_buffett_uses_pit_quality_when_available():
    closes, amts = _breakout()
    weak = score_masters(_q(turnover=1.0, circ=150.0), closes, amts,
                         fund={"roe_pct": 0.50, "debt": 30.0, "ocfps": 1.0})
    assert weak is None or "巴菲特" not in weak["masters"]
    strong = score_masters(_q(turnover=1.0, circ=150.0), closes, amts,
                           fund={"roe_pct": 0.90, "debt": 30.0, "ocfps": 1.0})
    assert strong is not None and "巴菲特" in strong["masters"]


def test_lynch_uses_real_peg_when_available():
    closes, amts = _breakout()
    expensive = score_masters(_q(turnover=7.0, circ=150.0), closes, amts,
                              fund={"pe": 40.0, "growth": 10.0})
    assert expensive is None or "彼得·林奇" not in expensive["masters"]
    cheap = score_masters(_q(turnover=7.0, circ=150.0), closes, amts,
                          fund={"pe": 15.0, "growth": 20.0})
    assert cheap is not None and "彼得·林奇" in cheap["masters"]


def test_family_score_splits_opposite_styles():
    from quant.screen.masters import FAMILIES, family_score
    # 只命中趋势族：价值族必须为空（方向相反，不能互相抵消）
    detail = {"livermore": 90.0, "oneil": 80.0, "duan": 0.0, "buffett": 0.0,
              "lynch": 0.0, "zhang": 0.0, "fengliu": 0.0, "chen": 0.0, "zhao": 0.0}
    trend = family_score(detail, "trend")
    assert trend is not None and trend["hits"] == 2 and "利弗莫尔" in trend["masters"]
    assert family_score(detail, "value") is None
    assert family_score(detail, "emotion") is None
    assert set(FAMILIES) == {"value", "trend", "emotion"}


def test_family_score_single_hit_discount():
    from quant.screen.masters import family_score
    only_duan = {"duan": 100.0, "buffett": 0.0, "lynch": 0.0}
    r = family_score(only_duan, "value")
    assert r is not None and r["hits"] == 1 and r["score"] == 80.0
    both = {"duan": 100.0, "buffett": 60.0, "lynch": 0.0}
    r2 = family_score(both, "value")
    assert r2 is not None and r2["hits"] == 2 and r2["score"] > 80.0
