"""逐个账户拒买、漏卖以及跨账户两次失败。先按日期干预，再完整重放各自仓位。"""

from __future__ import annotations

from hashlib import sha256
from itertools import combinations
from types import SimpleNamespace

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220 import audit, blend, metrics
from research.multi_v4_20261220.rules import SCENES

from . import allocation_check as ac
from . import basis as b
from . import catalog as cat
from . import challenge, failures, rotation_report, suite, traces
from . import portfolio as po
from . import rotation as rt

PIN = "d7f6bdf08034ac0976f243642ae54ba429bf66277eaed7619a4b46789cd202e8"
SPECIAL = (
    (20241211,),
    (20250218,),
    (20241211, 20250218),
    (20241015,),
    (20241024,),
    (20241015, 20241024),
    (20260430,),
    (20260512,),
    (20260730,),
)


def schedule(t):
    lo = t.day.searchsorted(b.G)
    ix = failures.calendar(t)
    assert len(ix) == 134
    days = np.arange(lo, len(t.day))
    edges = [(d, side) for d in ix for side in (0, 1)]
    one = np.array([[d, side, 0, 0] for d, side in edges], np.int32)
    yield "single", one, 0
    z = np.array([(*x, *y) for x, y in combinations(edges, 2)], np.int32)
    assert len(z) == 35778
    yield "double", z, 0
    yield "common", np.array([[d, 2, 0, 0] for d in ix], np.int32), 0
    yield "both", np.array([[d, 2, j, 2] for d, j in combinations(ix, 2)], np.int32), 0
    single = np.array([[d, side, 0, 0] for d in days for side in (0, 1)], np.int32)
    yield "sale", single, 1
    yield "day", single, 2


@njit(cache=True)
def mask(n, case, kind):
    # 账户 2 表示两边，事件 2 表示买卖都被挡。下标 0 只是缺失的第二次干预。
    ev = np.zeros((2, n, 2), np.int8)
    for j in (0, 2):
        date = case[j]
        if date == 0:
            continue
        arm = case[j + 1]
        for k in range(2):
            if k == arm or arm == 2:
                if kind != 1:
                    ev[k, date, 0] = -1
                if kind != 0:
                    ev[k, date, 1] = -1
    return ev


@njit(cache=True, parallel=True)
def stress(t, bl, il, br, ir, lo, mode, cases, kind, w, baseline):
    n = len(t.day)
    result = np.empty((len(cases), 8))
    for i in prange(len(cases)):
        ev = mask(n, cases[i], kind)
        x, y, _ = po.independent(t, bl, il, br, ir, lo, n, mode, ev[0], ev[1])
        book, z = po.assemble(x, y, w, True)
        for j, h in enumerate((0, 1, 5, 6, 7, 3, 2)):
            result[i, j] = z[h]
        result[i, 7] = np.max(np.abs(book[:, 0] - baseline)) > 1.0e-10
    return result


def verify(a, p, mode, w, case, kind, trial=None):
    t = a.tape
    lo = t.day.searchsorted(b.G)
    ev = mask(len(t.day), case, kind)
    x, y, c = po.independent(
        t, *po.clocks(t, p), lo, len(t.day), SCENES.index(mode), ev[0], ev[1]
    )
    assert not c
    dd, z = po.assemble(x, y, w, True)
    path = pd.DataFrame(dd, index=pd.Index(t.day[lo:], name="day"), columns=po.DAYS)
    sub = traces.Evidence([], [], 0.0, c)
    for k, (rule, v) in enumerate(((p.left, x), (p.right, y))):
        g, e, err = audit.verify(a, rule, b.G, mode, shock=ev[k])
        np.testing.assert_allclose(g, v[:, :20], atol=1.0e-9)
        sub.parts.append(blend.pack(a, g, e))
        sub.data.append(e)
        sub.gap = max(err, sub.gap)
    # 每晚的目标只依赖四天信号，不使用干预后的收益。每次时钟改变都要从头核验。
    obj = SimpleNamespace(
        share=dict(zip(path.index, w, strict=True)), policy="fixed", reset=True
    )
    proof = traces.merge(sub, path, obj)
    r = metrics.measure(path)
    if trial is not None:
        np.testing.assert_allclose(
            [r[k] for k in failures.FIELDS], trial[:7], atol=1.0e-9
        )
    np.testing.assert_allclose([r[k] for k in po.FIELDS], z, atol=1.0e-9)
    raw = proof["deals"]
    u = path.index.searchsorted(raw.buy)
    raw = raw.assign(
        reset=path.reset.to_numpy()[u],
        fraction=raw.cost / path.nav.to_numpy()[u - 1],
        left=np.where(
            path.reset.to_numpy()[u] > 0, w[u - 1], path.left_fraction.to_numpy()[u - 1]
        ),
        target=w[u - 1],
    )
    return r, raw


def event(t, c):
    return dict(
        first=t.day[c[0]],
        first_side=c[1],
        second=t.day[c[2]] if c[2] else 0,
        second_side=c[3] if c[2] else -1,
    )


