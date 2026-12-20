"""反证检查。邻域共用窗口，门和减仓拆算，逐月只撤销变化，保留后续账户联动。"""

from itertools import product
from copy import copy
import numpy as np
import pandas as pd
from research.auction_v4_20261219.balance import weighted
from research.auction_v4_20261219.single import R25
from research.board_v4_20261220.accounts import brief, daily
from .signals import G, R, MAIN, S, mood, adapt
from .focus import series, candidate, TARGETS
from .grid import Scan

TAGS = ("D", "K", "Q")
CUTOFFS = (60, 65, 68, 69, 70, 71, 72, 75, 78, 79, 80, 81, 82, 85, 90)
WINDOWS = (5, 8, 9, 10, 11, 12, 15, 18, 19, 20, 21, 22, 25)
REFERENCE = (60, 90, 110, 120, 130, 180, 220, 240, 260, 300)


def common(u, q):
    plan = q["C"][1][0].p
    meta = []
    marks = []
    ids = []
    average = []
    for span, h, c in product(WINDOWS, REFERENCE, CUTOFFS):
        x = u.tape.state(span, h)
        ok = np.isfinite(x).all(axis=1)
        hits = x + 1e-12 >= c / 100
        fail = ok & hits[:, 3] & (hits[:, 1] | hits[:, 4])
        vote = ok & (hits.sum(axis=1) >= 3)
        average.append(fail)
        for tag, mask, keep in (("K", fail, 0), ("D", fail, 50), ("Q", vote, 25)):
            ids.append((0, len(marks), keep, 0))
            meta.append((tag, span, h, c))
            marks.append(mask)
    index = pd.DataFrame(meta, columns=["tag", "span", "history", "cut"])
    config = (
        index,
        plan[None, :, :],
        np.array(marks),
        np.array(ids, np.int32),
        np.array([R25]),
    )
    scan = Scan(u, config)
    logs = []
    comp = []
    extra = {
        "D_avg": u.make("strength", keep=50, custom=np.array(average).mean(axis=0))
    }
    for s, mode in product((MAIN, G, R), ("matched", "direct")):
        z = scan.evaluate(s, 0, mode, s == G and mode == "matched")
        logs.append(pd.concat([index, z], axis=1).assign(start=s, mode=mode))
        for k in TAGS:
            _, _, _, w, h, c = TARGETS[k]
            loc = index.index[
                (index.tag == k)
                & (index.span == w)
                & (index.history == h)
                & (index.cut == c)
            ]
            assert len(loc) == 1
            ref = brief(q[k], s, mode)
            cols = ["gain", "dd", "win", "w", "n"]
            np.testing.assert_allclose(
                z.loc[loc[0], cols].values, [ref[x] for x in cols], atol=1e-11
            )
            f = z[index.tag == k]
            for base in (S, "C"):
                ref = brief(q[base], s, mode)
                more = f.gain > ref["gain"] + 1e-11
                safer = f.dd < ref["dd"] - 1e-11
                joint = more & safer
                comp.append(
                    dict(
                        start=s,
                        tag=k,
                        mode=mode,
                        base=base,
                        n=len(f),
                        better=more.sum(),
                        safer=safer.sum(),
                        both=joint.sum(),
                        all3=(joint & (f.win >= ref["win"] - 1e-11)).sum(),
                        med=f.gain.median(),
                        q10=f.gain.quantile(0.1),
                        q90=f.gain.quantile(0.9),
                        mid_dd=f.dd.median(),
                        mid_win=f.win.median(),
                    )
                )
    return (
        dict(
            common=pd.concat(logs, ignore_index=True), common_summary=pd.DataFrame(comp)
        ),
        extra,
        scan.paths[G, 0, "matched"],
    )


