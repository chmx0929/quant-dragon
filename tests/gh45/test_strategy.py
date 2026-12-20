"""GH45 分支、预算、退出、持仓、成交证据与历史逐单回归。"""

from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from config import a21337_gh45 as cfg
from online.a21337 import cli, portfolio as pf, provider as src
from online.a21337.gh45 import account, exits, market, morning, report, strategy
from tests.test_a21337_v4 import panel
from . import parallel
from .__main__ import SOURCE, load, verify


def test_profile_and_rules():
    status = cli.status()
    assert status["profile"] == "a21337_gh45"
    assert status["effective_date"] == "20261221" and status["first_run"] == "20261218"
    assert (
        status["fingerprint"]
        == cfg.FINGERPRINT
        == sha256(json.dumps(cfg.parameters(), sort_keys=True).encode()).hexdigest()[
            :16
        ]
    )
    assert cfg.base.FINGERPRINT == "bf664a9aff884408"
    assert cfg.ORIGIN == "20261216"


def test_frozen_two_origin_reconciliation():
    assert verify() == {
        20230410: dict(orders=229, plans=268, nav=887, triggers=116, deals=52),
        20250116: dict(orders=108, plans=132, nav=456, triggers=61, deals=24),
    }


def test_extract_matches_archived_rows_when_available():
    path = Path("research/renewal_v4_20261220/finalists/details/detail.zip")
    if not path.exists():
        pytest.skip("独立验证包不附完整历史研究")
    assert sha256(path.read_bytes()).hexdigest() == SOURCE
    _, records = load()
    for name, rows in parallel.originals().items():
        pd.testing.assert_frame_equal(
            rows, records[name], check_exact=False, rtol=1e-12, atol=1e-12
        )


@pytest.mark.parametrize(
    ("active", "m1", "percent"),
    [
        (False, 80.0, 95),
        (True, -1e-6, 95),
        (True, -1e-10, 5),
        (True, 0.0, 5),
        (True, 30.0, 5),
    ],
)
def test_fund(active, m1, percent):
    assert strategy.allocation(active, m1) == percent


def signal(side=cfg.LEADER, code="600001.SH"):
    return dict(
        day="20261221",
        code=code,
        name="测试",
        side=side,
        branch=cfg.base.BRANCHES[side].name,
        amount=5.0,
        atr5=3.0,
        a0=0.025,
        group={},
    )


def context(**values):
    return {
        **dict(
            m1=0.0,
            m7=20.0,
            calm=True,
            skip=False,
            cut=False,
            mature=75,
            weak20=dict(premium=0.2, promotion=0.4, damage=0.3),
        ),
        **values,
    }


def test_rank_excludes_today_and_caps_and_rounding():
    assert market.rank([0.0] * 19 + [6.0], 20, 60) == 0
    assert market.rank([0.0] * 20 + [6.0], 20, 60) == 1
    assert market.rank([0.0] * 60 + [2.0] * 60 + [2.0], 20, 60) == 0
    assert market.rank([1.0, 2.0, 3.0, 1.0], 2, 3) == pytest.approx(-2 / 3)
    terms = cfg.TERMS[cfg.FAST][cfg.LEADER]
    loss = [("date", -0.01)] * 12
    assert strategy.quota(terms, loss[:-1], 8, 1, False)["bp"] == 6250
    assert strategy.quota(terms, loss, 8, 1, True)["bp"] == 1562
    assert strategy.quota(terms, loss, 8, 1, False)["bp"] == 3125
    assert strategy.quota(terms, [], None, 0, False)["bp"] == 5000
    assert market.atr(np.zeros((10, 5))) == (None, 0.0)
    memory = dict(recent=[["20261221", True]], amounts=[])
    with pytest.raises(src.InputError):
        strategy.propose(account.empty(), signal(), context(), memory)


def select(p, m, monkeypatch):
    monkeypatch.setattr(market, "volatility", lambda raw, code: (3.0, 0.025))
    d = strategy.select(p, m, [], [], {}, {})
    mem = dict(recent=[["20261218", False]], amounts=[])
    book = account.empty()
    strategy.finish(d, book, mem, p.day)
    return dict(
        **d, account=book, signal_day=p.day, date=p.day, risk_count=0, pending_count=0
    )