def run(a, f, q, opts):
    assert (
        sha256(
            (b.HERE / "SEQUENCE_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    q, opts = cat.extend(q, opts, f)
    a, opts = rotation_report.load(a, f, q, opts)
    methods, ff = rotation_report.define(
        {k: suite.table(k, "rotation") for k in ("rot_choices", "freq_picks")}, a, f
    )
    variants = {k: methods[k] for k in challenge.LOCKED}
    variants.update(
        {k: {0: (k, "fixed", 0.5, 0.0)} for k in ("WK", "GK", "H_Kpair", "H_G50")}
    )
    rows = []
    ledgers = []
    check = []
    events = []
    t = a.tape
    lo = t.day.searchsorted(b.G)
    cases = list(schedule(t))
    cross = suite.table("final_remove", "challenge")
    for tag, series in variants.items():
        P = rt.describe(opts, series)
        w = ac.switches(a, ff, series, b.G)[:, 0].copy()
        for mode in ("matched", "joint"):
            base, res, _ = rt.view(a, ff, opts, series, b.G, mode)
            baseline = base.nav.to_numpy().copy()
            for label, grid, kind in cases:
                raw = stress(
                    t, *po.clocks(t, P), lo, SCENES.index(mode), grid, kind, w, baseline
                )
                assert np.isfinite(raw).all()
                if label == "double":
                    both = raw[grid[:, 0] == grid[:, 2]]
                    assert len(both) == 134
                if label == "common":
                    np.testing.assert_allclose(raw, both, atol=1.0e-10)
                    ev = np.stack([mask(len(t.day), v, kind)[0] for v in grid])
                    np.testing.assert_allclose(
                        raw[:, :7],
                        ac.scenario(a, ff, opts, series, ev, mode),
                        atol=1.0e-10,
                    )
                if label == "both":
                    ev = np.zeros((len(grid), len(t.day), 2), np.int8)
                    ev[np.arange(len(grid)), grid[:, 0], 0] = -1
                    ev[np.arange(len(grid)), grid[:, 2], 0] = -1
                    np.testing.assert_allclose(
                        raw[:, :7],
                        ac.scenario(a, ff, opts, series, ev, mode),
                        atol=1.0e-10,
                    )
                sets = {"all": np.ones(len(grid), bool)}
                if label == "single":
                    shared = base.both.to_numpy()[grid[:, 0] - lo] > 0
                    for side in (0, 1):
                        sets["shared" + str(side)] = shared & (grid[:, 1] == side)
                for subset, use in sets.items():
                    z = raw[use]
                    loss = grid[use][z[:, 0].argmin()]
                    worst = grid[use][z[:, 1].argmax()]
                    rows.append(
                        dict(
                            subset=subset,
                            changed=int(z[:, 7].sum()),
                            below=(z[:, 0] < res[0] - 1.0e-10).mean(),
                            lower=(z[:, 1] < res[1] - 1.0e-10).mean(),
                            **event(t, worst),
                            **{"min_" + k: v for k, v in event(t, loss).items()},
                            **failures.quant(tag, mode, label, z[:, :7]),
                        )
                    )
                if label in ("single", "sale", "day"):
                    keep = np.flatnonzero(raw[:, 7])
                    for j in keep:
                        events.append(
                            dict(
                                tag=tag,
                                mode=mode,
                                kind=label,
                                **event(t, grid[j]),
                                **dict(zip(failures.FIELDS, raw[j, :7], strict=True)),
                            )
                        )
                if tag in challenge.LOCKED:
                    for outcome, j in (
                        ("loss", raw[:, 0].argmin()),
                        ("dd", raw[:, 1].argmax()),
                    ):
                        case = grid[j]
                        v, ledger = verify(a, P, mode, w, case, kind, raw[j])
                        meta = dict(
                            tag=tag,
                            mode=mode,
                            kind=label,
                            criterion=outcome,
                            **event(t, case),
                        )
                        check.append(dict(**meta, **{k: v[k] for k in failures.FIELDS}))
                        ledgers.append(ledger.assign(**meta))
            if tag in challenge.LOCKED and mode == "matched":
                for dates in ((), *SPECIAL):
                    ids = t.day.searchsorted(dates)
                    c = np.zeros(4, np.int32)
                    c[::2][: len(ids)] = ids
                    c[1::2][: len(ids)] = 2
                    v, ledger = verify(a, P, mode, w, c, 0)
                    if not dates:
                        np.testing.assert_allclose(v["gain"], res[0], atol=1.0e-10)
                    elif len(dates) == 1:
                        symbol = a.names[t.code[ids[0] - 1]]
                        saved = cross[
                            (cross.tag == tag)
                            & (cross["mode"] == mode)
                            & (cross.source == "symbol")
                            & (cross.symbols == symbol)
                            & (cross.signals == 1)
                        ]
                        if not saved.empty:
                            np.testing.assert_allclose(
                                v["gain"], saved.gain.iloc[0], atol=1.0e-9
                            )
                    meta = dict(
                        tag=tag,
                        mode=mode,
                        kind="case",
                        criterion="fixed",
                        **event(t, c),
                    )
                    if not dates:
                        meta.update(first=0, first_side=-1)
                    check.append(dict(**meta, **{k: v[k] for k in failures.FIELDS}))
                    ledgers.append(ledger.assign(**meta))
        print("单账户中断", tag, flush=True)
    return dict(
        seq_risk=pd.DataFrame(rows),
        seq_summary=pd.DataFrame(check),
        seq_events=pd.DataFrame(events),
        seq_path=pd.concat(ledgers, ignore_index=True),
    ), {"seq_path", "seq_events"}
