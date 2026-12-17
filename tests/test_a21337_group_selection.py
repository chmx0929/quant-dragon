"""现行与历史双分支临界值，独立于整段历史行情。"""

import numpy as np
import pytest

from config import a21337 as live
from online.a21337 import model as current, portfolio
from research.a21337.tuned2026 import spec as cfg
from research.a21337.tuned2026 import model
from online.a21337.provider import InputError


def market(**overrides):
    return dict(
        dict(above20=0.5, sentiment=70, limit_up=80, market_vol=1.11, advance=0.51),
        **overrides,
    )


def features():
    x = np.zeros((4, 36), dtype=float)
    x[:, [0, 2, 4, 5, 6, 7, 8, 9, 12, 15, 19, 25, 28, 29, 30, 32, 33]] = (
        4,
        5,
        10,
        2,
        0.75,
        2,
        3,
        1.2,
        2,
        1,
        4,
        0.5,
        0.2,
        0.2,
        2,
        2,
        0.5,
    )
    return x


@pytest.mark.parametrize(
    ("model", "cfg"), [(model, cfg), (current, live)], ids=["historical", "active"]
)
def test_exact_switch_no_fallback_and_gate_boundaries(model, cfg):
    assert model.branch(market()) == (cfg.LEADER, True)
    assert model.branch(market(limit_up=79)) == (cfg.LEADER, False)
    assert model.branch(market(sentiment=69)) == (cfg.LEADER, False)
    assert model.branch(market(above20=0.499)) == (cfg.BREAKOUT, True)
    for field, threshold in [("market_vol", 1.1), ("advance", 0.5)]:
        assert model.branch(market(above20=0.49, **{field: threshold})) == (
            cfg.BREAKOUT,
            False,
        )
    with pytest.raises(InputError):
        model.branch(market(above20=np.nan))


@pytest.mark.parametrize(
    ("model", "cfg"), [(model, cfg), (current, live)], ids=["historical", "active"]
)
def test_leader_actual_cut_is_65_and_ranking_is_deterministic(model, cfg):
    x = features()
    ok = np.ones(len(x), bool)
    x[0, 6] = 0.65
    x[1, 28] = 0
    x[2:4, 5] = 3.0
    j, score, counts = model.rank(x, ok, cfg.LEADER)
    assert j == 2 and counts == dict(liquid=4, group=3, technical=2)
    assert score == pytest.approx(2 * 0.75 + 1.2 + 0.35 * 3 + 1 + 0.5 + 0.2 * 0.2)
    ok[2] = False
    assert model.rank(x, ok, cfg.LEADER)[0] == 3


@pytest.mark.parametrize(
    ("model", "cfg"), [(model, cfg), (current, live)], ids=["historical", "active"]
)
def test_platform_and_no_stale_or_future_open_data(model, cfg):
    x = features()
    ok = np.ones(len(x), bool)
    x[0, 15] = 0
    x[1, 9] = 1.1
    x[2, 6] = 0.65
    x[3, [30, 32]] = np.nan
    j, score, _ = model.rank(x, ok, cfg.BREAKOUT)
    assert j == 3 and score == pytest.approx(-5 + 3 + 0.75)
    x[:, 23] = [np.inf, 10, -5, 100]
    assert model.rank(x, ok, cfg.BREAKOUT)[0] == 3
    x[3, 0] = 9.8
    assert model.rank(x, ok, cfg.BREAKOUT)[0] == -1


def test_position_and_pre_ranking_risk():
    x = features()
    panel = model.Panel(
        "20261217",
        np.array(list("ABCD")),
        np.array(list("甲乙丙丁")),
        x,
        np.ones(4, bool),
        np.full((4, 12), -1),
        market(),
    )
    chosen = model.decide(panel, {"A"}, None)
    assert chosen["code"] == "B" and chosen["funnel_counts"]["allowed"] == 3
    blocked = model.decide(panel, {"A"}, {"exit_reason": "已触发"})
    assert not blocked["has_buy"] and blocked["has_sell"] and not blocked["code"]
    panel.market["sentiment"] = 40
    failed = model.decide(panel, {}, None)
    assert not failed["market_gate"] and failed["funnel_counts"]["technical"] == 4
    assert not failed["has_buy"] and failed["funnel_counts"]["market"] == 0


def test_price_dispute_keeps_original_branch_but_suppresses_new_orders():
    panel = current.Panel(
        "20261217",
        np.array(["600001.SH", "600002.SH", "600003.SH", "600004.SH"]),
        np.array(list("甲乙丙丁")),
        features(),
        np.ones(4, bool),
        np.full((4, 12), -1),
        market(),
    )
    accepted = current.decide(panel, {}, portfolio.empty())
    assert accepted["orders"][0]["budget"] == 0.5 and accepted["code"] == "600001.SH"
    paused = current.decide(panel, {}, portfolio.empty(), conflicts=("600004.SH",))
    assert paused["side"] == accepted["side"] and paused["market_gate"]
    assert (
        paused["funnel_counts"]["technical"] == 4
        and not paused["funnel_counts"]["final"]
    )
    assert not paused["orders"] and not paused["has_buy"] and not paused["code"]
    assert "600004.SH" in paused["warning"]
