"""把行情和派生输入真的截短。既比较净值，也比较逐侧持仓、次日限价、在途卖单和冻结款。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from research.rotation_v4_20261220 import credible
from research.rotation_v4_20261220 import engine as before
from research.rotation_v4_20261220 import inputs as prior
from research.rotation_v4_20261220.inputs import DIRECT, FIRST, Feed, Tape

from . import account as e
from . import broad, decisions, inputs, oracle, reference, storage, training
from . import rules as r


@njit(cache=True, parallel=True)
def prefixes(t, signals, arms, w, index, lo, mode, lag, ev, days, banks, lots):
    n = len(days)
    verified = np.zeros(n, np.bool_)
    for j in prange(n):
        k = j + 1
        end = lo + k
        tt = Tape(
            t.day[:end],
            t.code[:end],
            t.leg[:end],
            t.calm[:end],
            t.weak[:end],
            t.skip[:end],
            np.ascontiguousarray(t.budget[:, :, :end]),
            np.ascontiguousarray(t.corr[:, :end]),
            t.bars[:end],
            t.depth[:end],
        )
        f = Feed(
            tt,
            signals[0][:end],
            signals[1][:end],
            signals[2][:end],
            signals[3][:end],
            signals[4][:end],
        )
        d = np.zeros((k, e.N_DAY))
        b = np.zeros((k, 2, e.N_B))
        line = np.zeros((k, 4, e.N_L))
        s = np.zeros(e.NSTAT)
        e.trade(
            f,
            arms,
            w,
            index[:end],
            lo,
            end,
            mode,
            lag,
            ev[:end],
            s,
            d,
            b,
            line,
            np.empty(0),
        )
        verified[j] = (
            np.array_equal(days[:k], d)
            and np.array_equal(banks[:k], b)
            and np.array_equal(lots[:k], line)
        )
    return verified


def prefix(data, p, mode, start):
    data = decisions.prepare(data)
    matrix, index = r.book(data.t, p)
    book, w = e.split(matrix)
    stat, g, ba, ll = e.run(data, p, mode=mode, start=start)
    result = prefixes(
        data.t,
        data.feed[1:],
        book,
        w,
        index,
        data.lo(start),
        *e.mode_arg(mode),
        e.faults(data.t),
        np.ascontiguousarray(g.to_numpy()),
        ba,
        ll,
    )
    assert result.all(), g.index[~result]
    return dict(
        cuts=len(result),
        rows=len(result) * (len(result) + 1) // 2,
        orders=int(g.plan.sum()),
        gain=stat.gain,
        dd=stat.dd,
    )


def features(data):
    expected = decisions.prepare(data)
    out = []
    for end in range(data.lo() + 1, len(data.days) + 1):
        t = prior.short(data.feed, end)
        x = prior.features(
            t.t, data.factors.iloc[:end], data.macro.iloc[:end], data.cut[:end]
        )
        short = prior.Data(
            x,
            data.names,
            data.factors.iloc[:end],
            data.macro.iloc[:end],
            data.cut[:end],
        )
        for a, b in zip(
            decisions.prepare(short).feed[1:], expected.feed[1:], strict=True
        ):
            np.testing.assert_array_equal(a, b[:end])
        out.append(dict(day=t.t.day[-1], n=end, candidate=t.t.code[-1] >= 0))
    return pd.DataFrame(out)


def anchors(data, s):
    x = reference.models(data)
    checks = []
    for b in (FIRST, DIRECT):
        for k, p in r.OFF.items():
            for u, n in (("", 4), ("_0", 0), ("_1", 1), ("_2", 2)):
                for mode in (
                    "matched",
                    "onecent",
                    "joint_late",
                    "five",
                    "late",
                    "floor",
                    "strictOpen",
                ):
                    if mode == "strictOpen" and b != DIRECT:
                        continue
                    param = p.change(left={"extra": n})
                    ss, y, v, m = e.run(s, param, b, mode)
                    ss0, y0, v0, m0 = before.run(s, x[k + u], b, mode)
                    np.testing.assert_allclose(
                        ss.iloc[:13], ss0.iloc[:13], rtol=0, atol=1.0e-10
                    )
                    # 旧对照慢侧突破会写两份同时到期的完全相同卖单。逐行证明后才按一份比较。
                    ids0 = m0[:, 2, 0].astype(int) - 1
                    pair = (ids0 >= 0) & (s.t.leg[ids0] == 1)
                    z = m0[pair, 2].copy()
                    for col in (10, 12, 14, 16, 18, 20, 22):
                        np.testing.assert_array_equal(z[:, col], z[:, col + 1])
                    assert np.isin(z[:, 24], [0.0, 2.0]).all()
                    extra = (z[:, 24] > 0).astype(int) + (z[:, 16] > 0).astype(int)
                    y0.loc[pair, "orders"] -= extra
                    y0.loc[pair, "fails"] -= z[:, 24] / 2
                    z[:, 24] /= 2
                    for col in (10, 12):
                        z[:, col + 1] += z[:, col]
                    z[:, [10, 12, 14, 16, 18, 20, 22]] = 0
                    m0[pair, 2] = z
                    fields = "nav cash dd n win held plan buys used release gross reserved reset left_w extensions fails orders".split()
                    np.testing.assert_allclose(
                        y[fields], y0[fields], rtol=0, atol=1.0e-10
                    )
                    np.testing.assert_allclose(
                        v[:, :, :5], v0[:, :, :5], rtol=0, atol=1e-10
                    )
                    ids = [*range(18), *range(20, 29), 32]
                    np.testing.assert_allclose(
                        m[:, :, ids], m0[:, :, ids], rtol=0, atol=1.0e-10
                    )
                    checks.append(
                        dict(
                            tag=k + u,
                            mode=mode,
                            start=b,
                            days=len(y),
                            combined=int(extra.sum()),
                            diff=abs(y.nav - y0.nav).max(),
                        )
                    )
    return pd.DataFrame(checks)


def numerical(src, raw):
    out = []
    case = src.lo(20261103)
    # 平盘时买入成本和收盘价仅差浮点尾差，三日方向效率、涨跌日差应为 0。
    assert src.days[case] == 20261103 and src.t.code[case - 1] >= 0
    c = src.t.code[case - 1]
    today = src.t.bars[case, c, 8]
    for err in (0.0, 1.0e-15, -1.0e-15):
        cost = today * (1 + err)
        h = decisions.strength(src.feed, 12, case, case - 1, c, cost, max(cost, today))
        assert abs(h - 25) < 1.0e-8
    for day, w, target in (
        (20240125, r.Fund(14, -45, 10, 1, 4, 60, 0), 32),
        (20240320, r.Fund(22, 35, 0, 2, 0, 65, 30), 34),
        (20250206, r.Fund(5, 15, 5, 1, 1, 60, 0), 62),
    ):
        i = src.lo(day)
        assert (
            round(100 * decisions.fraction(src.feed, np.array(w, np.int32), i))
            == target
        )
        assert round(100 * oracle.funds(src, i, w)) == target
    for kind, A in broad.blocks(5, 5):
        s, path = e.many(src, A, trace=True)
        for j, row in enumerate(A):
            p = r.parse(row)
            st, g, b, logbook = e.run(src, p)
            x = oracle.verify(src, p, raw)
            np.testing.assert_allclose(s[j, : len(st)], st, rtol=0, atol=1.0e-10)
            np.testing.assert_allclose(
                g.nav, np.cumprod(path[j] + 1), rtol=0, atol=1e-9
            )
            out.append(dict(kind=kind, draw=j, **x))
    return pd.DataFrame(out)


def before_after():
    out = []
    for name in ("training", "duration", "broad", "components"):
        pre = "trial_" + name
        for k, entry in storage.manifest(name).items():
            old = storage.manifest(pre)[k]
            out.append(
                dict(
                    phase=name,
                    table=k,
                    before=old["sha256"],
                    after=entry["sha256"],
                    identical=old == entry,
                )
            )
        if name == "training":
            np.testing.assert_array_equal(
                storage.get(name, "selected").pos, storage.get(pre, "selected").pos
            )
            assert (
                storage.manifest(name)["summary.csv"]
                == storage.manifest(pre)["summary.csv"]
            )
    return pd.DataFrame(out)


def run(data, raw):
    inputs.check()
    s = credible.strict(data)
    ans = dict(
        features=features(s),
        bench=anchors(data, s),
        boundary=numerical(decisions.prepare(s), raw),
        rerun=before_after(),
    )
    z = []
    for k, p in training.load().items():
        if not k.startswith("T_"):
            continue
        st, g, b, logbook = e.run(s, p)
        for cut in [DIRECT, 20260101]:
            reduced = {d: q for d, q in p.items() if d < cut}
            n = s.lo(cut) - s.lo() + 1
            _, g0, b0, l0 = e.run(s, reduced, end=data.days[n + s.lo()])
            np.testing.assert_array_equal(g.nav.iloc[:n], g0.nav)
            np.testing.assert_array_equal(b[: n - 1], b0[:-1])
            np.testing.assert_array_equal(logbook[:n], l0)
            z.append(dict(tag=k, days=n, change=cut, lag=data.days[s.lo() + n - 1]))
    ans["transition"] = pd.DataFrame(z)
    return ans
