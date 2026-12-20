"""把行情和派生输入真的截短。既比较净值，也比较逐侧持仓、次日限价、在途卖单和冻结款。"""

from __future__ import annotations

from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from . import catalog, inputs, ledger, oracle, storage, stress
from . import engine as e
from . import rules as r
from .inputs import FIRST, Feed, Tape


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


def prefix(data, p, mode):
    left, right, w, index = r.book(data.t, p)
    stat, g, ba, ll = e.run(data, p, mode=mode)
    result = prefixes(
        data.t,
        data.feed[1:],
        np.stack([left, right], axis=1),
        w,
        index,
        data.lo(),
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


def rolling(data):
    rows = []
    for tag, p in catalog.from_archive().items():
        if not isinstance(p, dict):
            continue
        dates = sorted(p)
        assert dates == [FIRST, 20250101, 20260101]
        stat, g, ba, ll = e.run(data, p)
        for effective in dates[1:]:
            i = data.lo(effective)
            cut = i - data.lo()
            subset = {d: v for d, v in p.items() if d < effective}
            a, x, b, z = e.run(data, subset, end=data.days[i + 1])
            # 规则生效日只能改变收盘后的新决策。晨间直至收盘前的成交、持仓、胜负与原策略必须相同。
            np.testing.assert_array_equal(g.iloc[:cut], x.iloc[:cut])
            np.testing.assert_array_equal(ba[:cut], b[:cut])
            np.testing.assert_array_equal(ll[:cut], z[:cut])
            cols = "nav cash dd n win held buys used release gross swap_buys fails orders".split()
            np.testing.assert_array_equal(g.iloc[cut][cols], x.iloc[cut][cols])
            np.testing.assert_array_equal(ll[cut, :, :18], z[cut, :, :18])
            rows.append(
                dict(
                    tag=tag,
                    effective=effective,
                    previous=data.days[i - 1],
                    first=data.days[i],
                    rows=cut,
                    pending=g.plan.iloc[cut - 1],
                    held=g.held.iloc[cut - 1],
                    reserved=g.reserved.iloc[cut - 1],
                    changed=int(p[effective] != subset[max(subset)]),
                )
            )
    return pd.DataFrame(rows)


def transitions(data, raw):
    # 没有恰好遇到元旦的情形，用已存在的交错日强行改变以后新单的报价和寿命。
    models = catalog.from_archive(("H10", "H75"))
    switches = storage.get("evidence", "switches")
    triggers = storage.get("evidence", "triggers")
    proof = []
    for k, p in models.items():
        other = r.Plan(
            r.side(0, 2, lead=150, br=120, trail=1, style=0),
            r.side(1, 2, style=0, lead=140, br=100),
            r.Funds(),
        )
        stats, g, ba, ll = e.run(data, p)
        take = switches[(switches.tag == k) & (switches["mode"] == "matched")].day
        split = triggers[
            (triggers.tag == k)
            & (triggers["mode"] == "matched")
            & (triggers.fraction < 1)
            & triggers.why.isin(["old_signal", "old_price", "replace"])
        ].due
        for group, values in (("pending", take), ("slice", split)):
            assert len(values) > 0
            for day in sorted(set(values)):
                assert day > 0
                i = data.lo(day)
                cut = i - data.lo()
                newer = {0: p, int(day): other}
                z, y, b, replay_lots = e.run(data, newer)
                np.testing.assert_array_equal(ba[:cut], b[:cut])
                np.testing.assert_array_equal(ll[:cut], replay_lots[:cut])
                np.testing.assert_array_equal(ll[cut, :, :18], replay_lots[cut, :, :18])
                np.testing.assert_allclose(
                    g.nav.iloc[: cut + 1], y.nav.iloc[: cut + 1], atol=1e-10
                )
                x = oracle.verify(data, newer, raw)
                proof.append(
                    dict(
                        tag=k,
                        kind=group,
                        day=day,
                        buy=g.buys.iloc[cut],
                        repaid=g.release.iloc[cut],
                        **x,
                    )
                )
    return pd.DataFrame(proof)


def asymmetric(data, raw):
    proof = []
    t = data.t
    for tag, p in catalog.from_archive(catalog.FOCUS).items():
        for kind, mode, ev in stress.events(data):
            if kind not in (
                "swap_miss",
                "every_sell",
                "new_sell",
                "first_slice",
                "residue",
                "left_buy",
                "right_buy",
                "half_sell",
                "fill_50",
                "half_joint",
                "headlines",
            ):
                continue
            x = oracle.verify(data, p, raw, mode=mode, shock=ev)
            s, g, b, replay_lots = e.run(data, p, mode=mode, shock=ev)
            day = ledger.record(g)
            ledger.validate(
                data, s, day, b, replay_lots, ledger.trades(data, g, replay_lots)
            )
            proof.append(dict(tag=tag, kind=kind, **x))
        if tag not in ("H10", "H75", "H20", "P20"):
            continue
        a = e.run(data, p)[1]
        idx = np.flatnonzero(a.swap_orders.to_numpy() > 0) + data.lo() + 1
        assert len(idx) > 0
        for kind, buy, sell in (
            ("only_buys", False, True),
            ("only_sells", True, False),
            ("neither", True, True),
        ):
            ev = e.faults(t)
            if buy:
                ev[idx, 3] = 1
            if sell:
                ev[idx, 1] = -1
            x = oracle.verify(data, p, raw, shock=ev)
            s, g, b, replay_lots = e.run(data, p, shock=ev)
            day = ledger.record(g)
            ledger.validate(
                data, s, day, b, replay_lots, ledger.trades(data, g, replay_lots)
            )
            if sell:
                assert g.release.iloc[idx - data.lo()].sum() == 0
            if buy:
                assert g.swap_buys.iloc[idx - data.lo()].sum() == 0
            if not buy:
                assert g.swap_buys.iloc[idx - data.lo()].sum() > 0
            proof.append(dict(tag=tag, kind=kind, **x))
    return pd.DataFrame(proof)


def features(data):
    # 每个日期重新计算新分数所依赖的派生量和历史活跃度，包含无订单但需要持有判断的日子。
    out = []
    for end in range(data.lo() + 1, len(data.days) + 1):
        t = inputs.short(data.feed, end)
        x = inputs.features(
            t.t, data.factors.iloc[:end], data.macro.iloc[:end], data.cut[:end]
        )
        for a, b in zip(x[1:], t[1:], strict=True):
            np.testing.assert_array_equal(a, b)
        out.append(
            dict(
                day=t.t.day[-1],
                n=end,
                candidate=t.t.code[-1] >= 0,
                columns=x.q.shape[1] + x.m.shape[1] + 2 + x.hist.shape[1],
            )
        )
    return pd.DataFrame(out)


def run(data, raw):
    start = monotonic()
    out = []
    for mode in ("matched", "joint_late"):
        for k, p in catalog.from_archive(catalog.FOCUS).items():
            out.append(dict(tag=k, mode=mode, **prefix(data, p, mode)))
        print(mode, "prefix", len(out), round(monotonic() - start, 1), flush=True)
    return dict(
        prefix=pd.DataFrame(out),
        policy=rolling(data),
        synthetic=transitions(data, raw),
        asymmetric=asymmetric(data, raw),
        features=features(data),
    )