@pytest.mark.parametrize(
    ("original", "mature", "skip", "ma", "expected", "count"),
    [
        (69, 69, False, 7.0, 0, 0),
        (70, 69, False, 7.0, 1, 0),
        (69, 70, False, 5.0, 1, 2),
        (70, 70, True, 7.0, 1, 0),
        (70, 70, False, 4.99999, 0, 0),
        (70, 70, False, 5.0, 1, 2),
    ],
)
def test_union_vs_budget_and_no_runner(
    monkeypatch, original, mature, skip, ma, expected, count
):
    p = panel(ma, day="20261221")
    p.market["sentiment"] = original
    d = select(p, context(mature=mature, skip=skip), monkeypatch)
    assert int(bool(d["signal"])) == expected
    assert len(d["orders"]) == count
    assert d["memory"]["recent"][-1] == [p.day, bool(expected)]
    assert d["funnel_counts"]["final"] == int(count > 0)
    if count:
        assert d["orders"][0]["code"] == d["orders"][1]["code"] == p.codes[0]
        assert d["allocation"]["fast_pct"] == 95
        assert d["account"]["wallets"]["fast"]["cash"] == pytest.approx(0.95)
        assert all(o["cap_bp"] == -60 for o in d["orders"])
    else:
        assert not d["allocation"]["reset"]
    rows = report.funnel(d)
    assert len(rows) == len(strategy.LABELS) + 1
    assert len([r for r in rows if r[5] != "—"]) == 1
    if not d["market_gate"]:
        assert not d["top_code"] and d["first_ma5"] is None
    if ma < 5:
        assert d["top_code"] == p.codes[0] and not d["code"]


def test_breakout_distinct_prices_and_risk_no_reallocation(monkeypatch):
    p = panel(leader=False, day="20261221")
    d = select(p, context(mature=0), monkeypatch)
    assert [o["cap_bp"] for o in d["orders"]] == [-40, -50]
    assert [pf.limit_price(1000, 900, 1100, o["cap_bp"]) for o in d["orders"]] == [
        995,
        994,
    ]
    assert pf.limit_price(1000, 900, 1100, -60) == 993
    assert d["momentum_pass"] is None
    book = d["account"]
    book["positions"] = [dict(wallet="fast", code="600002.SH")]
    one, a = strategy.propose(
        book, d["signal"], context(m1=80), dict(recent=[], amounts=[])
    )
    assert not a["reset"] and [o["wallet"] for o in one] == ["slow"]
    same = signal(code="600002.SH")
    assert not strategy.propose(book, same, context(), dict(recent=[], amounts=[]))[0]


def position(
    w=cfg.FAST, branch=cfg.LEADER, closes=(100.0, 101.0, 102.0, 103.0), a0=0.025
):
    t = cfg.TERMS[w][branch]
    return dict(
        wallet=w,
        signal="20261218",
        entry_day="20261221",
        entry=100.0,
        side=branch,
        terms=asdict(t),
        days=len(closes),
        recent=list(closes[-4:]),
        cost=100.0,
        peak=max(100.0, *closes),
        mark=closes[-1],
        pieces=exits.pieces(t.style),
        approved_extra=0,
        a0=a0,
        code="600001.SH",
        name="测试",
    )


@pytest.mark.parametrize(
    ("h", "m", "extra"),
    [(39, 30, 0), (40, -10, 1), (65, 15, 2), (90, 40, 3), (100, 100, 3)],
)
def test_g_only_one_grade(h, m, extra):
    p = position()
    exits.renew(p, h, 0, m)
    assert p["approved_extra"] == extra
    p["days"] += 1
    why = exits.renew(p, 100, 0, 100)
    assert p["approved_extra"] == extra and bool(why) == (extra < 2)


def test_h_breakdown_profit_lift_and_approval_boundaries():
    p = position(branch=cfg.BREAKOUT, closes=(100.0, 101.0, 102.0))
    assert not exits.renew(p, 0, 10, -20)
    assert exits.renew(p, 0, 9.99, -20)
    assert exits.renew(p, 0, 10, -20.01)
    p["days"] = 9
    assert exits.renew(p, 0, 100, 100)
    for prices, lift in [((98.0,), 0), ((99.0, 99.0, 98.0), 40)]:
        p = position(branch=cfg.BREAKOUT, closes=prices)
        exits.evaluate(p, "20261223", "20261224", context(), False)
        assert p["pieces"][0]["lift_bp"] == lift and p["pieces"][0]["trigger"]
    p = position(closes=(105.0,))
    exits.evaluate(p, "20261221", "20261222", context(m7=-0.1), False)
    assert p["pieces"][0]["reason"] == "快侧利润保护" and not p["pieces"][0]["lift_bp"]
    frozen = deepcopy(p["pieces"])
    exits.evaluate(p, "20261222", "20261223", context(m7=80.0), True)
    assert frozen == p["pieces"]


