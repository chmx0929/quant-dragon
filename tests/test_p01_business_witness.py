"""同群条件、开关和回看窗口邻域的最小合成用例。"""

from types import SimpleNamespace

import numpy as np
import pandas as pd

from research.p01.business_grid.discovery import (
    bank,
    branch_evidence as be,
    rank_train as tr,
    witness_axes as wa,
    witness_bands as wb,
    witness_fringe as wf,
    witness_joint as wj,
    witness_windows as wu,
)


def test_witness_proof_vs_support():
    x = pd.DataFrame(
        dict(
            t=[0, 0, 1, 1],
            verified=[1, 0, 0, 0],
            major=[1, 0, 0, 0],
            agreed=[0, 1, 1, 1],
            sources=[0, 0, 1, 2],
            supports=[0, 2, 2, 2],
            clear=[0, 1, 1, 1],
            theme_n=[2, 3, 2, 4],
            corr_second=[0.1, 0.4, 0.5, 0.52],
            own60=[0.3, 0.4, 0.53, 0.6],
            own20=[0.1, 0.3, 0.4, 0.37],
        )
    )
    rules = be.gates(x)
    assert rules[0].all()
    assert rules[1].tolist() == [True, False, True, True]
    assert rules[2].tolist() == [True, False, False, True]
    assert rules[4].tolist() == [True, False, False, False]
    assert rules[8].tolist() == [False, True, True, True]


def test_adjacent_changes_one_condition_only():
    tests = (wa.Grid("x", "lt", 1, (1.1,), ()), wa.Grid("y", "ge", 2.0, (1.0,), ()))
    z = {"x": np.array([0, 1, 0, 1, np.nan]), "y": np.array([2, 2, 1, 1, 2])}
    masks = list(wa.grid_masks(z, tests))
    assert len(masks) == 3
    assert masks[0][-1].tolist() == [True, False, False, False, False]
    assert masks[1][-1].tolist() == [True, True, False, False, False]
    assert masks[2][-1].tolist() == [True, False, True, False, False]


def test_width_switch_respects_edges_and_causality():
    a = np.array([0.50, 0.48, 0.49, 0.51, 0.50, 0.50, 0.39, 0.9])
    paused = wb.gate(a, 0.49, 0.51, 1, 0, False, 0)
    assert paused.tolist() == [-1, 0, -1, 1, -1, -1, 0, 1]
    assert wb.gate(a, 0.49, 0.51, 1, 0, True, 0).tolist() == [-1, 0, 0, 1, 1, 1, 0, 1]
    assert wb.gate(a, 0.49, 0.51, 1, 1, True, 0).tolist() == [-1, 0, 0, 1, 1, -1, 0, 1]
    assert wb.gate(a, 0.49, 0.51, 1, 0, False, 1).tolist() == [-1, *paused[:-1]]
    assert wb.gate(a, 0.49, 0.51, 2, 0, True, 0).tolist() == [-1] * len(a)
    for stop in range(1, len(a)):
        assert np.array_equal(
            wb.gate(a[:stop], 0.49, 0.51, 1, 0, False, 0), paused[:stop]
        )
    assert wb.synthesis(paused, 3, 5).tolist() == [-1, 5, -1, 3, -1, -1, 5, 3]


def test_reference_and_replayed_differences():
    p = np.array([[0] * 7, [1] * 7], np.int16)
    s = np.array([[4, 4, 5, 6, 6, -1, -1], [2, 3, 4, 5, 6, -1, -1]], np.int16)
    op = np.array(
        [[10, 10], [10, 10], [30, 12], [1, 13], [8, 10], [10, 20], [10, 22]], float
    )
    mk = op.copy()
    mk[5, 1] = 23
    switches = np.array(
        [[True, False, True, True, False, False, True], [False] * 7], bool
    )
    k = np.array([[0, 1, 0, 0], [0, 1, 1, 0], [0, 1, 0, 0]])
    route = np.where(switches[k[:, 2]], k[:, 0, None], k[:, 1, None])
    for stop in range(2, 8):
        a = wf.accounts(k, switches, p, s, op, mk, 0, stop)
        ref = tr.simulate(route, np.ones_like(route, bool), p, s, op, mk, 0, stop)
        assert np.allclose(a[:, :4], bank.observe(*ref, 0, stop))
        assert a[0, 5] == a[0, 6] == a[2, 6]
        outside = op.copy()
        outside[stop:] *= 50
        assert np.array_equal(a, wf.accounts(k, switches, p, s, outside, mk, 0, stop))
    assert a[1, 6] == 1 and a[0, 6] == 2 and a[0, 4] == 0


def test_power_sets_and_weights():
    d = wu.subsets()
    assert len(d) == 524288 and d["mask"].nunique() == 65535
    assert d.groupby("mask").size().max() == 16
    assert (
        d[d["mask"] == sum(1 << (w - 5) for w in range(8, 13))]
        .query("majority")
        .need.item()
        == 3
    )
    issued = wj.grid(3)
    assert len(issued) == 27 and np.all(wj.ballots(issued, "exact") == 3)
    positions = wj.values(issued, "hi") - wj.values(issued, "lo") + 1
    assert (wj.ballots(issued, "majority") == positions // 2 + 1).all()
    assert (wj.ballots(issued, "omit") == wj.ballots(issued, "half")).all()
    assert np.array_equal(wj.offsets(6), wj.offsets(7)[:64])


def test_multiple_masks_respect_ties_and_minimum():
    rows = np.arange(3, dtype=np.int32)
    dt = np.array([0, 0, 1], np.int32)
    flags = np.array([5, 6, 7], np.uint32)
    levels = np.array([[2, 1], [3, 2], [1, 1]], np.uint8)
    components = np.ones((3, 5))
    req = np.array([4, 6, 5], np.uint32)
    periods = np.array([0, 1, 0])
    need = np.array([2, 2, 1])
    y = wj.select(
        rows, dt, flags, levels, components, req, periods, need, np.ones((3, 5)), 2
    )
    assert y.tolist() == [[0, -1], [1, -1], [0, 2]]


def test_deletions_leave_other_periods_intact():
    rec = SimpleNamespace(
        records=[(None, None, None, np.zeros((2, 54), np.int16), None), None]
    )
    raw = np.array([[-9, -8], [-9, -10], [-10, -10], [-4, -4], [0, -2]])
    i = ((1 * 3 + 1) * 3 + 1) * 2
    assert wu.tested(rec, raw, 0).records[0][3][:, i].tolist() == [3, 2]
    assert wu.tested(rec, raw, 10).records[0][3][:, i].tolist() == [2, 1]
    assert wu.tested(rec, raw, 8).records[0][3][:, i].tolist() == [2, 2]
