"""扩展买点、边界时点和去重后的计数只用可手算的人造样本。"""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from online.p01 import roles_risk
from research.p01.business_grid import (
    design,
    events,
    integrated,
    interior,
    internal_search,
    risk_view,
    technical_forms,
    technical_search,
    walk,
)
from research.p01.business_grid.settings import SIDE
from research.p01.roles import policy


def test_profile_not_a_way_around_disclosed_minor_business():
    ratio = np.array([0.0999, 0.1, np.nan, 0.02, np.nan])
    leader = np.array([0, 1, 0, 1, 0], bool)
    main, ranked, supplement = integrated.eligible(
        ratio, leader, np.array([1, 0, 1, 0, 0], bool)
    )
    assert main.tolist() == [False, True, False, False, False]
    assert ranked.tolist() == [False, False, False, True, False]
    assert supplement.tolist() == [False, False, True, False, False]
    assert integrated.invalid("水利", "污水处理和中水利用")
    assert integrated.invalid("期货概念", "按证券期货业务许可证核定")
    assert integrated.invalid("芯片概念", "太阳能电池芯片")
    assert not integrated.invalid("芯片概念", "集成电路设计及制造")


def test_risk_event_timing_and_isolation():
    old = roles_risk.RISK_EFFECTIVE_DATE
    unlock = [
        dict(ts_code=c, ann_date=announcement, float_date=when, float_ratio=ratio)
        for c, announcement, when, ratio in [
            ("a", "20240103", "20240202", 1.0),
            ("b", "20240103", "20240203", 2.0),
            ("c", "20240104", "20240122", 2.0),
            ("d", "20240101", "20240103", 2.0),
            ("e", "20240101", "20240128", None),
            ("f", "20240101", "20240129", 0.9),
            ("g", "20240101", "20240128", 0.6),
            ("g", "20240101", "20240117", 0.45),
        ]
    ]
    news = [
        ("20240102", "h", "公司收到立案告知书"),
        ("20240104", "h", "公司收到结案通知书"),
    ]
    active = risk_view.view(unlock, news)
    off = risk_view.view(unlock, news, active=False)
    assert set(active("20240103", "abcdefgh")["cuts"]) == set("aegh")
    assert "h" not in active("20240104", "abcdefgh")["cuts"]
    assert not off("20240103", "abcdefgh")["cuts"]
    assert roles_risk.RISK_EFFECTIVE_DATE == old
    saved = events.universe
    with risk_view.restricted(np.asarray([1])):
        assert events.universe is not saved
    assert events.universe is saved


def test_walk_prefix_cannot_use_confirmation_or_sale_from_later_year():
    x = SimpleNamespace(
        a=SimpleNamespace(
            begin=0,
            p=SimpleNamespace(
                mark=np.array([[10.0], [10.0], [11.0], [50.0], [500.0]]),
                aopen=np.full((5, 1), 10.0),
            ),
        ),
        signals=np.array([[0, 0], [1, 0]], np.int32),
    )
    # 买点二有一个交易日确认，年末仍未成交。两卖方的出售时间均在切分点或之后。
    paths = np.array([[0, 1, -1, -1, -1, -1], [0, -1, -1, -1, -1, -1]], np.int32)
    eids = np.array([0, 4], np.int32)
    exits = np.array([[3, 4], [4, 5]], np.int16)
    data, bi, si = walk.prefix(paths, exits, eids, x, 3)
    assert bi.tolist() == [0] and si.tolist() == [0]
    assert data[0].tolist() == [[0, -1, -1, -1]]
    assert data[1].tolist() == [[3]]
    top, sel, closed, _ = walk.score.py_func(*data, 0, 3, 0)
    assert top[0] == pytest.approx(1.1 * SIDE) and sel[0] == 0 and closed[0] == 0
    assert walk.score.py_func(*data, 0, 3, 1)[1][0] == -1


def test_dynamic_limit_distinguishes_supported_and_no_replacement():
    flags = np.array([[policy.STRONG], [0], [0]], np.int64)
    gaps = np.array([[300.0, 0.0, 0.0], [200.0, 0.0, 0.0], [199.0, 0.0, 0.0]])
    confirm = np.full((3, 31), 950, np.int32)
    x = SimpleNamespace(
        flags=flags,
        signals=np.array([[0, 0], [0, 1], [1, 0]], np.int32),
        a=SimpleNamespace(p=None),
        buy_args=(
            None,
            np.array([6.0, 7.0, 7.0]),
            None,
            None,
            np.zeros((2, 31, 3), bool),
            confirm,
            gaps,
        ),
    )
    b = np.array(
        [12, 10, 0, 5.5, 9.5, 4.0, 0, *design.STOCK0, *interior.STANDARD[:-1], 2.0]
    )
    args = interior.arguments(x, b[None, :])
    assert args[5][:, 10].tolist() == [400, 200, 200]
    assert args[6][:, 0].tolist() == [300.0, 99999.0, 199.0]
    assert gaps[:, 0].tolist() == [300.0, 200.0, 199.0]
    assert (confirm == 950).all()


