"""跨除权、分批、缺晨核和延卖时，按股数与现金独立交叉结算。"""

from copy import deepcopy

import pandas as pd
import pytest

from config import a21337_gh45 as cfg
from online.a21337.gh45 import account, chain, exits, morning, report, strategy
from .test_strategy import context, signal

DATES = "20261221 20261222 20261223 20261224 20261225 20261228 20261229 20261230 20261231 20270104 20270105".split()
CODE = "600001.SH"


def traded(ref, op, close, factor=1, *, high=None, low=None):
    return dict(
        pre_close=ref,
        down_limit=round(ref * 0.9),
        up_limit=round(ref * 1.1),
        open=op,
        high=high or max(op, close),
        low=low or min(op, close),
        close=close,
        auction=True,
        traded=True,
        st=False,
        halted=False,
        factor=factor,
    )


def initial(branch=cfg.LEADER):
    book = account.empty()
    s = signal(branch, CODE)
    mem = dict(recent=[["20261218", True]], amounts=[])
    orders, allocation = strategy.propose(book, s, context(), mem)
    assert allocation["fast_pct"] == 5
    plan = dict(
        date=DATES[0],
        next_day=DATES[1],
        side=branch,
        signal=s,
        code=CODE,
        branch=s["branch"],
        account=book,
        orders=orders,
        has_buy=True,
        has_sell=False,
        events=[],
    )
    limits = [993, 993] if branch == cfg.LEADER else [995, 994]
    receipt = dict(
        decisions=[
            dict(
                wallet=o["wallet"],
                code=CODE,
                approved=True,
                floor_fen=900,
                ceiling_fen=1100,
                reference_fen=1000,
                limit_fen=bid,
            )
            for o, bid in zip(orders, limits, strict=True)
        ],
        exits=[],
    )
    return plan, receipt


def step(last, idx, tick, receipt=None, *, qualify=False, **market):
    day, next_day = DATES[idx : idx + 2]
    book, events = account.settle(last, day, receipt, {CODE: tick})
    account.decide_exits(
        book, day, next_day, context(**market), {"code": CODE} if qualify else None
    )
    pending = any(x["trigger"] for p in book["positions"] for x in p["pieces"])
    return dict(
        date=day,
        next_day=next_day,
        account=book,
        events=events,
        orders=[],
        has_buy=False,
        has_sell=pending,
    )


def exits_for(last, tick):
    limits = pd.DataFrame(
        [{k: tick[k] / 100 for k in ("pre_close", "up_limit", "down_limit")}],
        index=[CODE],
    )
    return dict(
        decisions=[],
        exits=[
            morning.exit_order(p, x, last["next_day"], limits, pd.DataFrame())
            for p in last["account"]["positions"]
            for x in p["pieces"]
            if x["trigger"]
        ],
    )


