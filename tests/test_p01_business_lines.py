"""均线收复和组合中去重、时间边界、参数邻域、事前选取。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest
from research.p01.business_grid.discovery import (
    line_cross as lc,
    line_menu as lm,
    line_neighbors as ln,
    line_verify as lv,
    line_train as lt,
)


def test_integer_cross_equality_and_later_bar():
    x = np.array([100, 100, 100, 100, 100, 100, 101, 2], np.int64)[:, None]
    args = (np.array([6]), np.array([0]), 5)
    valid, before, current = lv.crossing(x, *args)
    assert valid[0] and before[0] == 0 and current[0] == 5
    x[7, 0] = 1000000
    assert lv.crossing(x, *args)[-1][0] == 5
    x[6, 0] = 100
    assert lv.crossing(x, *args)[-1][0] == 0
    x[0, 0] = 0
    assert not lv.crossing(x, *args)[0][0]


def test_full_line_table_excluding_10():
    x = lm.windows()
    assert x.shape[0] == 1241
    assert not x.duplicated(["mask", "need"]).any()
    assert x.iloc[5]["mask"] == 32
    assert x.iloc[673]["mask"] == 248 and x.iloc[673].need == 3
    assert x.iloc[678]["mask"] == 216 and x.iloc[678].need == 3
    assert not x.iloc[678].include10
    assert (x.need <= x.total).all()


def test_multiline_selection_stable_ties():
    x = lm.windows().iloc[[5, 673, 678]]
    row = lm.choose(
        np.arange(4),
        np.array([0, 0, 0, 1]),
        np.array([56, 248, 248, 216]),
        np.array([4.0, 2.0, 2.0, 1.0]),
        x["mask"].to_numpy(),
        x.need.to_numpy(),
        2,
    )
    assert row.tolist() == [[0, -1], [0, 3], [1, 3]]


def test_morning_denial_does_not_promote_second():
    t = np.ones((4, 3))
    z = SimpleNamespace(
        points=pd.DataFrame(dict(j=[1, 2, 0])),
        days=np.arange(4),
        levels=np.array([0, 0, 2]),
        event=np.array([0, 1, 2]),
        opening=t,
        mark=t,
        sales=np.array([[2], [3], [4]]),
    )
    p, s, *_ = lm.orders(
        z,
        np.array([[0, 2, -1, -1]]),
        np.array([False, True, True]),
        np.ones(4, bool),
        0,
        0,
    )
    assert p.tolist() == [[1, 0, -1, -1]]
    assert s.tolist() == [[-1] * 4]


def test_aggregate_never_recovers_a_missing_first_sample():
    v = np.zeros((1, 3), lc.sk.DTYPE)
    v["n"] = 20
    v["w"] = 10
    v["equity"][0] = [0, 4, 4]
    out = np.empty((1, 3))
    ln.normalized(v, 2, out, 0)
    assert out[0, 0] == ln.INVALID and out[0, 1] == 1
    v["equity"][0] = [2, 0, 2]
    ln.normalized(v, 2, out, 1)
    assert out[0, :2].tolist() == [ln.INVALID, ln.INVALID]
    assert out[0, 2] == pytest.approx(0.75)


def test_distinct_markets_and_neighbors():
    frame = pd.DataFrame(
        [
            (0, "market", "情绪50涨停80", -1, -1, 0),
            (1, "grid", "grid", 50, 80, 0),
            (2, "base", "base", 50, 80, 0),
            (3, "grid", "grid", 50, 79, 0),
            (4, "grid", "grid", 51, 80, 0),
            (5, "grid", "grid", 49, 80, 0),
            (6, "grid", "grid", 52, 80, 0),
        ],
        columns=["market", "study", "name", "hot", "limit", "delay"],
    )
    adj = ln.markets(frame)
    assert all(set(adj[i]) == {3, 4, 5} for i in (0, 1, 2))
    w = ln.windows(lm.windows())
    assert {4, 6} <= set(w[5])
    assert 5 not in w[5]
    assert not len(set(w[678]) & {673})


@pytest.mark.parametrize("late", [True, False])
def test_smoothing_is_computed_within_training_period(late):
    prev = np.arange(2 * 2 * 5).reshape(2, 2, 5)
    recent = prev[::-1].copy()
    mem = np.arange(prev.size * 3, dtype=float).reshape(prev.size, 3) / 9
    other = mem + 0.5
    a = np.array([[1], [0]])
    b = a.copy()
    c = np.array([[1, 2], [0, 2], [0, 1]])
    groups = np.array([0, 0, 0])
    args = (mem, prev, other, recent)
    ids, v = ln.pick(*args, a, b, c, groups, 1, late, 0, 2)
    rows = []
    for i in range(2):
        for j, label in enumerate(["raw", "stable"]):
            k = ids[i, 0, j, 0]
            g, cap, sell = np.unravel_index(k, (2, 5, 3))
            rows.append(
                dict(
                    line=i,
                    market=g,
                    cap=cap,
                    sell=sell,
                    style=label,
                    metric=v[i, 0, j, 0],
                )
            )
    check = lt.recalc(pd.DataFrame(rows), args, (a, b, c), late)
    assert len(check) == 4
    if not late:
        other[:] = np.nan
        assert np.array_equal(v, ln.pick(*args, a, b, c, groups, 1, late, 0, 2)[1])


def test_unchanged_robust_when_all_neighbors_are_equal():
    x = np.array([7.123456789] * 3)[None, :]
    loc = np.zeros((1, 1, 5), np.int32)
    none = np.empty((1, 0), int)
    others = np.array([[1, 2], [0, 2], [0, 1]])
    ix, y = ln.pick(
        x, loc, x, loc, none, none, others, np.array([0, 0, 0]), 1, False, 0, 1
    )
    assert np.all(ix == 0)
    assert np.all(y == x[0, 0])