def gates(u, q):
    name = "altered"
    rows = []
    strength = []
    examples = []
    m = u.m
    mood_good = m["count"].to_numpy() >= 80
    for scope, w, h, t, cut, d in [
        *(
            ("weight", *v, 0)
            for v in product((1, 3, 5, 10), (60, 120, 240), (10, 15, 20), (69, 70, 71))
        ),
        *(("delay", 3, 120, 15, 70, n) for n in range(1, 6)),
    ]:
        j = 1 - u.tape.state(w, h).mean(axis=1)
        if d:
            j = np.r_[np.full(d, np.nan), j[:-d]]
        value = mood(m, j, t / 100)
        gate = (value >= cut) & mood_good
        u.prepare(name, gate)
        for tag in ("C", *TAGS):
            item = candidate(u, tag, gate=name, lag=d)
            if (w, h, t, cut, d) == (3, 120, 15, 70, 0):
                np.testing.assert_array_equal(item[1][0].p, q[tag][1][0].p)
            same = u.days >= G
            alternate = (u.books["strength"].p[:, 0] != u.books[name].p[:, 0]) & same
            for s, mode in [
                (MAIN, "matched"),
                (G, "matched"),
                (G, "direct"),
                (R, "matched"),
            ]:
                rows.append(
                    dict(
                        test=scope,
                        tag=tag,
                        start=s,
                        mode=mode,
                        span=w,
                        history=h,
                        weight=t,
                        cut=cut,
                        lag=d,
                        swaps_post=alternate.sum(),
                        **brief(item, s, mode),
                    )
                )
            strength.append(daily(item, G).nav.to_numpy())
    for tag, keep in product(TAGS, (0, 10, 25, 50, 75, 90, 100)):
        x = adapt(u.books["strength"], u.budgets["strength"], keep, series(u, tag))
        for s in (MAIN, G, R):
            for mode in ("matched", "direct"):
                examples.append(
                    dict(start=s, mode=mode, tag=tag, keep=keep, **brief(x, s, mode))
                )
        strength.append(daily(x, G).nav.to_numpy())
    days = u.days[u.days >= G] // 100
    months = np.r_[np.flatnonzero(np.diff(days)), len(days) - 1]
    mat = np.diff(
        np.log(
            np.column_stack([np.ones(len(strength)), np.asarray(strength)[:, months]])
        ),
        axis=1,
    )
    return dict(gate_test=pd.DataFrame(rows), intensity=pd.DataFrame(examples)), mat


def restore_months(u, q):
    rows = []
    for tag, base in product(("C", "K", "Q", "D", "P"), (S, "C")):
        if tag == base:
            continue
        source = q[tag]
        b, (a, r, k) = source
        alt, (other, rule, prior) = q[base]
        assert tuple(r) == tuple(rule) == tuple(R25)
        full = daily(source, G)
        reference = brief(q[base], G)
        for month in np.unique(u.days[u.days >= G] // 100):
            ix = u.days // 100 == month
            book = copy(b)
            book.p = b.p.copy()
            book.p[ix] = alt.p[ix]
            w = np.where(ix, prior, k)
            item = book, (weighted(book, w), r, w)
            z = brief(item, G)
            if abs(z["gain"] - (full.nav.iat[-1] - 1)) > 1e-10:
                shift = daily(item, G)
                np.testing.assert_array_equal(
                    shift.loc[shift.index // 100 < month],
                    full.loc[full.index // 100 < month],
                )
            rows.append(
                dict(
                    tag=tag,
                    base=base,
                    month=month,
                    effect=full.nav.iat[-1] / (1 + z["gain"]) - 1,
                    relative=(1 + z["gain"]) / (1 + reference["gain"]) - 1,
                    **z,
                )
            )
    return pd.DataFrame(rows)


def attribution(out):
    t = out["trades"]
    rows = []
    for start, tag in product((G, MAIN, R), ("D", "Q", "P")):
        tr = t[t.start == start]
        key = "buy"
        control = tr[tr.tag == "C"].set_index(key)
        test = tr[tr.tag == tag].set_index(key)
        for col in ("code", "signal", "sell", "stock"):
            assert control[col].equals(test[col])
        val = np.log1p(test.account) - np.log1p(control.account)
        idx = abs(test.reserved - control.reserved) > 1e-11
        frame = test.loc[idx].copy()
        frame["control_reserved"] = control.reserved
        frame["control_account"] = control.account
        frame["log_delta"] = val
        frame["relative"] = np.expm1(val)
        rows.append(frame.reset_index())
        periods = out["periods"]
        r = periods[
            (periods.start == start)
            & (periods.stop == 0)
            & (periods["mode"] == "matched")
        ].set_index("tag")
        assert r.loc[tag, "carry"] == 0
        np.testing.assert_allclose(
            val.sum(),
            np.log((1 + r.loc[tag, "gain"]) / (1 + r.loc["C", "gain"])),
            atol=1e-10,
        )
    return pd.concat(rows, ignore_index=True)


def run(u, q, out):
    results, extra, path = common(u, q)
    tests, more = gates(u, q)
    results.update(
        **tests, month_drop=restore_months(u, q), attribution=attribution(out)
    )
    return results, extra, np.vstack([path, more])