def test_expanded_sells_keep_base_contract_and_own_expiry():
    s = np.asarray([interior.standard_sell(row) for row in design.sells()])
    coded = interior.encoded(s)
    assert len(coded) == 3250
    assert np.all(coded[:, 6:9] == 0)
    for item in coded[::11]:
        for flag in (0, policy.STRONG, policy.SEAL, policy.WEAK):
            args = (2, 10.0, 9.8, 4, 0.03, False, flag, False, False)
            assert interior.trigger(item, *args) == events.trigger(item[:6], *args)
    spec = coded[np.flatnonzero(coded[:, 0] == 22)[0]].copy()
    spec[9] = 7
    assert interior.trigger(spec, 0, 10.0, 8.0, 6, -0.2, True, 0, False, False)[0] == 0
    assert interior.trigger(spec, 0, 10.0, 8.0, 7, -0.2, True, 0, False, False)[0] == 6


def synthetic():
    n = 4
    p = SimpleNamespace(adj=np.full((72, n), 10.0), pct=np.zeros((72, n)))
    p.adj[61:64, 2:] = 10.4
    p.pct[61, 2:] = 6.5
    p.adj[62, 3] = 9.5
    p.adj[64] = [9.9, 10.2, 10.4, 10.4]
    df = pd.DataFrame(
        dict(
            px=p.adj[64],
            lo=[9.8, 9.8, 10.0, 10.0],
            ma7=p.adj[57:64].mean(axis=0),
            ma28=9.0,
            high20=10.4,
            high60=10.4,
            amt_now=[75.0, 105.0, 120.0, 120.0],
            amt_avg=100.0,
            pct=[-1.0, 0.5, 2.0, 2.0],
            score=40,
            count=50,
            amount=1.0,
            tail=0.75,
            strength=0.01,
            rising=2,
            cross=[0, 1, 0, 0],
            setup=False,
        )
    )
    x = SimpleNamespace(
        df=df,
        a=SimpleNamespace(p=p, distress=np.zeros_like(p.adj, bool)),
        flags=np.zeros((n, 2), np.int64),
        signals=np.array([[64, j] for j in range(n)]),
        buy_args=(None, None, None, None, np.ones((2, 31, n), bool)),
    )
    return technical_forms.Forms(x)


def test_technical_forms_recover_negative_shrink_and_separate_second_entry():
    f = synthetic()
    assert f.mask("A").tolist() == [True, False, False, False]
    assert f.mask("C").tolist() == [False, True, False, False]
    assert f.mask("second").tolist() == [False, False, True, True]
    assert f.mask("B12", first=2, breakage=0.0).tolist() == [False, False, True, False]
    assert not f.mask("B12", first=4, breakage=2.0).any()
    original = f.mask("pullback")
    f.x.a.p.adj[65:] = 900.0
    f.backward()
    assert np.array_equal(original, f.mask("pullback"))


def test_technical_grid_and_equivalent_form_multiplicity():
    specs = list(technical_forms.terms())
    b = technical_forms.buys()
    assert len(b) == 6160 and len(specs) == 7186
    assert sum(s["form"] == "frontier" for s in specs) == 6075
    assert len({tuple(s.items()) for s in specs}) == len(specs)
    assert set(technical_forms.LABELS) == {s["form"] for s in specs}
    f = synthetic()
    masks, first, weights, inv = technical_search.masks_for(
        f, [dict(form="A"), dict(form="C"), dict(form="A", band=3.0)], "A"
    )
    assert (
        masks.shape == (1, 1)
        and first.tolist() == [0]
        and weights.tolist() == [2]
        and inv.tolist() == [0, 0]
    )
    boundaries, family, ref, repeats = internal_search.sell_aliases(
        np.array([0, 0, 0, 1]), np.array([0, 1, 0, 0])
    )
    assert boundaries.tolist() == [0, 2, 3]
    assert (
        family.tolist() == [0, 1, 0]
        and ref.tolist() == [0, 1, 3]
        and repeats.tolist() == [2, 1, 1]
    )
    vals = np.ones((1, 48, 5))
    args = np.zeros(vals.shape, np.int32)
    counts = np.ones((1, 48, 4), np.int64)
    top = np.zeros_like(vals)
    bb = np.full_like(args, -1)
    ss = bb.copy()
    tally = np.zeros_like(counts)
    technical_search.accumulate.py_func(
        0,
        1,
        np.array([0, 0]),
        np.array([0]),
        np.array([4, 1]),
        np.array([2, 5]),
        vals,
        args,
        counts,
        top,
        bb,
        ss,
        tally,
    )
    assert (tally == 7).all() and (bb == 1).all() and not ss.any()