def test_split_ex_rights_missing_day_halt_and_recovery():
    plan, r = initial()
    prepaid = sum(o["budget"] for o in plan["orders"])
    shares = [o["budget"] / 9.93 for o in plan["orders"]]
    stages = [plan]
    for i, quote in enumerate(
        (
            traded(1000, 980, 990),
            traded(990, 995, 1000),
            traded(1000, 1010, 1020),
            traded(1020, 1010, 995),
        ),
        1,
    ):
        stages.append(step(stages[-1], i, quote, r if i == 1 else None, qualify=i == 4))
    book = stages[-1]["account"]
    assert book["cash"] == pytest.approx(1 - prepaid * 980 / 993)
    assert book["positions"][0]["approved_extra"] == 1
    assert [x["trigger"] for x in book["positions"][1]["pieces"]] == [DATES[4], ""]
    assert not book["closed"]
    frozen = deepcopy(book)
    # 送转后价格减半、复权因子翻倍。只处理慢侧第一份，另一份盘后才触发。
    tick = traded(498, 501, 492, 2)
    r = exits_for(stages[-1], tick)
    assert [(x["wallet"], x["pct"], x["limit_fen"]) for x in r["exits"]] == [
        ("slow", 80, 500)
    ]
    part = step(stages[-1], 5, tick, r)
    stages.append(part)
    assert frozen == book
    f, s = part["account"]["positions"]
    assert f["pieces"][0]["due"] == s["pieces"][0]["due"] == DATES[6]
    assert account.remaining(s) == 0.2 and account.remaining(f) == 1
    assert s["received"] == pytest.approx(shares[1] * 0.8 * 2 * 5.01)
    assert (
        not part["account"]["closed"]
        and not part["account"]["wallets"]["slow"]["closed"]
    )
    assert "原仓20%" in report.state(part["account"])
    assert part["account"]["nav"] == pytest.approx(
        book["cash"] + s["received"] + (shares[0] + 0.2 * shares[1]) * 2 * 4.92
    )
    no_receipt = step(part, 6, traded(492, 496, 490, 2))
    stages.append(no_receipt)
    assert all(e["kind"] == "延卖" and e["verify"] for e in no_receipt["events"])
    halt = step(no_receipt, 7, dict(traded=False, st=False, halted=True))
    stages.append(halt)
    assert all(
        p["stale"] and p["days"] == 7 and p["pieces"][0]["waited"] == 2
        for p in halt["account"]["positions"]
    )
    assert halt["account"]["nav"] == no_receipt["account"]["nav"]
    # 恢复后即使市况好转也不能撤销、续期或重启提价。
    tick = traded(490, 495, 498, 2)
    r = exits_for(halt, tick)
    assert [(o["pct"], o["remaining_pct"], o["limit_fen"]) for o in r["exits"]] == [
        (100, 100, 441),
        (20, 100, 441),
    ]
    finished = step(halt, 8, tick, r, m7=80)
    stages.append(finished)
    b = finished["account"]
    final = (
        book["cash"]
        + shares[1] * 0.8 * 2 * 5.01
        + (shares[0] + 0.2 * shares[1]) * 2 * 4.95
    )
    assert not b["positions"] and not b["open_groups"] and b["closed"] == b["won"] == 1
    assert b["cash"] == b["nav"] == pytest.approx(final)
    assert b["wallets"]["fast"]["history"]["2903"][0][1] == pytest.approx(
        9.90 / 9.8 - 1
    )
    assert b["wallets"]["slow"]["history"]["2903"][0][1] == pytest.approx(
        (0.8 * 10.02 + 0.2 * 9.9) / 9.8 - 1
    )
    assert b["wallets"]["slow"]["history"]["1277"] == []
    assert chain.performance(stages)["total"]["won"] == 1


def test_breakout_one_price_passes_other_only_touches():
    plan, r = initial(cfg.BREAKOUT)
    # 低点 9.94，只穿过快侧 9.95。未成额度整笔释放，不能分给另一侧。
    d = step(plan, 1, traded(1000, 1000, 1000, low=994), r)
    assert [e["kind"] for e in d["events"]] == ["模型买入", "仅触价"]
    assert d["events"][0]["price"] == 9.95 and d["events"][0]["evidence"] == "日线穿价"
    assert d["account"]["wallets"]["slow"]["cash"] == 0.95
    assert len(d["account"]["positions"]) == 1
    assert d["account"]["cash"] == pytest.approx(1 - plan["orders"][0]["budget"])
    other = signal(cfg.BREAKOUT, "600002.SH")
    other["day"] = d["date"]
    orders, alloc = strategy.propose(
        d["account"], other, context(m1=-70), dict(recent=[], amounts=[])
    )
    assert not alloc["reset"] and len(orders) == 1 and orders[0]["wallet"] == "slow"
    assert orders[0]["budget"] == pytest.approx(0.95 * orders[0]["bp"] / 10000)
    assert not strategy.propose(
        d["account"], dict(other, code=CODE), context(), dict(recent=[], amounts=[])
    )[0]


@pytest.mark.parametrize("lift", [25, 40])
def test_ask_round_up_and_fall_back_even_if_requoted(lift):
    piece = dict(waited=0, trigger=DATES[0], lift_bp=lift)
    for ref in range(205, 3000):
        ask = exits.quote(piece, ref, round(ref * 0.9), round(ref * 1.1))
        assert (ask - 1) * 10000 < ref * (10000 + lift) <= ask * 10000
    assert exits.quote(dict(piece, waited=1), 1000, 900, 1002) == 1001
    assert exits.quote(dict(piece, waited=2), 1000, 900, 1100) == 900