def test_slow_independent_queues_no_sell_pressure_from_future_top():
    p = position(w=cfg.SLOW, closes=(101.0, 104.0, 103.0, 102.0, 101.0))
    exits.evaluate(p, "20261225", "20261228", context(), False)
    x, y = p["pieces"]
    assert not x["trigger"] and y["reason"] == "三日转弱" and y["lift_bp"] == 25
    assert exits.quote(y, 1001, 902, 1101) == 1004
    y["waited"] = 1
    p["days"] = 6
    exits.evaluate(p, "20261228", "20261229", context(calm=False), True)
    assert (
        y["due"] == "20261228"
        and y["lift_bp"] == 25
        and x["due"] == "20261229"
        and x["lift_bp"] == 0
    )
    assert exits.quote(y, 1001, 902, 1101) == 1004
    y["waited"] = 2
    assert exits.quote(y, 1001, 902, 1101) == 902
    p["pieces"] = [y]
    table = pd.DataFrame(
        [dict(pre_close=10.01, down_limit=9.02, up_limit=11.01)], index=[p["code"]]
    )
    item = morning.exit_order(p, y, "20261230", table, pd.DataFrame())
    assert item["remaining_pct"] == 100 and item["pct"] == 20


def test_strict_open_no_improvement_without_proof_and_t1():
    item = dict(
        wallet="fast",
        code="600001.SH",
        reference_fen=1000,
        floor_fen=900,
        ceiling_fen=1100,
        limit_fen=993,
        approved=True,
    )
    tick = dict(
        pre_close=1000,
        up_limit=1100,
        down_limit=900,
        open=981,
        high=995,
        low=980,
        close=989,
        auction=False,
        factor=1.0,
        traded=True,
        st=False,
        halted=False,
    )
    event = dict(wallet="fast", code="600001.SH")

    def check(t):
        return account.fill(t, item, event, True, dict(cap_bp=-60))

    assert check(tick) == 993 and event["evidence"] == "日线不利估价"
    assert check(dict(tick, auction=True)) == 981 and event["evidence"] == "开盘竞价"
    assert not check(dict(tick, open=993, low=993))
    assert event["kind"] == "仅触价"
    with pytest.raises(src.InputError, match="晨核"):
        check(dict(tick, up_limit=1099))
    p = position()
    x = p["pieces"][0]
    x.update(trigger="20261221", due="20261221")
    with pytest.raises(src.InputError, match="T\\+1"):
        morning.exit_order(p, x, "20261221", pd.DataFrame(), pd.DataFrame())


def test_delisting_is_time_local_and_does_not_modify_quotes():
    from online.a21337.gh45 import eligibility

    c = "600001.SH"
    days = ["20261021", "20261022", "20261023", "20261026", "20261027"]
    case = dict(
        name="退市测试", ts_code=c, start_date=days[2], end_date="", ann_date=days[0]
    )
    master = pd.DataFrame(
        [dict(name="退市测试", list_date="20050101", delist_date=days[-1])], index=[c]
    )
    history = eligibility.calendar({c: [case]}, master, days)
    assert history == {days[2]: [c], days[3]: [c]}
    with pytest.raises(src.InputError, match="生效日"):
        eligibility.calendar({c: [dict(case, ann_date=days[3])]}, master, days)
    q = pd.DataFrame([dict(st=False)], index=[c])
    restricted = eligibility.apply({d: q for d in days}, history)
    assert not q.at[c, "st"] and [bool(restricted[d].at[c, "st"]) for d in days] == [
        False,
        False,
        True,
        True,
        False,
    ]
    assert eligibility.additions(master, days[3], q) == [c]
    assert not eligibility.additions(master, days[-1], q)
    # D 日主档独立识别到的简称标志，在 D+1 的建图、成交额与市场窗口继续生效。
    dates = [dict(day=f"{i:08d}") for i in range(120)]
    saved = eligibility.roll(
        {"00000001": [c], "00000025": [c]}, dates, dates[-1]["day"], [c]
    )
    assert saved == {"00000025": [c], "00000119": [c]}
